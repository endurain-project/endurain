"""Compress the retained activity files stored before v0.23, as a resumable job.

The data migration the ``migrations`` table tracks as row 24, walked in bounded passes (:mod:`migrations.walk`). From
v0.23 on a retained activity file is stored gzip-compressed under ``files/{file_id}{ext}.gz``; a file stored before is
stored as it was uploaded, under ``files/{file_id}{ext}`` or, when the reprocess adopted it from the layout before file
rows existed, under ``processed/``. This walk stores each such file compressed and points its row at the new key. It
runs with the API open, so it is not in :data:`migrations.upgrade_service.WALKS_CLOSING_THE_API`: a reader tells a
compressed blob from an uncompressed one by its key's suffix, so a file reads the same before and after it is visited.

It runs once no activity is below the current analysis version: the reprocess may still adopt the files under
``processed/``, which this walk moves, so it requests the walk when it ends. The walk visits the retained files that
are not compressed in id order, one at a time, each in its own transaction, and keeps the last one it visited in the
platform state, so the next pass resumes after it. A compressed file is no longer listed, so a walk whose position is
lost does not compress it twice. A file whose blob is missing, or whose row changed while it was compressed (it was
deleted, or its key moved), is left as it is and counted as skipped. The migration is marked executed when no file is
left after the position and no replaced blob waits to be deleted.

A file's old blob is not deleted when the file is compressed: a reader (a download, a profile export reading a batch
of files, the reprocess) that looked the row up before it moved still holds the old key, and must find the blob. The
repoint records the old key in ``activity_file_replaced_blobs`` in the repoint's transaction, so a crash or a lost
platform state never forgets a blob, and a later pass deletes the blobs replaced at least
:data:`core.blob_sweep.MIN_AGE_SECONDS` ago, the age under which no sweep deletes a blob. The last ones are deleted by
an hourly request, which then marks the migration executed. Storage holds both copies of about an hour of the walk's
files at a time.

A dependency that is out of reach or busy (:func:`migrations.outages.is_outage`) stops the pass with the file it hit not
visited, so a later pass compresses it; any other failure is logged and the walk moves on. A busy dependency is counted
per file (:func:`migrations.outages.is_retried`): a file it stops :data:`migrations.outages.MAX_RETRIED_FAILURES` times
is counted as failed and the walk moves on.
"""

import time
import uuid
from datetime import datetime, timedelta

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.scheduler as core_scheduler
import migrations.crud as migrations_crud
import migrations.events as migrations_events
import migrations.outages as migrations_outages
import migrations.walk as migrations_walk
import modules.activities.activity_file_storage.migration_service as activity_file_storage_migration
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this job completes; the Alembic revision that adds the row names the same id.
MIGRATION_ID = 24
#: Held by a pass for as long as it runs, so two passes, on two replicas or on a worker and the pool, never overlap.
LOCK_NAME = "activity_file_compression"
COMPRESSION_SUBSCRIBER_ID = "migrations.activity_file_compression"

#: Files listed at a time.
_BATCH_SIZE = 100


def shutdown_pool() -> None:
    """Stop the pool without waiting and drop a queued pass.

    A pass that is running ends within its time budget and queues no next one; the walk resumes at the next start or
    hourly request.
    """
    WALK.pool.shutdown()


def _now() -> datetime:
    """Return the platform clock's time, which dates a replaced blob and the cutoff of the deleted ones.

    Returns:
        The current time.
    """
    return platform_runtime.get_active_platform().clock.now()


def _grace() -> timedelta:
    """Return how long a replaced blob is kept, so a reader that looked up its key still finds it.

    Returns:
        The time a blob must have been replaced for before the walk deletes it.
    """
    return timedelta(seconds=core_blob_sweep.MIN_AGE_SECONDS)


def _read_position(state: platform_providers.StateProvider) -> uuid.UUID | None:
    """Return the last file the walk visited, or ``None`` when it starts from the first.

    Args:
        state: The platform state provider the position is kept in.

    Returns:
        The file id.

    Raises:
        StateBackendUnavailableError: When the state is out of reach, which stops the pass.
    """
    raw = state.get(migrations_walk.state_key(WALK, "position"))
    return None if raw is None else uuid.UUID(raw.decode())


def _write_position(file_id: uuid.UUID, state: platform_providers.StateProvider) -> None:
    state.set(
        migrations_walk.state_key(WALK, "position"),
        str(file_id).encode(),
        ttl_seconds=migrations_walk.STATE_TTL_SECONDS,
    )


def _count_left(state: platform_providers.StateProvider) -> int:
    """Count the files the walk has not compressed yet.

    Args:
        state: The platform state provider the walk's position is kept in.

    Returns:
        The retained files that are not compressed after the walk's position.

    Raises:
        StateBackendUnavailableError: When the state is out of reach.
    """
    return activity_file_storage_migration.count_uncompressed_after(_read_position(state))


def run_batch(
    storage: platform_providers.StorageProvider,
    _isolation: platform_providers.IsolationProvider,
    state: platform_providers.StateProvider,
    time_budget: float | None,
) -> bool:
    """Delete the aged replaced blobs, compress the files after the walk's position, and complete the migration.

    Deletes the blobs replaced at least :func:`_grace` before the pass, then lists the next files and compresses each
    one until none are left or the time budget is spent. At least one file is visited per call, so every pass makes
    progress. When the files are exhausted but a replaced blob is not aged yet, the pass ends without completing the
    migration and without asking for another: the hourly request deletes the blob and completes it.

    Args:
        storage: The blob-storage provider the files are stored in.
        _isolation: Unused: the walk parses no file, but every walk's pass is handed it.
        state: The platform state provider the walk's position and totals are kept in.
        time_budget: Seconds after which to stop, or ``None`` to run to the end.

    Returns:
        True when files may be left and the caller must run it again; False when none are, and either the migration is
        executed or only the hourly request is left to complete it.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the file it hit is not
            visited.
    """
    deadline = None if time_budget is None else time.monotonic() + time_budget
    position = _read_position(state)
    if migrations_walk.is_walk_start(WALK, state):
        logger.info(
            "Activity file compression started",
            extra=core_logger.context(
                files=activity_file_storage_migration.count_uncompressed_after(position),
                migration=MIGRATION_ID,
                console=True,
            ),
        )
    counts = dict.fromkeys(WALK.totals, 0)
    try:
        counts["removed"] += activity_file_storage_migration.delete_replaced_before(_now() - _grace(), storage)
        finished, position = _walk(storage, state, position, deadline, counts)
    finally:
        # Counted however the pass ends, an outage included, so the summary covers every file the walk visited.
        totals = migrations_walk.add_to_totals(WALK, counts, state)
    summary = totals if totals is not None else counts
    if not finished:
        logger.info(
            "Activity file compression in progress",
            extra=migrations_walk.counts_context(
                WALK, summary, console=True, left=activity_file_storage_migration.count_uncompressed_after(position)
            ),
        )
        return True
    if activity_file_storage_migration.has_replaced_blobs():
        logger.info(
            "Activity file compression waits for the replaced files to age; the next hourly request removes them",
            extra=migrations_walk.counts_context(WALK, summary, console=True),
        )
        return False
    migrations_walk.finish(WALK, state)
    logger.info("Activity file compression finished", extra=migrations_walk.counts_context(WALK, summary, console=True))
    if summary["failed"]:
        logger.error(
            "Activity file compression finished with files that could not be compressed",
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
    """Compress the files after a position one at a time, counting what each one gave.

    Args:
        storage: The blob-storage provider the files are stored in.
        state: The platform state provider the walk's position and the retried failures of a file are kept in.
        position: The last file the walk visited, or ``None`` to start from the first.
        deadline: The ``time.monotonic()`` after which to stop, or ``None`` to run to the end.
        counts: The pass's counts by name; updated in place as each file is visited.

    Returns:
        Whether no files are left, and the last file visited.

    Raises:
        Exception: A dependency out of reach or busy (:func:`migrations.outages.is_retried`); the file it hit is not
            visited.
    """
    while True:
        refs = activity_file_storage_migration.list_uncompressed_after(position, _BATCH_SIZE)
        if not refs:
            return True, position
        for ref in refs:
            try:
                compressed = activity_file_storage_migration.compress_file(ref, storage, _now())
            except Exception as err:
                if migrations_outages.is_retried(err, WALK.name, ref.file_id, state):
                    raise
                logger.error(
                    "Could not compress an activity file; it stays as it is and the walk moves on",
                    exc_info=err,
                    extra=core_logger.context(file_id=ref.file_id, migration=MIGRATION_ID, console=True),
                )
                counts["failed"] += 1
            else:
                counts["compressed" if compressed else "skipped"] += 1
            position = ref.file_id
            _write_position(ref.file_id, state)
            migrations_outages.forget_retried_failures(WALK.name, ref.file_id, state)
            if deadline is not None and time.monotonic() >= deadline:
                return False, position


def _is_due() -> bool:
    """Return whether the walk has work: it is not executed, and no activity waits for the reprocess that adopts files.

    Returns:
        True when a pass is to be requested.
    """
    with core_database.SessionLocal() as db:
        pending = any(migration.id == MIGRATION_ID for migration in migrations_crud.get_migrations_not_executed(db))
    return pending and not activity_ingestion_migration.list_activities_to_reprocess(1)


def request_activity_file_compression() -> None:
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
            request_activity_file_compression,
            "request the compression of the activity files stored before v0.23 while the migration is not executed",
        ),
    )


def handle_activity_file_compression_requested(event: Event) -> None:
    """Durable handler: run one bounded pass of the walk (:func:`migrations.walk.handle_requested`).

    Args:
        event: The ``migrations.activity_file_compression_requested`` event.
    """
    migrations_walk.handle_requested(WALK, event)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the walk as a durable job subscriber on the enrichment queue.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    migrations_walk.register(WALK, handle_activity_file_compression_requested, registry)


def _request_id(now: datetime) -> str:
    return f"activity-file-compression-{now:%Y%m%d%H}"


WALK = migrations_walk.Walk(
    name=LOCK_NAME,
    migration_id=MIGRATION_ID,
    subscriber_id=COMPRESSION_SUBSCRIBER_ID,
    requested_event=migrations_events.ACTIVITY_FILE_COMPRESSION_REQUESTED,
    payload=migrations_events.ActivityFileCompressionRequestedPayload,
    request_id=_request_id,
    is_due=_is_due,
    remaining=_count_left,
    run_batch=run_batch,
    pool=core_local_pool.BoundedPool("activity-file-compression", workers=1, max_pending=2),
    totals=("compressed", "skipped", "failed", "removed"),
    kept_state=("position",),
)

DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (migrations_walk.subscriber_net(WALK),)
