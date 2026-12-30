"""In-process pools a test waits on: one that records its jobs, and one that is full."""

import contextlib
import threading
from collections.abc import Generator
from concurrent.futures import Future

import core.local_pool as core_local_pool


class DrainedPool(core_local_pool.BoundedPool):
    """A pool whose jobs a test waits for instead of polling, or shutting the pool down.

    A shutdown cancels a job that has not started yet, so it is no way to wait for a job just submitted.

    Attributes:
        futures: Every job the pool took, in order.
    """

    def __init__(self, name: str = "test-pool", *, workers: int = 2, max_pending: int = 100) -> None:
        """Build a pool.

        Args:
            name: The pool's name in its threads and log lines.
            workers: Jobs that run at once.
            max_pending: Jobs held at once, running and queued.
        """
        super().__init__(name, workers=workers, max_pending=max_pending)
        self.futures: list[Future] = []
        self._recorded = threading.Lock()

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        """Run a job as the pool does, remembering its future; :meth:`submit` comes through here too."""
        future = super().submit_waiting(wait_seconds, run, *args, **kwargs)
        self._record(future)
        return future

    def submit_if_running(self, run, /, *args, **kwargs):
        """Run a continuation as the pool does, remembering its future when the pool took it."""
        future = super().submit_if_running(run, *args, **kwargs)
        if future is not None:
            self._record(future)
        return future

    def drain(self) -> None:
        """Wait until every job has finished, those the jobs queued while they ran included.

        A job that raised is logged by the pool, not here.
        """
        index = 0
        while True:
            with self._recorded:
                if index == len(self.futures):
                    return
                future = self.futures[index]
            future.exception(timeout=60)
            index += 1

    def _record(self, future: Future) -> None:
        with self._recorded:
            self.futures.append(future)


@contextlib.contextmanager
def full_pool(name: str = "full") -> Generator[core_local_pool.BoundedPool]:
    """Hold a pool whose one slot a job takes, so it refuses the next one; the job ends and the pool shuts down after.

    Args:
        name: The pool's name in its threads, log lines and full-pool error.

    Yields:
        The full pool.
    """
    pool = core_local_pool.BoundedPool(name, workers=1, max_pending=1)
    release = threading.Event()
    pool.submit(release.wait, 10)
    try:
        yield pool
    finally:
        release.set()
        pool.shutdown(wait=True)


class BlockedPools:
    """Builds pools whose jobs hold their slot until ``release`` is set.

    Attributes:
        release: Set to let every held job finish.
    """

    def __init__(self) -> None:
        """Start with no pool and the jobs held."""
        self.release = threading.Event()
        self.pools: list[DrainedPool] = []

    def __call__(self, max_pending: int) -> DrainedPool:
        """Build a pool of the given size, with one worker per slot.

        Args:
            max_pending: Jobs the pool holds at once.

        Returns:
            The pool.
        """
        pool = DrainedPool("test-blocked", workers=max_pending, max_pending=max_pending)
        self.pools.append(pool)
        return pool

    def with_held_worker(self, max_pending: int) -> DrainedPool:
        """Build a one-worker pool whose worker is held, so the jobs submitted next wait queued.

        Args:
            max_pending: Jobs the pool holds at once, the held one included.

        Returns:
            The pool.
        """
        pool = DrainedPool("test-blocked", workers=1, max_pending=max_pending)
        self.pools.append(pool)
        pool.submit(self.release.wait, 10)
        return pool


class RecordingPool(core_local_pool.BoundedPool):
    """A pool that keeps the arguments of every job handed to it and runs none.

    Attributes:
        jobs: The positional arguments of each job, oldest first.
    """

    def __init__(self) -> None:
        """Start without a job."""
        super().__init__("test-recording", workers=1, max_pending=1)
        self.jobs: list[tuple[object, ...]] = []

    def submit_waiting(self, wait_seconds, run, /, *args, **kwargs):
        """Keep the job."""
        self.jobs.append(args)
        return Future()
