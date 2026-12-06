"""Recompute every activity stored under an older file analysis from its retained file, as a resumable job.

The data migration the ``migrations`` table tracks as row 15. A boot handler would hold startup, and every replica
waiting for the migration lock, for as long as the walk takes, so startup and an hourly scheduled job only *request*
the walk: with durable jobs (``JOBS_ENABLED``) a request a worker runs in bounded passes, otherwise bounded passes on a
pool of its own, each queuing the next while work is left, so the API serves meanwhile. A request is made while any
activity is below the version, not only while row 15 is pending: an activity restored from a profile archive is
stored below it, and the hourly request walks it within the hour.

The walk lists the activities below ``ANALYSIS_VERSION`` and settles them one at a time, each in its own
transaction: a reprocessed activity is stamped by the reprocess itself, any other (no retained file, no matching
session, an unreadable file, an unexpected failure) is stamped here so it is not listed again. The migration is marked
executed only when nothing is left below the version, so a walk that stops, in a pass or in a crash, resumes from what
is left. A pass runs under a distributed lock, so two never run at once. A dependency that is unavailable or busy
(storage, a service, the database unreachable, a deadlock, a serialization failure, a lock or statement timeout) stops
the pass with the activity it hit unstamped, so a later pass retries it. A busy dependency or a storage error is
counted per activity in the platform state, shared by every replica: an activity it stops :data:`_MAX_RETRIED_FAILURES`
times is settled as a failure, so one that always meets, say, a statement timeout or a file storage refuses does not
hold back the activities listed after it. An unreachable database is never counted: it stops every activity alike.

It also leaves no visited activity in the storage layout of an earlier release. An activity's file stored before file
rows existed is adopted into an ``activity_files`` row at the key it has, whatever the file yields, and its file
source takes the precedence of the file's format. An activity the reprocess did not rewrite, because it has no file
(a Strava activity), none that can be read or none that holds its session, has its old waypoint streams converted to
samples and deleted. The code that still reads those layouts is removed in the release after this migration has run.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, timedelta

import jasil.event_versioning as platform_event_versioning
import jasil.orm as jasil_orm
import jasil.providers as platform_providers
import jasil.publisher as platform_publisher
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs import ContinueJob, DeferJob
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from sqlalchemy.exc import DBAPIError

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.service as migrations_service
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 15
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_reprocess"
#: Held by the scheduler while the hourly request runs; not ``LOCK_NAME``, which the pass the request starts takes.
REQUEST_LOCK_NAME = "activity_reprocess_request"
REPROCESS_SUBSCRIBER_ID = "migrations.activity_reprocess"

#: Activities listed at a time.
_BATCH_SIZE = 50

#: How long a durable pass a busy dependency stopped waits before it runs again.
_BUSY_RETRY_SECONDS = 60

#: PostgreSQL SQLSTATEs of a statement a later pass gets past: a lock or statement timeout
#: (:data:`core.exceptions.DATABASE_TIMEOUT_SQLSTATES`, which an HTTP request answers as 503), and deadlock_detected and
#: serialization_failure, which an HTTP request answers as 500 but a pass retries.
_BUSY_DATABASE_SQLSTATES = core_exceptions.DATABASE_TIMEOUT_SQLSTATES | {"40P01", "40001"}

#: Counted failures (:func:`_is_counted`) of one activity after which it is settled as a failure instead of retried.
_MAX_RETRIED_FAILURES = 5

#: How long the counted failures of an activity are kept after the latest: longer than the hourly request that
#: resumes a walk such a failure stopped.
_RETRIED_COUNT_TTL_SECONDS = 24 * 3600

#: What a walk counts across its passes, kept in the platform state until the pass that finishes it reports them.
_TOTALS = ("reprocessed", "skipped", "converted", "failed")

#: How long a walk's totals are kept after its latest pass: longer than any pause the hourly request resumes.
_TOTALS_TTL_SECONDS = 30 * 24 * 3600

# One pass at a time is all the lock allows. The pool holds the pass running and one queued after it: the next pass a
# pass with work left queues before its own slot is freed, or a request made meanwhile. A request beyond that is
# dropped, as the queued pass walks what it would have.
_pool = core_local_pool.BoundedPool("activity-reprocess", workers=1, max_pending=2)


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one, so the process exits after at most
    one pass; the walk resumes at the next start or hourly request.
    """
    _pool.shutdown()


def _is_busy(err: Exception) -> bool:
    """Return whether an error means a dependency is busy for now, which a retry after a short wait gets past.

    Args:
        err: What a pass raised.

    Returns:
        True for a service that is unavailable, and for a deadlock, a serialization failure, a lock timeout or a
        statement timeout in the database.
    """
    if isinstance(err, core_exceptions.ServiceUnavailableError):
        return True
    return isinstance(err, DBAPIError) and getattr(err.orig, "sqlstate", None) in _BUSY_DATABASE_SQLSTATES


def _is_outage(err: Exception) -> bool:
    """Return whether an error means a dependency is out of reach or busy, so a later pass may get past it.

    Storage refusals count too: a misconfigured store would otherwise mark every activity as visited without
    reprocessing it. :func:`_is_retried` still settles an activity storage keeps refusing.

    Args:
        err: What reprocessing one activity raised.

    Returns:
        True for storage or the database that is unavailable, and for a busy dependency (:func:`_is_busy`).
    """
    return (
        isinstance(err, platform_providers.StorageBackendUnavailableError)
        or jasil_orm.is_database_unavailable(err)
        or _is_busy(err)
    )


def _is_counted(err: Exception) -> bool:
    """Return whether an outage is counted against the activity it stopped.

    A storage error can be one object's: a file a permission or a bucket policy refuses while every other file reads.
    Counting it lets the walk settle that activity; a store-wide outage stops each pass at its first activity and is
    counted there too, settling at most one activity every :data:`_MAX_RETRIED_FAILURES` passes.

    Args:
        err: An outage (:func:`_is_outage`).

    Returns:
        True for a busy dependency and for a storage error; False for a database out of reach.
    """
    return _is_busy(err) or isinstance(err, platform_providers.StorageBackendUnavailableError)


def _counts_context(counts: dict[str, int], *, console: bool = False, **fields: object) -> dict[str, object]:
    """Return the log context of a pass's or a walk's counts.

    Args:
        counts: The counts by name.
        console: Mirror the record to the console, for a line the operator follows the walk by.
        **fields: Further fields of the record.

    Returns:
        The context, with the migration it belongs to.
    """
    return core_logger.context(counts, migration=MIGRATION_ID, console=console, **fields)


def _total_key(name: str) -> str:
    return core_attempt_state.key("migrations", "activity_reprocess:total", name)


def _is_walk_start(state: platform_providers.StateProvider) -> bool:
    """Return whether no pass of the walk has added to its totals yet, so this pass starts it.

    Args:
        state: The platform state provider the totals are kept in.

    Returns:
        True when the totals are not in the state; False while the state is out of reach, so a start is not reported
        by every pass of an outage.
    """
    try:
        return state.get(_total_key(_TOTALS[0])) is None
    except platform_providers.StateBackendUnavailableError:
        return False


def _add_to_totals(counts: dict[str, int], state: platform_providers.StateProvider) -> dict[str, int] | None:
    """Add one pass's counts to its walk's totals, which every pass and replica shares.

    Args:
        counts: What the pass counted, by name.
        state: The platform state provider the totals are kept in.

    Returns:
        The walk's totals so far; ``None`` while the state is out of reach, when the pass's counts are not added.
    """
    try:
        return {
            name: state.incr(_total_key(name), amount=counts[name], ttl_seconds=_TOTALS_TTL_SECONDS) for name in _TOTALS
        }
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not add a pass of the activity reprocess to its totals; the summary leaves the pass out",
            exc_info=err,
            extra=_counts_context(counts),
        )
        return None


def _clear_totals(state: platform_providers.StateProvider) -> None:
    """Drop a finished walk's totals, so a later walk counts from zero; while the state is out of reach they expire.

    Args:
        state: The platform state provider the totals are kept in.
    """
    try:
        for name in _TOTALS:
            state.delete(_total_key(name))
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not drop the totals of a finished activity reprocess; they expire",
            exc_info=err,
            extra=core_logger.context(migration=MIGRATION_ID),
        )


def _retried_count_key(activity_id: uuid.UUID) -> str:
    return core_attempt_state.key("migrations", "activity_reprocess:retried", str(activity_id))


def _is_retried(err: Exception, activity_id: uuid.UUID, state: platform_providers.StateProvider) -> bool:
    """Return whether an error stops the pass for a later one to retry the activity, counting the failure.

    An outage is retried. One that is counted (:func:`_is_counted`) is retried until it has stopped the same activity
    :data:`_MAX_RETRIED_FAILURES` times; while the state is out of reach the failure is not counted and is retried.

    Args:
        err: What settling the activity raised.
        activity_id: The activity.
        state: The platform state provider the count is kept in.

    Returns:
        True when the pass is to stop with the activity unstamped; False when the error is a failure of the activity.
    """
    if not _is_outage(err):
        return False
    if not _is_counted(err):
        return True
    try:
        failures = state.incr(_retried_count_key(activity_id), ttl_seconds=_RETRIED_COUNT_TTL_SECONDS)
    except platform_providers.StateBackendUnavailableError as state_err:
        logger.warning(
            "Could not count a retried failure of an activity; it is retried",
            exc_info=state_err,
            extra=core_logger.context(activity_id=activity_id),
        )
        return True
    return failures < _MAX_RETRIED_FAILURES


def _forget_retried_failures(activity_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    """Drop the failures counted for a settled activity; while the state is out of reach the count expires.

    Args:
        activity_id: The activity.
        state: The platform state provider the count is kept in.
    """
    try:
        state.delete(_retried_count_key(activity_id))
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not drop the failures counted for an activity; the count expires",
            exc_info=err,
            extra=core_logger.context(activity_id=activity_id),
        )


@dataclass(frozen=True)
class _Settled:
    """What visiting one activity did.

    Attributes:
        reprocessed: The activity was recomputed from its file.
        converted: Old streams were converted to samples.
        failed: An unexpected failure left the activity as it was, with its old layout where it had one.
    """

    reprocessed: bool
    converted: bool
    failed: bool


def _settle(
    activity_id: uuid.UUID, storage: platform_providers.StorageProvider, state: platform_providers.StateProvider
) -> _Settled:
    """Reprocess one activity, convert its old streams when the reprocess did not rewrite them, and stamp it.

    Args:
        activity_id: The activity to settle.
        storage: The blob-storage provider the activity's file is retained in.
        state: The platform state provider the retried failures of an activity are counted in.

    Returns:
        What was done.

    Raises:
        Exception: An outage or a busy dependency (:func:`_is_retried`), so the pass is retried with the activity
            unstamped.
    """
    failed = converted = False
    file_id = activity_ingestion_migration.get_file_id(activity_id)
    try:
        outcome = activity_ingestion_migration.reprocess_activity(activity_id, storage)
    except Exception as err:
        if _is_retried(err, activity_id, state):
            raise
        logger.error(
            "Could not reprocess an activity; it keeps its values and is not retried",
            exc_info=err,
            extra=core_logger.context(activity_id=activity_id),
        )
        outcome = None
        failed = True
    reprocessed = outcome is activity_ingestion_migration.ReprocessOutcome.REPROCESSED
    if not reprocessed:
        # The reprocess clears the old streams of an activity it rewrites; any other has them as its only data.
        try:
            converted = activity_ingestion_migration.convert_legacy_streams(activity_id)
        except Exception as err:
            if _is_retried(err, activity_id, state):
                raise
            logger.error(
                "Could not convert the streams of an activity; they are kept and not retried",
                exc_info=err,
                extra=core_logger.context(activity_id=activity_id),
            )
            failed = True
    # Stamped whatever the outcome, so an activity is never listed again and the walk always ends; a no-op on one
    # the reprocess already stamped. One that took a file meanwhile is listed once more, to be reprocessed from it.
    activity_ingestion_migration.mark_reprocess_visited(activity_id, file_id)
    _forget_retried_failures(activity_id, state)
    return _Settled(reprocessed, converted, failed)


def _mark_executed() -> None:
    """Record the migration as executed, in a session of its own."""
    with core_database.SessionLocal() as db:
        migrations_service.mark_executed(MIGRATION_ID, db)


def run_batch(
    storage: platform_providers.StorageProvider, state: platform_providers.StateProvider, time_budget: float | None
) -> bool:
    """Reprocess the activities below the current analysis version, and complete the migration when none are left.

    Lists the next ids and settles them one by one until none are left or the time budget is spent. At least one
    activity is settled per call, so every pass makes progress. Nothing here holds a database session across a
    storage read: each step opens and closes its own.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        state: The platform state provider the retried failures of an activity are counted in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when activities may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: An outage or a busy dependency (:func:`_is_retried`); the activity it hit is left unstamped.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    if _is_walk_start(state):
        logger.info(
            "Activity reprocess started",
            extra=core_logger.context(
                due=activity_ingestion_migration.count_activities_to_reprocess(), migration=MIGRATION_ID, console=True
            ),
        )
    counts = dict.fromkeys(_TOTALS, 0)
    try:
        finished = _walk(storage, state, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk settled.
        totals = _add_to_totals(counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity reprocess in progress",
            extra=_counts_context(
                summary, console=True, left=activity_ingestion_migration.count_activities_to_reprocess()
            ),
        )
        return True
    _mark_executed()
    logger.info("Activity reprocess finished", extra=_counts_context(summary, console=True))
    if summary["failed"]:
        logger.error(
            "Activity reprocess finished with activities that kept data in the layout of an earlier release",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    _clear_totals(state)
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    deadline: float | None,
    counts: dict[str, int],
) -> bool:
    """Settle the activities below the current analysis version one by one, counting what each pass does.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        state: The platform state provider the retried failures of an activity are counted in.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each activity is settled.

    Returns:
        True when no activity is left; False when the deadline passed with activities left.

    Raises:
        Exception: An outage or a busy dependency (:func:`_is_retried`); the activity it hit is left unstamped.
    """
    while True:
        activity_ids = activity_ingestion_migration.list_activities_to_reprocess(_BATCH_SIZE)
        if not activity_ids:
            return True
        for activity_id in activity_ids:
            settled = _settle(activity_id, storage, state)
            counts["reprocessed"] += settled.reprocessed
            counts["skipped"] += not settled.reprocessed
            counts["converted"] += settled.converted
            counts["failed"] += settled.failed
            if deadline is not None and time.monotonic() >= deadline:
                return False


def run_pass(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
    time_budget: float | None,
) -> bool:
    """Run :func:`run_batch` while holding the job's lock; a pass that finds it held does nothing.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        state: The platform state provider the retried failures of an activity are counted in.
        lock: The coordination lock provider.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when the caller must run it again; False when it finished, or when another pass holds the lock and
        walks the activities instead.
    """
    with lock.try_acquire(LOCK_NAME) as acquired:
        if not acquired:
            logger.debug("Activity reprocess: another pass holds the lock")
            return False
        return run_batch(storage, state, time_budget)


def _is_due() -> bool:
    """Return whether the walk has work: an activity below the current version, or the migration not yet executed.

    The first is an indexed query on ``(analysis_version, id)`` that reads one row. The second lets the walk mark the
    migration executed on an install with nothing to reprocess.

    Returns:
        True when a pass is to be requested.
    """
    if activity_ingestion_migration.list_activities_to_reprocess(1):
        return True
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def _run_pool_pass(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    lock: platform_providers.LockProvider,
) -> None:
    """Run one bounded pass on the pool, and queue the next while activities are left and the pool runs.

    An outage or a busy dependency ends the run with a warning; the hourly request starts it again.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        state: The platform state provider the retried failures of an activity are counted in.
        lock: The coordination lock provider.

    Raises:
        Exception: Anything that is neither an outage nor a busy dependency, which the pool logs.
    """
    try:
        remaining = run_pass(storage, state, lock, core_config.durable_pass_seconds())
    except Exception as err:
        if not _is_outage(err):
            raise
        logger.warning(
            "Activity reprocess stopped by an unavailable or busy dependency; the hourly request resumes it",
            exc_info=err,
        )
        return
    if not remaining:
        return
    try:
        if _pool.submit_if_running(_run_pool_pass, storage, state, lock) is None:
            logger.debug("Activity reprocess: the pool is shutting down, so no next pass is queued")
    except core_local_pool.PoolFullError:
        logger.debug("Activity reprocess: a pass is already queued")


def request_reprocess() -> None:
    """Ask for the reprocess to run while it has work, without running any of it here.

    A startup task and an hourly scheduled job, so it must return at once. With durable jobs it publishes one request
    named after the hour it is made in, so every replica starting within the hour and the hourly tick queue a single
    pass between them, and a request lost or dead-lettered is replaced the next hour. Without them it hands a pass to
    the module's pool; a pass already queued there makes the request redundant.
    """
    if not _is_due():
        logger.debug("Activity reprocess: no activity is below the current analysis version")
        return
    platform = platform_runtime.get_active_platform()
    if core_config.settings.JOBS_ENABLED:
        with core_database.SessionLocal() as db:
            payload = migrations_events.ActivityReprocessRequestedPayload()
            platform_publisher.publish_committing(
                migrations_events.ACTIVITY_REPROCESS_REQUESTED,
                payload.model_dump(mode="json"),
                source="startup:activity_reprocess",
                db=db,
                commit=db.commit,
                schema_version=payload.SCHEMA_VERSION,
                event_id=(
                    f"activity-reprocess-v{activity_ingestion_migration.ANALYSIS_VERSION}-"
                    f"{platform.clock.now().astimezone(UTC):%Y%m%d%H}"
                ),
            )
        return
    try:
        _pool.submit(_run_pool_pass, platform.storage, platform.state, platform.lock)
    except core_local_pool.PoolFullError:
        logger.debug("Activity reprocess: a pass is already queued")


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped and for an activity stored later.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            request_reprocess,
            60,
            "request the activity reprocess while activities are below the current analysis version",
            lock_name=REQUEST_LOCK_NAME,
        ),
    )


def handle_reprocess_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the reprocess; an exception makes the worker retry it.

    A pass that spends its budget with activities left ends with ``ContinueJob``, so the same job walks the rest. A
    busy dependency defers the job without spending an attempt; storage or the database out of reach propagates, and
    the worker defers the job for as long as the outage lasts.

    Args:
        event: The ``migrations.activity_reprocess_requested`` event.

    Raises:
        ContinueJob: When activities may be left.
        DeferJob: When a busy dependency stopped the pass.
    """
    platform_event_versioning.parse_payload(migrations_events.ActivityReprocessRequestedPayload, event)
    platform = platform_runtime.get_active_platform()
    try:
        remaining = run_pass(platform.storage, platform.state, platform.lock, core_config.durable_pass_seconds())
    except Exception as err:
        if not _is_busy(err):
            raise
        raise DeferJob(
            platform.clock.now() + timedelta(seconds=_BUSY_RETRY_SECONDS),
            reason=f"activity reprocess stopped by a busy dependency: {type(err).__name__}",
        ) from err
    if remaining:
        raise ContinueJob(reason="activity reprocess pass finished with activities left")


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the reprocess as a durable job subscriber on the enrichment queue, the one for work nobody waits on.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        migrations_events.ACTIVITY_REPROCESS_REQUESTED,
        REPROCESS_SUBSCRIBER_ID,
        handle_reprocess_requested,
        queue=core_job_queues.ENRICHMENT,
    )


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        REPROCESS_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "Every API start and an hourly scheduled job request the reprocess again while any activity is below the "
            "current analysis version, so a lost or dead-lettered request is replaced within the hour."
        ),
    ),
)
