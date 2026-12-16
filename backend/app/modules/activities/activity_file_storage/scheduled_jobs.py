"""Scheduled work owned by the activity-file-storage package."""

import jasil.runtime as platform_runtime

import core.blob_sweep as core_blob_sweep
import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.service as activity_file_storage_service
import modules.activities.computation as activities_computation
import modules.server_settings.integration_service as server_settings_integration

logger = core_logger.get_logger(__name__)

SWEEP_LOCK_NAME = "activity_file_sweep"


def sweep_orphaned_activity_files() -> None:
    """Resolve the retained source files a crash or a lost event left behind.

    The net for the cleanup subscriber. Files past the configured retention are first marked ``deleting``. The row
    sweep is a database query: it deletes the files of crashed uploads and, through the recent deletion tombstones,
    of activities whose deletion event was lost, and finishes the deletions that failed. A second pass lists the
    ``processed/`` prefix, the files stored before rows existed, and deletes those no row names and whose activity is
    gone or is a top-level activity with a file row of its own; a leg's is kept (see ``live_processed_keys``).
    Scheduler-invoked, with no request to carry the provider, so this entry point resolves it; the scheduler's lock
    keeps it to one replica. A step that fails does not stop the others, and the failure is still raised.
    """
    storage = platform_runtime.get_active_platform().storage
    removed_files = removed_legacy = 0
    try:
        expire_retained_files()
    finally:
        # Each step runs when an earlier one raised; the error then reaches the scheduler once, chained to the
        # later one, which logs the whole chain.
        try:
            removed_files = activity_file_storage_service.sweep(storage)
        finally:
            try:
                removed_legacy = core_blob_sweep.sweep_unreferenced_blobs(
                    storage,
                    activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA,
                    activity_file_storage_service.live_processed_keys,
                    prefix="processed/",
                )
            finally:
                if removed_files or removed_legacy:
                    logger.info(
                        "Removed orphaned activity source files",
                        extra=core_logger.context(removed=removed_files, removed_legacy=removed_legacy),
                    )


def expire_retained_files() -> None:
    """Mark the retained files past the configured retention ``deleting``, so the sweep removes them.

    Does nothing while files are kept forever, and while the server settings are unavailable. A file an activity
    below the current analysis version references is kept, as the reprocess still needs it.
    """
    try:
        with core_database.SessionLocal() as db:
            policy = server_settings_integration.get_activity_file_retention(db)
    except core_exceptions.ServiceUnavailableError:
        logger.warning("Server settings are unavailable; no retained activity file is expired")
        return
    max_age = policy.expiry_age()
    if max_age is None:
        return
    expired = activity_file_storage_service.expire_files(max_age, activities_computation.ANALYSIS_VERSION)
    if expired:
        logger.info("Expired retained activity source files", extra=core_logger.context(expired=expired))


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the retained-file reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            sweep_orphaned_activity_files,
            1440,
            "remove retained activity source files nothing references",
            lock_name=SWEEP_LOCK_NAME,
        ),
    )
