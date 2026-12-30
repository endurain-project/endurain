"""Event subscribers removing an activity's media files on deletion, and converting the stored photos to WebP.

Mirrors the thumbnail and source-file cleanup subscribers: a durable
``*_for_event`` core that **raises** so the durable-job runner can retry, and an
``on_*`` bus subscriber that **swallows** so a cleanup failure never breaks
activity deletion.

Without this, deleting an activity removed its ``activity_media`` rows (they
cascade) but left the image files on disk forever — a storage leak, and a privacy
problem, since an athlete deleting an activity reasonably expects its photos to
go with it. Bulk paths (account deletion, unlinking a provider) publish the same
event, so they are covered too.

Cleanup is keyed on the activity id rather than the stored paths, because the
rows holding those paths are already gone by the time the event is handled.

A failed delete raises, so the durable runner retries it. The scheduled
``sweep_orphaned_media`` job is the reconciliation net for blobs left behind when
the event is lost or exhausts its retries.

When an administrator switches on the storage of photos as WebP, one subscriber requests the conversion of the stored
photos and another runs it, a bounded pass at a time. The hourly ``request_webp_conversion`` job is their net.
"""

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs import ContinueJob
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.config as core_config
import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity.events as activity_events
import modules.activities.activity_media.events as activity_media_events
import modules.activities.activity_media.scheduled_jobs as activity_media_scheduled_jobs
import modules.activities.activity_media.service as activity_media_service
import modules.activities.activity_media.webp_conversion_service as webp_conversion_service
import modules.server_settings.events as server_settings_events

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber ids (independent of module path) so job history and
# dedup survive refactors.
ACTIVITY_MEDIA_CLEANUP_SUBSCRIBER_ID = "activity_media.cleanup"
WEBP_ENABLED_SUBSCRIBER_ID = "activity_media.webp_enabled"
WEBP_CONVERSION_SUBSCRIBER_ID = "activity_media.webp_conversion"


def cleanup_activity_media_for_event(event: Event) -> None:
    """Delete a deleted activity's media files; raises on failure.

    The durable-job handler for ``activity.deleted``: errors propagate so the
    runner retries. Keyed by activity id, so the already-cascaded rows are not
    needed and the delete is idempotent.

    Args:
        event: The ``activity.deleted`` event (payload ``{"activity_id": uuid}``).
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityDeletedPayload, event)
    activity_media_service.delete_media_files_for_activity(
        payload.activity_id, platform_runtime.get_active_platform().storage
    )
    logger.debug(
        "Deleted media files for deleted activity",
        extra=core_logger.context(activity_id=payload.activity_id),
    )


# Bus subscriber: deletes a deleted activity's media files, swallowing errors so
# a cleanup failure never breaks activity deletion.
on_activity_deleted_cleanup_media = best_effort(cleanup_activity_media_for_event)


def request_webp_conversion_for_event(event: Event) -> None:
    """Request the conversion of the stored photos once photos are stored as WebP; raises on failure.

    Args:
        event: The ``server_settings.activity_photos_webp_enabled`` event.
    """
    platform_event_versioning.parse_payload(server_settings_events.ActivityPhotosWebpEnabledPayload, event)
    activity_media_scheduled_jobs.request_webp_conversion()
    logger.debug("Requested the conversion of the stored photos, if any is left to convert")


# Bus subscriber: swallows any error, as the hourly job requests the conversion again.
on_photos_webp_enabled = best_effort(request_webp_conversion_for_event)


def _run_webp_conversion_pass(event: Event) -> bool:
    """Run one bounded pass of the photo conversion, unless another one holds its lock.

    Args:
        event: The ``activity_media.webp_conversion_requested`` event.

    Returns:
        Whether another pass is to take up what this one left.
    """
    platform_event_versioning.parse_payload(activity_media_events.WebpConversionRequestedPayload, event)
    platform = platform_runtime.get_active_platform()
    work_left = core_scheduler.run_locked_job(
        webp_conversion_service.LOCK_NAME,
        webp_conversion_service.run_pass,
        platform.storage,
        platform.state,
        platform.clock,
        core_config.durable_pass_seconds(),
    )
    return bool(work_left)


def convert_photos_for_event(event: Event) -> None:
    """Durable handler: run one pass of the photo conversion; raises on failure so the worker retries.

    Args:
        event: The ``activity_media.webp_conversion_requested`` event.

    Raises:
        ContinueJob: When work is left, so the same job runs the next pass.
    """
    if _run_webp_conversion_pass(event):
        raise ContinueJob(reason="photo conversion pass finished with photos left")
    logger.debug("Handled a photo conversion request")


def _convert_photos_in_process(event: Event) -> None:
    """Run one pass of the photo conversion and request the next, so it takes its turn with the pool's other work."""
    if _run_webp_conversion_pass(event):
        with core_database.SessionLocal() as db:
            webp_conversion_service.request_next_pass(db)


# Bus subscriber for the non-durable profile: swallows any error, as the hourly job requests the conversion again.
on_webp_conversion_requested = best_effort(_convert_photos_in_process)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the media cleanup subscriber and the one that requests the photo conversion.

    Called once at startup before the event bus is started.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_DELETED, on_activity_deleted_cleanup_media)
    events.subscribe(server_settings_events.ACTIVITY_PHOTOS_WEBP_ENABLED, on_photos_webp_enabled)


def register_enrichment_bus_subscribers(events: EventBusProvider) -> None:
    """Register the photo conversion, long work nobody waits on.

    Called once at startup before the event bus is started.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_media_events.WEBP_CONVERSION_REQUESTED, on_webp_conversion_requested)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the media handlers as durable job subscribers.

    Used when durable jobs are enabled: the outbox relay fans each event out into a job keyed by its
    subscriber id, and the worker resolves it back to the raising ``*_for_event`` core.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        activity_events.ACTIVITY_DELETED,
        ACTIVITY_MEDIA_CLEANUP_SUBSCRIBER_ID,
        cleanup_activity_media_for_event,
    )
    registry.register(
        server_settings_events.ACTIVITY_PHOTOS_WEBP_ENABLED,
        WEBP_ENABLED_SUBSCRIBER_ID,
        request_webp_conversion_for_event,
    )
    registry.register(
        activity_media_events.WEBP_CONVERSION_REQUESTED,
        WEBP_CONVERSION_SUBSCRIBER_ID,
        convert_photos_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
