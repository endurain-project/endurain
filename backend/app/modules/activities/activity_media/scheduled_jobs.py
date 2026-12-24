"""Scheduled work owned by the activity-media package."""

import jasil.runtime as platform_runtime

import core.database as core_database
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity_media.service as activity_media_service
import modules.activities.activity_media.webp_conversion_service as webp_conversion_service

logger = core_logger.get_logger(__name__)

SWEEP_LOCK_NAME = "activity_media_sweep"
WEBP_CONVERSION_REQUEST_LOCK_NAME = "activity_photo_webp_conversion_request"


def sweep_orphaned_media() -> None:
    """Delete media blobs whose activity no longer exists.

    The storage-side net for the cleanup subscriber. Scheduler-invoked, with no
    request to carry the provider, so this entry point resolves it; the scheduler's
    lock keeps it to one replica.
    """
    platform = platform_runtime.get_active_platform()
    removed = activity_media_service.sweep_orphaned_media(platform.storage)
    if removed:
        logger.info("Removed orphaned activity media blobs", extra=core_logger.context(removed=removed))


def request_webp_conversion() -> None:
    """Ask for a pass that converts the stored photos to WebP, while that is switched on and has work.

    Scheduler-invoked, with no request to carry the clock or a session, so this entry point resolves the clock and
    the state and opens the session. It converts nothing: a subscriber of the request runs the pass.
    """
    platform = platform_runtime.get_active_platform()
    with core_database.SessionLocal() as db:
        webp_conversion_service.request_conversion(platform.clock.now(), platform.state, db)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the media reconciliation jobs.

    Returns:
        The jobs to schedule.
    """
    return (
        core_scheduler.ScheduledJob(
            sweep_orphaned_media,
            1440,
            "remove activity media blobs whose activity is gone",
            lock_name=SWEEP_LOCK_NAME,
        ),
        core_scheduler.ScheduledJob(
            request_webp_conversion,
            60,
            "request a pass that converts activity photos to webp",
            lock_name=WEBP_CONVERSION_REQUEST_LOCK_NAME,
        ),
    )
