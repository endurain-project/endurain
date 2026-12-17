"""Merge the activities of one effort that were stored apart before v0.22, as a resumable job.

The data migration the ``migrations`` table tracks as row 16, walked in bounded passes (:mod:`migrations.walk`). v0.22
attaches a recording of an effort its owner already has to the activity they have, but two recordings stored before it
stay two activities: a device file and a GPX upload of one run, or a duplicate stored hidden. This merges each such
pair (``activity_ingestion.merge_service``); a pair whose owner-filled fields conflict is left apart and logged.

It runs once no activity is below the current analysis version, as the matching reads the starts, ends and sports the
reprocess recomputes; the reprocess requests it when its walk ends. The walk visits the users who own activities in id
order, one at a time, and keeps the last one it finished in the platform state, so the next pass resumes after it. A
walk whose position is lost starts over, which merges nothing twice: a merged pair is gone. The migration is marked
executed when no user is left. A dependency that is out of reach or busy (:func:`migrations.outages.is_outage`) stops
the pass with the user it hit not finished, so a later pass merges that user; any other failure is logged and the walk
moves on. A busy dependency or a storage refusal is counted per user (:func:`migrations.outages.is_retried`): a user
it stops :data:`migrations.outages.MAX_RETRIED_FAILURES` times is counted as failed and the walk moves on, so one user
whose merge always meets, say, a statement timeout does not hold back the users after them. When the walk ends it
requests the threshold detection (row 23), which reads the merged activities.
"""

import time
import uuid
from datetime import datetime

import jasil.providers as platform_providers
from jasil.events import Event
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.database as core_database
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.outages as migrations_outages
import migrations.threshold_detection as migrations_threshold_detection
import migrations.walk as migrations_walk
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 16
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_merge"
MERGE_SUBSCRIBER_ID = "migrations.activity_merge"

#: Users listed at a time.
_BATCH_SIZE = 20


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last user the walk finished, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The user id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _count_users_left(state: platform_providers.StateProvider) -> int:
    """Count the users the walk has not finished yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The users who own activities after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_ingestion_migration.count_owners_after(_read_position(state))


def _write_position(user_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(user_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def run_batch(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Merge the activities of one effort of the users after the walk's position, and complete the migration at the end.

    Lists the next users and merges each one's activities until none are left or the time budget is spent. At least one
    user is finished per call, so every pass makes progress.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        isolation: Unused: the merge parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when users may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the user it hit is not
            finished.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Activity merge started",
            extra=core_logger.context(
                users=activity_ingestion_migration.count_owners_after(position), migration=MIGRATION_ID, console=True
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(storage, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every user the walk finished.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity merge in progress",
            extra=migrations_walk.counts_context(
                WALK, summary, console=True, left=activity_ingestion_migration.count_owners_after(position)
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Activity merge finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Activity merge finished with users whose activities could not be merged",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    migrations_threshold_detection.request_threshold_detection()
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Merge the activities of the users after a position one user at a time, counting what each one gave.

    Args:
        storage: The blob-storage provider the activities' media is stored in.
        state: The platform state provider the walk's position and the retried failures of a user are kept in.
        position: The last user the walk finished, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each user is finished.

    Returns:
        Whether no user is left, and the last user finished.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the user it hit is not
            finished.
    """
    while True:
        user_ids = activity_ingestion_migration.list_owner_ids_after(position, _BATCH_SIZE)
        if not user_ids:
            return True, position
        for user_id in user_ids:
            try:
                merged = activity_ingestion_migration.merge_same_efforts(user_id, storage)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, user_id, state):
                    raise
                logger.error(
                    "Could not merge the activities of one effort of a user; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["merged"] += merged.merged
                counts["conflicts"] += merged.conflicts
                counts["unmovable"] += merged.unmovable
                counts["changed"] += merged.changed
            counts["users"] += 1
            position = user_id
            _write_position(user_id, state)
            migrations_outages.forget_retried_failures(WALK.name, user_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the merge has work: it is not executed, and no activity waits for the reprocess it reads.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        pending = any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))
    return pending and not activity_ingestion_migration.list_activities_to_reprocess(1)


def request_merge() -> None:
    """Ask for the merge to run while it has work (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a request not made.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_merge,
            "request the merge of the activities of one effort stored before v0.22 while it is not executed",
        ),
    )


def handle_merge_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the merge (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_merge_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the merge as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_merge_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-merge-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=MERGE_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_MERGE_REQUESTED,
    payload=migrations_events.ActivityMergeRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_users_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-merge", workers=1, max_pending=2),
    totals=("users", "merged", "conflicts", "unmovable", "changed", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
