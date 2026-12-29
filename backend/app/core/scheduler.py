"""Background scheduler: the APScheduler instance and the jobs it is handed.

Knows *how* to schedule, never *what*: it imports no domain module, so adding a
scheduled job to a module never means editing ``core``.

Each module declares its own work in a ``scheduled_jobs`` module and the
composition root (``bootstrap``) hands the collected list to :func:`start_scheduler`.
The only jobs declared here are core's and the substrate's own.
"""

import inspect
import threading
from collections import defaultdict
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import jasil.audit as jasil_audit
import jasil.orm as jasil_orm
import jasil.retention as platform_retention
import jasil.runtime as platform_runtime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from jasil.providers import StateBackendUnavailableError
from sqlalchemy.exc import SQLAlchemyError

import core.logger as core_logger

logger = core_logger.get_logger(__name__)

scheduler = AsyncIOScheduler(timezone=UTC)

#: How much of its interval, counted from the start of a run, a successful run of a locked job marks as done.
#: Each replica's scheduler fires its own interval, so another replica's tick inside the mark skips, and the mark
#: has expired by the time this replica's own next tick comes round.
_DUE_MARK_FRACTION = 0.9

#: Minutes after the scheduler starts at which a locked job first runs, or its interval when that is shorter. The
#: scheduler keeps no record of past runs, so a first run one whole interval after the start would never come for a
#: process restarted more often than that (a daily sweep on a host that restarts nightly). The delay keeps the first
#: runs clear of the startup work, and the shared run mark stops a replica repeating a run another one made.
FIRST_RUN_DELAY_MINUTES = 5


#: One lock per locked job for the threads of this process, which the ``noop://`` lock of a single-process deployment
#: does not keep apart. Exclusion between replicas is the ``LockProvider``'s.
_running_here: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


@dataclass(frozen=True)
class ScheduledJob:
    """One recurring job a module asks the scheduler to run.

    Attributes:
        func: Callable to execute.
        minutes: Interval between runs, in minutes.
        description: Human-readable description, also the job's stable ID.
        args: Positional arguments passed to func.
        lock_name: Distributed lock guarding execution, or ``None`` when every
            scheduler process may run the job.
    """

    func: Callable[..., object]
    minutes: int
    description: str
    args: Sequence[object] = field(default_factory=tuple)
    lock_name: str | None = None


@contextmanager
def sole_run(name: str) -> Generator[bool]:
    """Take a named piece of work for this thread, unless another thread of this process is on it.

    Args:
        name: Stable name of the work.

    Yields:
        ``True`` while this thread holds it, ``False`` when another one does.
    """
    lock = _running_here[name]
    if not lock.acquire(blocking=False):
        yield False
        return
    try:
        yield True
    finally:
        lock.release()


@contextmanager
def _held_lock(lock_name: str) -> Generator[bool]:
    """Try to take a distributed lock no thread of this process is under, logging when it is held.

    Args:
        lock_name: Stable coordination-lock name.

    Yields:
        ``True`` when the lock is held for the duration of the block, ``False`` when another replica or another thread
        of this process holds it.
    """
    with sole_run(lock_name) as alone:
        if not alone:
            logger.debug(
                "Scheduler job skipped because this process is already running it",
                extra=core_logger.context(lock_name=lock_name),
            )
            yield False
            return
        with platform_runtime.get_active_platform().lock.try_acquire(lock_name) as acquired:
            if not acquired:
                logger.debug(
                    "Scheduler job skipped because another replica holds its lock",
                    extra=core_logger.context(lock_name=lock_name),
                )
            yield acquired


@contextmanager
def _skipped_while_database_unavailable(**job: str) -> Generator[None]:
    """Skip a job's run when the database is out of reach, at its lock or during the run.

    An outage fails the run on every replica. That is a degraded dependency, not a defect: it logs one warning
    without a traceback, and since nothing marks the run as done, the next tick of any replica runs it. Any other
    error reaches the scheduler, which logs it as an error.

    Args:
        **job: The job's name for the log: ``lock_name`` for a locked job, ``job`` (its description) otherwise.

    Yields:
        None.

    Raises:
        SQLAlchemyError: When the database error is not an outage.
    """
    try:
        yield
    except SQLAlchemyError as err:
        if not jasil_orm.is_database_unavailable(err):
            raise
        logger.warning(
            "Scheduler job skipped because the database is unavailable; the next tick runs it",
            extra=core_logger.context({**job, "error": type(err).__name__}),
        )


def run_locked_job(lock_name: str, func: Callable[..., object], *args: object) -> object | None:
    """Run a synchronous scheduled job only while holding its distributed lock.

    Args:
        lock_name: Stable coordination-lock name.
        func: Scheduled operation to run.
        *args: Positional arguments forwarded to the operation.

    Returns:
        The operation result, or ``None`` when another replica holds the lock or the database is unavailable.
    """
    with _skipped_while_database_unavailable(lock_name=lock_name), _held_lock(lock_name) as acquired:
        return func(*args) if acquired else None
    return None


def run_unlocked_job(description: str, func: Callable[..., object], *args: object) -> object | None:
    """Run a synchronous scheduled job that takes no scheduler lock, skipping it while the database is out of reach.

    Such a job runs on every replica's scheduler, or coordinates itself, as jasil's own maintenance does.

    Args:
        description: The job's description, for the log.
        func: Scheduled operation to run.
        *args: Positional arguments forwarded to the operation.

    Returns:
        The operation result, or ``None`` when the database is unavailable.
    """
    with _skipped_while_database_unavailable(job=description):
        return func(*args)
    return None


async def _run_unlocked_async_job(description: str, func: Callable[..., object], *args: object) -> object | None:
    """Run an asynchronous scheduled job that takes no scheduler lock, skipping it while the database is out of reach.

    Args:
        description: The job's description, for the log.
        func: Scheduled coroutine function to run.
        *args: Positional arguments forwarded to the operation.

    Returns:
        The awaited result, or ``None`` when the database is unavailable.
    """
    with _skipped_while_database_unavailable(job=description):
        result = func(*args)
        if inspect.isawaitable(result):
            result = await result
        return result
    return None


def _mark_key(lock_name: str) -> str:
    """Build the state key that marks a locked job as run this interval.

    Args:
        lock_name: Stable coordination-lock name, which also names the mark.

    Returns:
        The state key.
    """
    return f"endurain:scheduler:last-run:{lock_name}"


def _is_due(lock_name: str) -> bool:
    """Check, under the job's lock, whether another replica already ran a locked job this interval.

    The lock only keeps two runs from overlapping; without the mark, every replica would run the job once
    per interval of its own. An unreachable state store lets the run go ahead, still under its lock.

    Args:
        lock_name: Stable coordination-lock name, which also names the mark.

    Returns:
        True when this run is due, False when another replica ran the job this interval.
    """
    try:
        marked = platform_runtime.get_active_platform().state.get(_mark_key(lock_name)) is not None
    except StateBackendUnavailableError as err:
        logger.warning(
            "Could not read whether a scheduler job ran; running it under its lock",
            exc_info=err,
            extra=core_logger.context(lock_name=lock_name),
        )
        return True
    if marked:
        logger.debug(
            "Scheduler job skipped because another replica already ran it this interval",
            extra=core_logger.context(lock_name=lock_name),
        )
    return not marked


def _mark_run(lock_name: str, minutes: int, started: float) -> None:
    """Mark a locked job as run for the rest of this interval, after a run that succeeded.

    Only a finished run is marked, so a run that raised, or a replica that died mid-run, leaves the job due at
    the next tick of any replica. The mark lasts until a fixed share of the interval after the run started; a
    run that took longer leaves no mark.

    Args:
        lock_name: Stable coordination-lock name, which also names the mark.
        minutes: The job's interval.
        started: The platform clock's ``monotonic()`` when the run started; the state expires the mark on that clock.
    """
    elapsed = platform_runtime.get_active_platform().clock.monotonic() - started
    ttl_seconds = int(minutes * 60 * _DUE_MARK_FRACTION - elapsed)
    if ttl_seconds < 1:
        return
    try:
        platform_runtime.get_active_platform().state.set(_mark_key(lock_name), b"1", ttl_seconds=ttl_seconds)
    except StateBackendUnavailableError as err:
        logger.warning(
            "Could not mark a scheduler job as run; another replica may run it again this interval",
            exc_info=err,
            extra=core_logger.context(lock_name=lock_name),
        )


def run_due_job(lock_name: str, minutes: int, func: Callable[..., object], *args: object) -> object | None:
    """Run a synchronous recurring job once per interval across every replica, retrying a failed run.

    The lock is held across the check, the run and the mark, so two replicas never run the job at once.

    Args:
        lock_name: Stable coordination-lock name.
        minutes: The job's interval.
        func: Scheduled operation to run.
        *args: Positional arguments forwarded to the operation.

    Returns:
        The operation result, or ``None`` when another replica holds the lock or already ran the job, or the
        database is unavailable.
    """
    with _skipped_while_database_unavailable(lock_name=lock_name), _held_lock(lock_name) as acquired:
        if not acquired or not _is_due(lock_name):
            return None
        started = platform_runtime.get_active_platform().clock.monotonic()
        result = func(*args)
        _mark_run(lock_name, minutes, started)
        return result
    return None


async def _run_due_async_job(lock_name: str, minutes: int, func: Callable[..., object], *args: object) -> object | None:
    """Run an asynchronous recurring job once per interval across every replica, retrying a failed run.

    The lock is held across the check, the run and the mark, so two replicas never run the job at once.

    Args:
        lock_name: Stable coordination-lock name.
        minutes: The job's interval.
        func: Scheduled coroutine function to run.
        *args: Positional arguments forwarded to the operation.

    Returns:
        The awaited result, or ``None`` when another replica holds the lock or already ran the job, or the
        database is unavailable.
    """
    with _skipped_while_database_unavailable(lock_name=lock_name), _held_lock(lock_name) as acquired:
        if not acquired or not _is_due(lock_name):
            return None
        started = platform_runtime.get_active_platform().clock.monotonic()
        result = func(*args)
        if inspect.isawaitable(result):
            result = await result
        _mark_run(lock_name, minutes, started)
        return result
    return None


#: Minutes between two runs of the audit maintenance, which seals the tamper-evidence checkpoints.
AUDIT_MAINTENANCE_MINUTES = 5


def platform_jobs() -> tuple[ScheduledJob, ...]:
    """Return the recurring jobs owned by core and the platform substrate.

    Args:
        None.

    Returns:
        The platform's own scheduled jobs.

    Raises:
        None.
    """
    return (
        # Prunes the substrate's append-only bookkeeping tables (event_log,
        # relayed outbox rows, completed jobs) so they don't grow without bound.
        # Self-gated by the retention settings and single-runner via the lock.
        ScheduledJob(
            platform_retention.prune_expired_records,
            1440,
            "prune expired platform bookkeeping records",
        ),
        # Creates the audit trail's daily partitions ahead of time (an audited write into a day with no partition
        # fails), seals the tamper-evidence checkpoints and applies the audit retention. Single-runner through its
        # own lock, so it runs on every scheduler.
        ScheduledJob(
            jasil_audit.run_audit_maintenance,
            AUDIT_MAINTENANCE_MINUTES,
            "maintain the audit trail",
        ),
    )


def start_scheduler(jobs: Sequence[ScheduledJob] = ()) -> None:
    """Start the scheduler and register the given recurring jobs.

    Args:
        jobs: The recurring jobs to register, collected by the caller from each
            module's ``scheduled_jobs`` declaration.

    Every job runs through a wrapper that skips the run while the database is out of reach: a locked job under
    its lock once per interval across the replicas, any other job on every tick. A locked job first runs
    :data:`FIRST_RUN_DELAY_MINUTES` after the start, or one interval after it when that is shorter.

    Returns:
        None.
    """
    if not scheduler.running:
        scheduler.start()

    started = datetime.now(UTC)
    for job in jobs:
        func = job.func
        args: Sequence[object] = job.args
        first_run: datetime | None = None
        if job.lock_name is not None:
            func = _run_due_async_job if inspect.iscoroutinefunction(job.func) else run_due_job
            args = (job.lock_name, job.minutes, job.func, *job.args)
            first_run = started + timedelta(minutes=min(job.minutes, FIRST_RUN_DELAY_MINUTES))
        else:
            func = _run_unlocked_async_job if inspect.iscoroutinefunction(job.func) else run_unlocked_job
            args = (job.description, job.func, *job.args)
        add_scheduler_job(func, "interval", job.minutes, args, job.description, first_run=first_run)

    # Clears any backlog promptly, so a frequently-restarted deployment does not
    # starve the daily prune declared in platform_jobs().
    run_once(
        platform_retention.prune_expired_records,
        job_id="endurain_prune_expired_records_oneshot",
        description="retention prune",
    )
    # Seals the checkpoints a downtime left pending at once, instead of one interval after the start, so the
    # health check does not report a stale checkpoint for that interval.
    run_once(
        jasil_audit.run_audit_maintenance,
        job_id="endurain_audit_maintenance_oneshot",
        description="audit maintenance",
    )


def run_once(func: Callable[..., object], *, job_id: str, description: str, lock_name: str | None = None) -> None:
    """Queue a one-shot job on the scheduler's own executor.

    Args:
        func: Callable to execute once.
        job_id: Fixed APScheduler job ID, so repeated calls coalesce into a
            single pending run.
        description: Human-readable description, used in log messages.
        lock_name: Distributed lock the run must hold, or ``None`` when every
            replica may run it. Either way the run is skipped while the database is out of reach.

    Returns:
        None.
    """
    args: tuple[object, ...]
    if lock_name is not None:
        func, args = run_locked_job, (lock_name, func)
    else:
        func, args = run_unlocked_job, (description, func)
    scheduler.add_job(
        func,
        "date",
        args=args,
        id=job_id,
        replace_existing=True,
        misfire_grace_time=None,
    )
    logger.info("Scheduled a one-shot job", extra=core_logger.context(description=description))


def _scheduler_job_id(description: str) -> str:
    """Build a stable scheduler job ID from its description.

    Args:
        description: Human-readable job description.

    Returns:
        Stable APScheduler job identifier.

    Raises:
        None.
    """
    return "endurain_" + "_".join(description.lower().split())


def add_scheduler_job(
    func: Callable[..., object],
    interval: str,
    minutes: int,
    args: Sequence[object],
    description: str,
    *,
    first_run: datetime | None = None,
) -> None:
    """Register or replace a recurring scheduler job.

    Many jobs come due at the same instant and share one thread pool, so a run waits for a free thread as long as it
    has to instead of being dropped as missed. Runs that pile up meanwhile are done as one.

    Args:
        func: Callable to execute.
        interval: APScheduler trigger name.
        minutes: Interval length in minutes.
        args: Positional arguments passed to func.
        description: Human-readable job description.
        first_run: When the job first runs; ``None`` for one interval after it is added.

    Returns:
        None.

    Raises:
        LookupError: When ``interval`` names no APScheduler trigger.
        ValueError: When the scheduler rejects the job's arguments.
    """
    scheduler.add_job(
        func,
        interval,
        minutes=minutes,
        args=list(args),
        id=_scheduler_job_id(description),
        replace_existing=True,
        misfire_grace_time=None,
        coalesce=True,
        start_date=first_run,
    )
    logger.info("Added a scheduler job", extra=core_logger.context(description=description, minutes=minutes))


def stop_scheduler() -> None:
    """Stop the scheduler if it is running.

    Args:
        None.

    Returns:
        None.

    Raises:
        None.
    """
    if scheduler.running:
        scheduler.shutdown(wait=False)
