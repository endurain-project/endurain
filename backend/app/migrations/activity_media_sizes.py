"""Read the size of the activity media stored before it was recorded, as a resumable job.

The data migration the ``migrations`` table tracks as row 28, walked in bounded passes (:mod:`migrations.walk`). Media
records its size when it is stored; the media stored before v2027.1 has none and counts as 0 in the storage an account
uses until this walk reads it. It runs with the API open.

The walk visits the media records without a size in id order, one at a time, each written in its own transaction. The
size comes from the storage's metadata, so no file is downloaded, and it is written only while the record names the
same file and has no size, so a conversion that replaced the file meanwhile keeps the size it recorded. A record whose
file is missing keeps no size and is counted as skipped. The walk keeps the last record it visited in the platform
state, so the next pass resumes after it and a record left without a size is not visited again. The migration is marked
executed when no record without a size is left after the position. A dependency that is out of reach or busy
(:func:`migrations.outages.is_outage`) stops the pass with the record it hit not visited, so a later pass reads it; any
other failure is logged and the walk moves on. A busy dependency is counted per record
(:func:`migrations.outages.is_retried`): a record it stops :data:`migrations.outages.MAX_RETRIED_FAILURES` times is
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
import modules.activities.activity_media.migration_service as activity_media_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 28
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_media_sizes"
SIZES_SUBSCRIBER_ID = "migrations.activity_media_sizes"

#: Media records listed at a time.
_BATCH_SIZE = 100


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last media record the walk visited, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The media record's id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _write_position(media_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(media_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def _count_left(state: platform_providers.StateProvider) -> int:
    """Count the media records the walk has not visited yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The media records without a size after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_media_migration.count_media_without_size_after(_read_position(state))


def run_batch(
    storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Read the size of the media after the walk's position, and complete the migration at the end.

    Lists the next media records and reads each one's size until none are left or the time budget is spent. At least
    one record is visited per call, so every pass makes progress.

    Args:
        storage: The storage provider the sizes are read from.
        _isolation: Unused: the walk parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when media may be left and the caller must run it again; False when none are, and the migration is
        executed.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the record it hit is
            not visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Activity media size reading started",
            extra=core_logger.context(
                media=activity_media_migration.count_media_without_size_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        finished, position = _walk(storage, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every record the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity media size reading in progress",
            extra=migrations_walk.counts_context(
                WALK,
                summary,
                console=True,
                left=activity_media_migration.count_media_without_size_after(position),
            ),
        )
        return True
    migrations_walk.finish(WALK, state)
    logger.info(
        "Activity media size reading finished", extra=migrations_walk.counts_context(WALK, summary, console=True)
    )
    if summary["failed"]:
        logger.error(
            "Activity media size reading finished with media whose size could not be read",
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
    """Read the sizes after a position one media record at a time, counting what each one gave.

    Args:
        storage: The storage provider the sizes are read from.
        state: The platform state provider the walk's position and the retried failures of a record are kept in.
        position: The last media record the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each record is visited.

    Returns:
        Whether no media is left, and the last record visited.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the record it hit is
            not visited.
    """
    while True:
        records = activity_media_migration.list_media_without_size_after(position, _BATCH_SIZE)
        if not records:
            return True, position
        for record in records:
            try:
                filled = activity_media_migration.fill_media_size(record.media_path, storage)
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, record.id, state):
                    raise
                logger.error(
                    "Could not read the size of an activity media file; the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(media_id=record.id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["filled" if filled else "skipped"] += 1
            position = record.id
            _write_position(record.id, state)
            migrations_outages.forget_retried_failures(WALK.name, record.id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the walk has work: its migration is not executed.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        return any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))


def request_activity_media_sizes() -> None:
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
            request_activity_media_sizes,
            "request the sizes of the activity media stored before them while the migration is not executed",
        ),
    )


def handle_activity_media_sizes_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_media_sizes_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_activity_media_sizes_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-media-sizes-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=SIZES_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_MEDIA_SIZES_REQUESTED,
    payload=migrations_events.ActivityMediaSizesRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-media-sizes", workers=1, max_pending=2),
    totals=("filled", "skipped", "failed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
