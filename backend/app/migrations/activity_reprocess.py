"""Recompute every activity stored under an older file analysis from its retained file, as a resumable job.

The data migration the ``migrations`` table tracks as row 15, walked in bounded passes (:mod:`migrations.walk`). A
pass is requested while any activity is below the version, not only while row 15 is pending: an activity restored
from a profile archive is stored below it, and the hourly request walks it within the hour.

The walk lists the activities below ``ANALYSIS_VERSION`` and settles them one at a time, each in its own
transaction: a reprocessed activity is stamped by the reprocess itself, any other (no retained file, no matching
session, an unreadable file, an unexpected failure) is stamped here so it is not listed again. The migration is marked
executed only when nothing is left below the version, so a walk that stops, in a pass or in a crash, resumes from what
is left; the walk then requests the merge (:mod:`migrations.activity_merge`), which reads what it recomputed. A
dependency that is unavailable or busy (storage, the platform state, a service, the database unreachable, a deadlock, a
serialization failure, a lock or statement timeout) stops the pass with the activity it hit unstamped, so a later pass
retries it. A busy dependency or a storage refusal is counted per activity in the platform state, shared by every
replica: an activity it stops :data:`_MAX_RETRIED_FAILURES` times is settled as a failure, so one that always meets,
say, a statement timeout or a file storage refuses does not hold back the activities listed after it. Storage, a
database or a platform state out of reach is never counted: it stops every activity alike.

It also leaves no visited activity in the storage layout of an earlier release. An activity's file stored before file
rows existed is adopted into an ``activity_files`` row at the key it has, whatever the file yields, and its file
source takes the precedence of the file's format. An activity the reprocess did not rewrite, because it has no file
(a Strava activity), none that can be read or none that holds its session, has its old waypoint streams converted to
samples and deleted. The code that reads those layouts serves the activities the walk has not visited yet.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import datetime

import jasil.providers as platform_providers
from jasil.events import Event
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.attempt_state as core_attempt_state
import core.database as core_database
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.activity_merge as migrations_activity_merge
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.outages as migrations_outages
import migrations.walk as migrations_walk
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration
import modules.activities.computation as activities_computation

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 15
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_reprocess"
REPROCESS_SUBSCRIBER_ID = "migrations.activity_reprocess"

#: Activities listed at a time.
_BATCH_SIZE = 50

#: Counted failures (:func:`_is_counted`) of one activity after which it is settled as a failure instead of retried.
_MAX_RETRIED_FAILURES = 5

#: How long the counted failures of an activity are kept after the latest: longer than the hourly request that
#: resumes a walk such a failure stopped.
_RETRIED_COUNT_TTL_SECONDS = 24 * 3600


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one, so the process exits after at most
    one pass; the walk resumes at the next start or hourly request.
    """
    WALK.pool.shutdown()


def _is_counted(err: Exception) -> bool:
    """Return whether an outage is counted against the activity it stopped.

    A storage refusal can be one object's: a file a permission or a bucket policy refuses while every other file
    reads. Counting it lets the walk settle that activity. Storage out of reach (no connection, a timeout, a 5xx, a
    throttled call) stops each pass at its first activity whichever it is, so it is not counted, and the walk resumes
    where it stopped once storage is back (:func:`jasil.providers.is_storage_unavailable` tells the two apart).

    Args:
        err: An outage (:func:`migrations.outages.is_outage`).

    Returns:
        True for a busy dependency and for a storage refusal; False for storage, a database or a platform state out of
        reach.
    """
    return migrations_outages.is_busy(err) or (
        isinstance(err, platform_providers.StorageBackendUnavailableError)
        and not platform_providers.is_storage_unavailable(err)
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
    if not migrations_outages.is_outage(err):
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
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
) -> _Settled:
    """Reprocess one activity, convert its old streams when the reprocess did not rewrite them, and stamp it.

    Args:
        activity_id: The activity to settle.
        storage: The blob-storage provider the activity's file is retained in.
        isolation: The isolation provider the activity's file is parsed on.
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
        outcome = activity_ingestion_migration.reprocess_activity(activity_id, storage, isolation)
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


def run_batch(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Reprocess the activities below the current analysis version, and complete the migration when none are left.

    Lists the next ids and settles them one by one until none are left or the time budget is spent. At least one
    activity is settled per call, so every pass makes progress. Nothing here holds a database session across a
    storage read: each step opens and closes its own.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        isolation: The isolation provider the activities' files are parsed on.
        state: The platform state provider the retried failures of an activity are counted in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when activities may be left and the caller must run it again; False when none are, the migration is
        executed and the merge is requested.

    Raises:
        Exception: An outage or a busy dependency (:func:`_is_retried`); the activity it hit is left unstamped.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Activity reprocess started",
            extra=core_logger.context(
                due=activity_ingestion_migration.count_activities_to_reprocess(), migration=MIGRATION_ID, console=True
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished = _walk(storage, isolation, state, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk settled.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity reprocess in progress",
            extra=migrations_walk.counts_context(
                WALK, summary, console=True, left=activity_ingestion_migration.count_activities_to_reprocess()
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Activity reprocess finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Activity reprocess finished with activities that kept data in the layout of an earlier release",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    migrations_activity_merge.request_merge()
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    deadline: float | None,
    counts: dict[str, int],
) -> bool:
    """Settle the activities below the current analysis version one by one, counting what each pass does.

    Args:
        storage: The blob-storage provider the activities' files are retained in.
        isolation: The isolation provider the activities' files are parsed on.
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
            settled = _settle(activity_id, storage, isolation, state)
            counts["reprocessed"] += settled.reprocessed
            counts["skipped"] += not settled.reprocessed
            counts["converted"] += settled.converted
            counts["failed"] += settled.failed
            if deadline is not None and time.monotonic() >= deadline:
                return False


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


def request_reprocess() -> None:
    """Ask for the reprocess to run while an activity is below the current version (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped and for an activity stored later.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_reprocess,
            "request the activity reprocess while activities are below the current analysis version",
        ),
    )


def handle_reprocess_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the reprocess (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_reprocess_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the reprocess as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_reprocess_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-reprocess-v{activities_computation.ANALYSIS_VERSION}-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=REPROCESS_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_REPROCESS_REQUESTED,
    payload=migrations_events.ActivityReprocessRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=lambda _state: activity_ingestion_migration.count_activities_to_reprocess(),
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-reprocess", workers=1, max_pending=2),
    totals=("reprocessed", "skipped", "converted", "failed"),
    kept_state=(),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
