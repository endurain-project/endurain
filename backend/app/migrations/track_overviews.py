"""Compute the track overview of the samples stored before it, as a resumable job.

The data migration the ``migrations`` table tracks as row 18, walked in bounded passes (:mod:`migrations.walk`). The
global map draws each activity's samples through their track overview, which samples get when they are stored; the
samples a v0.22 beta stored before the overview existed have none. The walk fills them in activity id order, one
committed batch at a time, and keeps the last activity it filled in the platform state, so the next pass resumes after
it. A walk whose position is lost starts over, which computes nothing twice: a filled row is not read again. The
migration is marked executed when no samples row without an overview is left. A dependency that is out of reach or busy
(:func:`migrations.outages.is_outage`) stops the pass before its batch commits, so a later pass fills that batch.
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
import migrations.walk as migrations_walk
import modules.activities.activity_streams.migration_service as activity_streams_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 18
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "track_overviews"
OVERVIEWS_SUBSCRIBER_ID = "migrations.track_overviews"

#: Samples rows filled and committed at a time. Each row carries the position of every sample of its activity, so one
#: batch holds up to a few million positions in memory.
_BATCH_SIZE = 50


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last activity whose samples the walk filled, or ``None`` when it starts from the first.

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
    """Count the samples rows the walk has not filled yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The samples rows without a track overview after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_streams_migration.count_samples_without_overview_after(_read_position(state))


def run_batch(
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Fill the track overview of the samples after the walk's position, and complete the migration at the end.

    Fills one committed batch after another until none is left or the time budget is spent. At least one batch is
    filled per call, so every pass makes progress.

    Args:
        storage: Unused: the overview is computed from the stored samples, but every walk's pass is handed it.
        isolation: Unused: the walk parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position is kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when samples may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_outage`); the batch it hit is not
            committed.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Track overview computation started",
            extra=core_logger.context(
                samples=activity_streams_migration.count_samples_without_overview_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every batch the walk committed.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Track overview computation in progress",
            extra=migrations_walk.counts_context(
                WALK,
                summary,
                console=True,
                left=activity_streams_migration.count_samples_without_overview_after(position),
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info(
        "Track overview computation finished", extra=migrations_walk.counts_context(WALK, summary, console=True)
    )
    return False


def _walk(
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Fill the samples after a position one committed batch at a time, counting the rows each batch filled.

    Args:
        state: The platform state provider the walk's position is kept in.
        position: The last activity whose samples the walk filled, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each batch commits.

    Returns:
        Whether no samples are left, and the last activity filled.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_outage`); the batch it hit is not
            committed.
    """
    while filled := activity_streams_migration.fill_track_overviews_after(position, _BATCH_SIZE):
        counts["samples"] += len(filled)
        position = filled[-1]
        _write_position(position, state)
        if deadline is not None and time.monotonic() >= deadline:
            return False, position
    return True, position


def _is_due() -> bool:
    """Return whether the walk has work: its migration is not executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def request_track_overviews() -> None:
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
            request_track_overviews,
            "request the track overviews of the samples stored before them while the migration is not executed",
        ),
    )


def handle_track_overviews_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.track_overviews_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_track_overviews_requested, registry)


def _request_id(now: datetime) -> str:
    return f"track-overviews-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=OVERVIEWS_SUBSCRIBER_ID,
    requested_event=migrations_events.TRACK_OVERVIEWS_REQUESTED,
    payload=migrations_events.TrackOverviewsRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("track-overviews", workers=1, max_pending=2),
    totals=("samples",),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
