"""Draw the stored map thumbnails again in the colours of their sports, as a resumable job.

The data migration the ``migrations`` table tracks as row 20, walked in bounded passes (:mod:`migrations.walk`), with
the API open: a thumbnail not drawn again yet is only the wrong colour. A thumbnail draws its route in the colour of its
sport, and a multisport activity's one line per leg; the thumbnails stored before were drawn in one colour.

The walk visits the activities that have a thumbnail in id order, one at a time, each render in its own transaction, so
a pass checks its time budget after each. Each render replaces the stored image in place, so an activity never shows no
thumbnail. A drawn thumbnail is still listed, so the walk keeps the last activity it visited in the platform state and
the next pass resumes after it; a walk whose position is lost starts over and draws the thumbnails again. The migration
is marked executed when no activity with a thumbnail is left after the position. A render that is skipped (the route is
gone) leaves the old thumbnail. A dependency that is out of reach or busy (:func:`migrations.outages.is_outage`), the
map tile server among them, stops the pass with the activity it hit not visited, so a later pass draws it; any other
failure is logged, the old thumbnail stays and the walk moves on. A busy dependency is counted per activity
(:func:`migrations.outages.is_retried`): an activity it stops :data:`migrations.outages.MAX_RETRIED_FAILURES` times is
counted as failed and the walk moves on.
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
import modules.activities.activity_thumbnail.migration_service as activity_thumbnail_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 20
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "thumbnail_colors"
COLORS_SUBSCRIBER_ID = "migrations.thumbnail_colors"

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
    """Count the thumbnails the walk has not drawn again yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The activities with a thumbnail after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_thumbnail_migration.count_thumbnails_after(_read_position(state))


def run_batch(
    storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Draw the thumbnails after the walk's position again, and complete the migration at the end.

    Lists the next activities and draws each one's thumbnail until none are left or the time budget is spent. At least
    one activity is visited per call, so every pass makes progress.

    Args:
        storage: The blob-storage provider the thumbnails are stored in.
        _isolation: Unused: the walk parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when thumbnails may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Thumbnail recolouring started",
            extra=core_logger.context(
                thumbnails=activity_thumbnail_migration.count_thumbnails_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(storage, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every activity the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Thumbnail recolouring in progress",
            extra=migrations_walk.counts_context(
                WALK,
                summary,
                console=True,
                left=activity_thumbnail_migration.count_thumbnails_after(position),
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info("Thumbnail recolouring finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Thumbnail recolouring finished with thumbnails that could not be drawn again",
            extra=core_logger.context(failed=summary["failed"], migration=MIGRATION_ID, console=True),
        )
    return False


def _walk(
    storage: platform_providers.StorageProvider,
    state: platform_providers.StateProvider,
    position: uuid.UUID | None,
    deadline: float | None,
    counts: dict[str, int],
) -> tuple[bool, uuid.UUID | None]:
    """Draw the thumbnails after a position again one activity at a time, counting what each one gave.

    Args:
        storage: The blob-storage provider the thumbnails are stored in.
        state: The platform state provider the walk's position and the retried failures of an activity are kept in.
        position: The last activity the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each activity is visited.

    Returns:
        Whether no thumbnails are left, and the last activity visited.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the activity it hit is
            not visited.
    """
    while True:
        activity_ids = activity_thumbnail_migration.list_activity_ids_with_thumbnail_after(position, _BATCH_SIZE)
        if not activity_ids:
            return True, position
        for activity_id in activity_ids:
            try:
                rendered = activity_thumbnail_migration.rerender_thumbnail(activity_id, storage)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, activity_id, state):
                    raise
                logger.error(
                    "Could not draw the thumbnail of an activity again; it keeps the old one and the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(activity_id=activity_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["rendered" if rendered else "skipped"] += 1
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


def request_thumbnail_colors() -> None:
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
            request_thumbnail_colors,
            "request drawing the stored thumbnails again in the colours of their sports while the migration is not "
            "executed",
        ),
    )


def handle_thumbnail_colors_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.thumbnail_colors_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_thumbnail_colors_requested, registry)


def _request_id(now: datetime) -> str:
    return f"thumbnail-colors-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=COLORS_SUBSCRIBER_ID,
    requested_event=migrations_events.THUMBNAIL_COLORS_REQUESTED,
    payload=migrations_events.ThumbnailColorsRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("thumbnail-colors", workers=1, max_pending=2),
    totals=("rendered", "skipped", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
