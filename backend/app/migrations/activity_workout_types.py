"""Give the activities stored as a workout for want of a type theirs from their retained files, as a resumable job.

The data migration the ``migrations`` table tracks as row 29, walked in bounded passes (:mod:`migrations.walk`), with
the API open: an activity not corrected yet is a workout, as it was before the upgrade.

A file imported before its sport had a type (climbing, mountaineering, kitesurfing), or before the name the file gives
the sport was known (cross-country skiing, ice skating, snowboarding, e-biking, table tennis), was stored as a workout.
The walk gives such an activity its type and reads it again, with its climbs. It visits the activities stored as a
workout that reference a retained file, and the multisport ones with such a leg, in id order, one at a time, each in
its own transaction, so a pass checks its time budget after each. A file that names another sport leaves its activity
listed, so the walk keeps the last activity it visited in the platform state and the next pass resumes after it instead
of reading the file again; a walk whose position is lost starts over, which corrects nothing twice. The migration is
marked executed when no such activity is left after the position. An activity whose file names another sport, or that
changed meanwhile, is counted as skipped; one whose file is gone from storage or cannot be parsed is logged and counted
as failed, and the walk moves on. A dependency that is out of reach or busy (:func:`migrations.outages.is_outage`)
stops the pass with the activity it hit not visited, so a later pass settles it. A busy dependency or a storage refusal
is counted per activity (:func:`migrations.outages.is_retried`): an activity it stops
:data:`migrations.outages.MAX_RETRIED_FAILURES` times is counted as failed and the walk moves on.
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
import migrations.walk as migrations_walk
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 29
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_workout_types"
TYPES_SUBSCRIBER_ID = "migrations.activity_workout_types"

#: Activities listed at a time.
_BATCH_SIZE = 100


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last activity the walk visited, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The activity id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _write_position(activity_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(activity_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def _count_left(state: platform_providers.StateProvider) -> int:
    """Count the activities the walk has not visited yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The activities with a workout's file after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_ingestion_migration.count_workout_files_after(_read_position(state))


def run_batch(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Correct the types of the activities after the walk's position, and complete the migration at the end.

    Lists the next activities and corrects each one until none are left or the time budget is spent. At least
    one activity is visited per call, so every pass makes progress.

    Args:
        storage: The blob-storage provider the files are retained in.
        isolation: The isolation provider the files are parsed on.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when activities may be left and the caller must run it again; False when none are, and the migration
        is executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Workout type correction started",
            extra=core_logger.context(
                activities=activity_ingestion_migration.count_workout_files_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(storage, isolation, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Workout type correction in progress",
            extra=migrations_walk.counts_context(
                WALK,
                summary,
                console=True,
                left=activity_ingestion_migration.count_workout_files_after(position),
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Workout type correction finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Workout type correction finished with activities whose file could not be read",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Correct the types after a position one activity at a time, counting what each one gave.

    Args:
        storage: The blob-storage provider the files are retained in.
        isolation: The isolation provider the files are parsed on.
        state: The platform state provider the walk's position and the retried failures of an activity are kept in.
        position: The last activity the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each activity is visited.

    Returns:
        Whether no activities are left, and the last activity visited.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    while True:
        activity_ids = activity_ingestion_migration.list_activities_with_workout_file_after(position, _BATCH_SIZE)
        if not activity_ids:
            return True, position
        for activity_id in activity_ids:
            try:
                corrected = activity_ingestion_migration.correct_workout_types(activity_id, storage, isolation)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, activity_id, state):
                    raise
                logger.error(
                    "Could not read the type of an activity from its file; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["corrected" if corrected else "skipped"] += 1
            position = activity_id
            _write_position(activity_id, state)
            migrations_outages.forget_retried_failures(WALK.name, activity_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the walk has work: its migration is not executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def request_activity_workout_types() -> None:
    """Ask for the walk to run while it has work (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a request not made.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_activity_workout_types,
            "request the correction of the types of activities stored as a workout while the migration is not executed",
        ),
    )


def handle_activity_workout_types_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_workout_types_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_activity_workout_types_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-workout-types-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=TYPES_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_WORKOUT_TYPES_REQUESTED,
    payload=migrations_events.ActivityWorkoutTypesRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-workout-types", workers=1, max_pending=2),
    totals=("corrected", "skipped", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
