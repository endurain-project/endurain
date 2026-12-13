"""Build the heatmap tracks of the activity samples stored without one, as a resumable job.

The data migration the ``migrations`` table tracks as row 18, walked in bounded passes (:mod:`migrations.walk`). A
samples row is stored with its heatmap track, by the v0.22 reprocess of older activities too; a row a v0.22 beta stored
has none, so its activity adds nothing to its owner's heatmap until this walk builds it. The API stays open while it
runs: a heatmap that is still filling in only looks incomplete.

The walk visits the activities whose samples have positions and no track in id order, one at a time, each in its own
transaction, and keeps the last one it visited in the platform state, so the next pass resumes after it. A walk whose
position is lost starts over, which builds nothing twice: a stored track is no longer listed, and a track another writer
stores meanwhile is left alone. The migration is marked executed when no activity is left after the position. A
dependency that is out of reach or busy (:func:`migrations.outages.is_outage`) stops the pass with the activity it hit
not visited, so a later pass builds it; any other failure is logged and the walk moves on. A busy dependency is counted
per activity (:func:`migrations.outages.is_retried`): an activity it stops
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
import modules.activities.activity_streams.migration_service as activity_streams_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 18
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_heatmap_tracks"
HEATMAP_TRACKS_SUBSCRIBER_ID = "migrations.activity_heatmap_tracks"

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


def _count_left(_state: platform_providers.StateProvider) -> int:
    """Count the activities whose samples have positions and no heatmap track.

    Args:
        _state: Unused: what is left is read from the database, not from the walk's position.

    Returns:
        The number of such activities.
    """
    return activity_streams_migration.count_samples_missing_heatmap_track()


def run_batch(
    _storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Build the missing heatmap tracks after the walk's position, and complete the migration at the end.

    Lists the next activities and builds each one's track until none are left or the time budget is spent. At least
    one activity is visited per call, so every pass makes progress.

    Args:
        _storage: Unused: the tracks are built from the database, but every walk's pass is handed it.
        _isolation: Unused: no file is parsed, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when activities may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Heatmap track backfill started",
            extra=core_logger.context(
                activities=activity_streams_migration.count_samples_missing_heatmap_track(),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished = _walk(state, _read_position(state), deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Heatmap track backfill in progress",
            extra=migrations_walk.counts_context(
                WALK, summary, console=True, left=activity_streams_migration.count_samples_missing_heatmap_track()
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Heatmap track backfill finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Heatmap track backfill finished with activities whose track could not be built",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    return False


def _walk(
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> bool:
    """Build the missing heatmap tracks after a position one activity at a time, counting what each one gave.

    Args:
        state: The platform state provider the walk's position and the retried failures of an activity are kept in.
        position: The last activity the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each activity is visited.

    Returns:
        Whether no activity is left.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    while True:
        activity_ids = activity_streams_migration.list_activity_ids_missing_heatmap_track(position, _BATCH_SIZE)
        if not activity_ids:
            return True
        for activity_id in activity_ids:
            try:
                stored = activity_streams_migration.store_missing_heatmap_track(activity_id)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, activity_id, state):
                    raise
                logger.error(
                    "Could not build the heatmap track of an activity; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["stored" if stored else "skipped"] += 1
            position = activity_id
            _write_position(activity_id, state)
            migrations_outages.forget_retried_failures(WALK.name, activity_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False


def _is_due() -> bool:
    """Return whether the backfill has work: it is not executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def request_heatmap_tracks() -> None:
    """Ask for the backfill to run while it has work (:func:`migrations.walk.request`)."""
    migrations_walk.request(WALK)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the hourly request, the net for a pass lost, dead-lettered or stopped, and for a request not made.

    Returns:
        The jobs to schedule.
    """
    return (
        migrations_walk.recurring_job(
            WALK,
            request_heatmap_tracks,
            "request the build of the heatmap tracks of the samples stored without one while it is not executed",
        ),
    )


def handle_heatmap_tracks_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the backfill (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_heatmap_tracks_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the backfill as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_heatmap_tracks_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-heatmap-tracks-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=HEATMAP_TRACKS_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_HEATMAP_TRACKS_REQUESTED,
    payload=migrations_events.ActivityHeatmapTracksRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-heatmap-tracks", workers=1, max_pending=2),
    totals=("stored", "skipped", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
