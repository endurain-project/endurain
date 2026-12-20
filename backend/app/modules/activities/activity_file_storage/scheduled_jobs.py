"""Scheduled work owned by the activity-file-storage package."""

import jasil.runtime as platform_runtime

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity_file_storage.service as activity_file_storage_service
import modules.activities.computation as activities_computation
import modules.server_settings.integration_service as server_settings_integration

logger = core_logger.get_logger(__name__)

SWEEP_LOCK_NAME = "activity_file_sweep"


def sweep_orphaned_activity_files() -> None:
    """Resolve the retained source files a crash or a lost event left behind.

    The net for the cleanup subscriber. Files past the configured retention are first marked ``deleting``. The row
    sweep is a database query: it deletes the files of crashed uploads and, through the recent deletion tombstones,
    of activities whose deletion event was lost, and finishes the deletions that failed. Scheduler-invoked, with no
    request to carry the provider, so this entry point resolves it; the scheduler's lock keeps it to one replica. The
    sweep runs when the expiry fails, and the failure is still raised.
    """
    storage = platform_runtime.get_active_platform().storage
    try:
        expire_retained_files()
    finally:
        # The sweep runs when the expiry raised; the error then reaches the scheduler once, chained to a sweep error,
        # which logs the whole chain.
        removed = activity_file_storage_service.sweep(storage)
        if removed:
            logger.info("Removed orphaned activity source files", extra=core_logger.context(removed=removed))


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
