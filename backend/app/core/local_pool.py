"""A bounded in-process thread pool for work that has no durable worker to run it.

Without durable jobs, background work runs on threads of the API process. An unbounded queue
lets a burst of work, or a few long jobs, hold every thread while the queue behind them grows
without limit. This pool counts the jobs it holds, running and queued, and refuses a job past that
bound so the caller can answer or drop it instead of queueing it indefinitely.
"""

import contextvars
import functools
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.request_context as core_request_context

logger = core_logger.get_logger(__name__)


class PoolFullError(core_exceptions.ServiceUnavailableError):
    """Raised when a pool already holds its limit of jobs."""


class BoundedPool:
    """Thread pool that holds at most ``max_pending`` jobs, running and queued together.

    Jobs run under a copy of the submitter's ``contextvars`` context without its HTTP request, so the request id
    still reaches their logs and audit rows, while the audit trail names the system as the actor, as it does for a
    job on a durable worker.
    The threads start on the first job, and :meth:`shutdown` lets a later job start them again.

    Attributes:
        name: Names the pool's threads and its log lines.
    """

    def __init__(self, name: str, *, workers: int, max_pending: int) -> None:
        """Create a pool; no thread starts until the first job.

        Args:
            name: Thread name prefix and label in log lines and the full-pool error.
            workers: Jobs that run at the same time.
            max_pending: Jobs held at once, running and queued; at least ``workers``.
        """
        self.name = name
        self._workers = workers
        self._max_pending = max_pending
        self._pending = 0
        self._executor: ThreadPoolExecutor | None = None
        # Re-entrant (an RLock): submit_if_running takes a slot and hands the job over while it holds the condition.
        self._changed = threading.Condition()

    def has_capacity(self) -> bool:
        """Report whether a job would be accepted now.

        Advisory: another thread may take the slot before the caller submits.

        Returns:
            True when fewer than ``max_pending`` jobs are held.
        """
        with self._changed:
            return self._pending < self._max_pending

    def require_capacity(self) -> None:
        """Refuse up front when the pool holds its limit, so a caller can answer before it commits to a job.

        Advisory, like :meth:`has_capacity`; :meth:`submit` is the check that holds.

        Raises:
            PoolFullError: When the pool holds ``max_pending`` jobs.
        """
        if not self.has_capacity():
            raise PoolFullError(f"Too many {self.name} jobs in progress; try again shortly")

    def submit[**P, R](self, run: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> Future[R]:
        """Run a job on the pool, or refuse it at once when the pool holds its limit.

        Args:
            run: The job body.
            *args: Arguments for the job body.
            **kwargs: Keyword arguments for the job body.

        Returns:
            The job's future. A failure is logged when the job ends, so nobody has to read it.

        Raises:
            PoolFullError: When the pool holds ``max_pending`` jobs.
        """
        return self.submit_waiting(0, run, *args, **kwargs)

    def submit_waiting[**P, R](
        self, wait_seconds: float, run: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs
    ) -> Future[R]:
        """Run a job on the pool, waiting for a slot when the pool holds its limit.

        Args:
            wait_seconds: How long to wait for a slot when the pool is full; ``0`` refuses at once.
            run: The job body.
            *args: Arguments for the job body.
            **kwargs: Keyword arguments for the job body.

        Returns:
            The job's future. A failure is logged when the job ends, so nobody has to read it.

        Raises:
            PoolFullError: When the pool still holds ``max_pending`` jobs after the wait.
        """
        return self._hand_over(self._take_slot(wait_seconds), run, *args, **kwargs)

    def submit_if_running[**P, R](self, run: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> Future[R] | None:
        """Run a job on the pool's running threads, without starting them again after :meth:`shutdown`.

        For a job that queues its own continuation: once the pool is shut down the chain ends, instead of starting
        threads the interpreter would wait for at exit. The job is handed over under the pool's lock, so a
        :meth:`shutdown` that starts meanwhile waits for it and then drops or ends the job like any other it holds.

        Args:
            run: The job body.
            *args: Arguments for the job body.
            **kwargs: Keyword arguments for the job body.

        Returns:
            The job's future, or ``None`` when the pool has no running threads and the job was not taken.

        Raises:
            PoolFullError: When the pool holds ``max_pending`` jobs.
        """
        with self._changed:
            if self._executor is None:
                return None
            return self._hand_over(self._take_slot(0), run, *args, **kwargs)

    def _take_slot(self, wait_seconds: float) -> ThreadPoolExecutor:
        """Take a slot for a job, starting the threads when none run.

        Args:
            wait_seconds: How long to wait for a slot when the pool is full; ``0`` refuses at once.

        Returns:
            The executor the job is to run on.

        Raises:
            PoolFullError: When the pool still holds ``max_pending`` jobs after the wait.
        """
        with self._changed:
            if not self._changed.wait_for(lambda: self._pending < self._max_pending, timeout=wait_seconds):
                raise PoolFullError(f"Too many {self.name} jobs in progress; try again shortly")
            self._pending += 1
            executor = self._executor
            if executor is None:
                executor = self._executor = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix=self.name)
            return executor

    def _hand_over[**P, R](
        self, executor: ThreadPoolExecutor, run: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs
    ) -> Future[R]:
        """Run a job that holds a slot on the executor, under a copy of the submitter's context.

        Args:
            executor: The executor the slot was taken on.
            run: The job body.
            *args: Arguments for the job body.
            **kwargs: Keyword arguments for the job body.

        Returns:
            The job's future.
        """
        context = contextvars.copy_context()
        context.run(core_request_context.forget_current_request)

        def job() -> R:
            return context.run(run, *args, **kwargs)

        try:
            future = executor.submit(job)
        except BaseException:
            self._release()
            raise
        future.add_done_callback(functools.partial(self._finished, getattr(run, "__name__", repr(run))))
        return future

    def shutdown(self, *, wait: bool = False) -> None:
        """Stop accepting jobs and release the threads.

        Args:
            wait: Whether to wait for jobs still running; queued jobs are dropped either way.
        """
        with self._changed:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)

    def _release(self) -> None:
        """Give a slot back and wake a submitter waiting for one."""
        with self._changed:
            self._pending -= 1
            self._changed.notify()

    def _finished[T](self, job: str, future: Future[T]) -> None:
        """Give the job's slot back and log an exception that escaped it.

        Args:
            job: The job body's name, for the log line.
            future: The finished job.
        """
        self._release()
        if future.cancelled():
            return
        error = future.exception()
        if error is not None:
            logger.error(
                "A <pool> job failed: <job>", exc_info=error, extra=core_logger.context(pool=self.name, job=job)
            )
