"""The bounded in-process thread pool background work runs on when no durable worker does.

The pool is :class:`jasil.local_pool.BoundedPool`, with what Endurain adds to it. A job runs without the submitter's
HTTP request, so the request id still reaches its logs and audit rows, while the audit trail names the system as the
actor, as it does for a job on a durable worker. A full pool raises :class:`PoolFullError`, a
:class:`~core.exceptions.ServiceUnavailableError`, so a route answers 503 and a caller that defers work through an
outage defers it here too.
"""

import contextlib
from collections.abc import Callable, Generator
from concurrent.futures import Future

import jasil.local_pool as jasil_local_pool

import core.exceptions as core_exceptions
import core.request_context as core_request_context


class PoolFullError(core_exceptions.ServiceUnavailableError):
    """Raised when a pool already holds its limit of jobs."""


@contextlib.contextmanager
def _refused_as_unavailable() -> Generator[None]:
    """Raise the pool's refusal as a :class:`PoolFullError`.

    Raises:
        PoolFullError: When the pool refused the job because it holds its limit.
    """
    try:
        yield
    except jasil_local_pool.PoolFullError as err:
        raise PoolFullError(str(err)) from err


class BoundedPool(jasil_local_pool.BoundedPool):
    """Thread pool that holds at most ``max_pending`` jobs, running and queued together.

    Jobs run under a copy of the submitter's ``contextvars`` context without its HTTP request. The threads start on
    the first job, and :meth:`shutdown` lets a later job start them again.
    """

    def __init__(self, name: str, *, workers: int, max_pending: int) -> None:
        """Create a pool; no thread starts until the first job.

        Args:
            name: Thread name prefix and label in log lines and the full-pool error.
            workers: Jobs that run at the same time.
            max_pending: Jobs held at once, running and queued; at least ``workers``.
        """
        super().__init__(
            name,
            workers=workers,
            max_pending=max_pending,
            prepare_context=core_request_context.forget_current_request,
        )

    def require_capacity(self) -> None:
        """Refuse up front when the pool holds its limit, so a caller can answer before it commits to a job.

        Advisory, like :meth:`has_capacity`; :meth:`submit` is the check that holds.

        Raises:
            PoolFullError: When the pool holds ``max_pending`` jobs.
        """
        with _refused_as_unavailable():
            super().require_capacity()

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
        with _refused_as_unavailable():
            return super().submit(run, *args, **kwargs)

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
        with _refused_as_unavailable():
            return super().submit_waiting(wait_seconds, run, *args, **kwargs)

    def submit_if_running[**P, R](self, run: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> Future[R] | None:
        """Run a job on the pool's running threads, without starting them again after :meth:`shutdown`.

        For a job that queues its own continuation: once the pool is shut down the chain ends, instead of starting
        threads the interpreter would wait for at exit.

        Args:
            run: The job body.
            *args: Arguments for the job body.
            **kwargs: Keyword arguments for the job body.

        Returns:
            The job's future, or ``None`` when the pool has no running threads and the job was not taken.

        Raises:
            PoolFullError: When the pool is running and holds ``max_pending`` jobs.
        """
        with _refused_as_unavailable():
            return super().submit_if_running(run, *args, **kwargs)
