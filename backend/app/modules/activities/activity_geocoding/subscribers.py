"""Event subscribers reverse-geocoding activity locations off the ingestion path.

Mirrors the thumbnail subscriber pattern: a durable ``*_for_event`` core that
**raises** so the durable-job runner can retry and eventually dead-letter, and an
``on_*`` bus subscriber that **swallows** so a geocoding failure never breaks
activity import. A lookup the rate limit or an upstream failure held back is
deferred on the durable path, which books its turn rather than waiting for it, and
left to the backfill on the bus, which waits briefly for its turn. The scheduled
backfill (``scheduled_jobs.run_missing_location_backfill``) is the reconciliation
net for any activity the create-path handler misses (delivery dropped on the
best-effort bus, a held-back lookup, etc.), and runs at once when a bulk import ends.
"""

from datetime import datetime

import jasil.event_versioning as platform_event_versioning
import jasil.runtime as platform_runtime
from jasil.events import Event
from jasil.jobs import DeferJob
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.job_queues as core_job_queues
import core.logger as core_logger
import core.scheduler as core_scheduler
import modules.activities.activity.events as activity_events
import modules.activities.activity_geocoding.scheduled_jobs as activity_geocoding_scheduled_jobs
import modules.activities.activity_geocoding.service as activity_geocoding_service
import modules.activities.activity_ingestion.events as activity_ingestion_events

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber id (independent of module path) so job history and
# dedup survive refactors.
GEOCODING_SUBSCRIBER_ID = "activity_geocoding.reverse_geocode"
CATCH_UP_SUBSCRIBER_ID = "activity_geocoding.catch_up_bulk_import"


def _geocode_created_activity(
    payload: activity_events.ActivityCreatedPayload,
    *,
    reservation_key: str | None = None,
    max_wait_seconds: float = activity_geocoding_service.LOOKUP_MAX_WAIT_SECONDS,
) -> datetime | None:
    """Resolve and store a created activity's location.

    Args:
        payload: The ``activity.created`` payload.
        reservation_key: Books the lookup's turn instead of waiting for it, for a caller that
            defers a held-back lookup.
        max_wait_seconds: The longest a lookup without a reservation key waits for its turn.

    Returns:
        When to look it up again if the lookup was held back, else None.
    """
    with core_database.SessionLocal() as db:
        return activity_geocoding_service.geocode_and_store_activity_location(
            payload.activity_id,
            platform_runtime.get_active_platform().geocoding,
            db,
            reservation_key=reservation_key,
            max_wait_seconds=max_wait_seconds,
        )


def geocode_activity_for_event(event: Event) -> None:
    """Reverse-geocode a created activity's location; raises on failure.

    The durable-job handler for ``activity.created``: any error propagates so the
    runner retries and eventually dead-letters the job. A lookup the rate limit or
    an upstream failure held back ends with ``DeferJob``, so the job runs again
    when the provider says, without spending an attempt. The lookup waits for no turn
    under the rate limit: it books the next one under the event id, which holds across
    the job's retries, so the worker is free for other jobs meanwhile. No-ops for activities
    without a GPS stream or whose coordinates do not resolve.

    Args:
        event: The ``activity.created`` event (payload
            ``{"activity_id": "<uuid>", "user_id": "<uuid>", ...}``).

    Raises:
        DeferJob: When the lookup was held back; ``retry_at`` is when to look again.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    retry_at = _geocode_created_activity(payload, reservation_key=event.event_id)
    if retry_at is not None:
        raise DeferJob(retry_at, reason="reverse geocoding lookup held back by the rate limit or the upstream")
    logger.debug(
        "Handled reverse geocoding for created activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def _geocode_activity_on_bus(event: Event) -> None:
    """Reverse-geocode a created activity, leaving a held-back lookup to the backfill.

    Bus subscribers share a small pool, so the lookup never waits for its turn.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    if _geocode_created_activity(payload, max_wait_seconds=0) is not None:
        logger.debug(
            "Left a held-back reverse geocoding lookup to the backfill",
            extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
        )


def catch_up_bulk_import_for_event(event: Event) -> None:
    """Geocode the activities a finished bulk import left without a location; raises on failure.

    Runs the location backfill under its scheduler lock, on both profiles: network work, so on the enrichment pool or
    queue, behind the lookups already waiting there.

    Args:
        event: The ``activity.bulk_import_finished`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_ingestion_events.BulkImportFinishedPayload, event)
    if not payload.files_imported:
        logger.debug("Skipped the reverse geocoding catch-up of a bulk import that added nothing")
        return
    core_scheduler.run_locked_job(
        activity_geocoding_scheduled_jobs.BACKFILL_LOCK_NAME,
        activity_geocoding_scheduled_jobs.run_missing_location_backfill,
    )
    logger.debug("Handled the end of a bulk import for reverse geocoding")


# Bus subscriber: reverse-geocodes the activity, swallowing any error so a
# geocoding failure never breaks activity import (the scheduled backfill
# re-resolves any missed activities).
on_activity_created_geocode = best_effort(_geocode_activity_on_bus)
on_bulk_import_finished_catch_up = best_effort(catch_up_bulk_import_for_event)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the geocoding subscribers.

    Called once at startup before the event bus is started. They wait on the network.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_geocode)
    events.subscribe(activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, on_bulk_import_finished_catch_up)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the geocoding handler as a durable job subscriber.

    Used when durable jobs are enabled: the outbox relay fans ``activity.created``
    out into a retryable job keyed by this subscriber id, and the worker resolves
    it back to the raising ``*_for_event`` core.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(
        activity_events.ACTIVITY_CREATED,
        GEOCODING_SUBSCRIBER_ID,
        geocode_activity_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
    registry.register(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        CATCH_UP_SUBSCRIBER_ID,
        catch_up_bulk_import_for_event,
        queue=core_job_queues.ENRICHMENT,
    )
