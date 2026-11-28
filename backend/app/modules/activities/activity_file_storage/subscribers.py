"""Event subscriber removing an activity's retained source file on deletion.

Mirrors the thumbnail cleanup subscriber: a durable ``*_for_event`` core that
**raises** so the durable-job runner can retry, and an ``on_*`` bus subscriber
that **swallows** so a cleanup failure never breaks activity deletion. The event
names the file row the deleted activity referenced; the file is removed unless
another activity references it. An activity with no file row (its file was
stored before rows existed) has its file deleted by activity id.

The reconciliation net is a database sweep (:mod:`scheduled_jobs`): it finds the
rows a crash left ``pending`` or ``deleting``, and, through the deletion tombstones of
the last days, the files a lost event left unreferenced.
"""

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.logger as core_logger
import modules.activities.activity.events as activity_events
import modules.activities.activity_file_storage.files as activity_file_storage_files
import modules.activities.activity_file_storage.service as activity_file_storage_service

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber id (independent of module path) so job history and
# dedup survive refactors.
ACTIVITY_FILE_CLEANUP_SUBSCRIBER_ID = "activity_file_storage.cleanup"


def cleanup_activity_file_for_event(event: Event) -> None:
    """Delete a deleted activity's retained source file; raises on failure.

    The durable-job handler for ``activity.deleted``: errors propagate so the
    runner retries, and both removals are idempotent.

    Args:
        event: The ``activity.deleted`` event (payload ``{"activity_id": uuid}``).
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityDeletedPayload, event)
    storage = platform_runtime.get_active_platform().storage
    if payload.file_id is None:
        activity_file_storage_files.delete_legacy_files(payload.activity_id, storage)
    else:
        activity_file_storage_service.release_unreferenced(payload.file_id, storage)
    logger.debug(
        "Cleaned up the retained source file of a deleted activity",
        extra=core_logger.context(activity_id=payload.activity_id, file_id=payload.file_id),
    )


# Bus subscriber: deletes a deleted activity's source file, swallowing errors so
# a cleanup failure never breaks activity deletion.
on_activity_deleted_cleanup_file = best_effort(cleanup_activity_file_for_event)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the source-file cleanup subscriber for ``activity.deleted``.

    Called once at startup before the event bus is started.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_DELETED, on_activity_deleted_cleanup_file)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the source-file cleanup handler as a durable job subscriber.

    Used when durable jobs are enabled: the outbox relay fans ``activity.deleted``
    out into a job keyed by this subscriber id, and the worker resolves it back to
    the raising ``*_for_event`` core.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        activity_events.ACTIVITY_DELETED,
        ACTIVITY_FILE_CLEANUP_SUBSCRIBER_ID,
        cleanup_activity_file_for_event,
    )
