"""Event subscribers settling an activity's training effort off the ingestion path.

A durable ``*_for_event`` core **raises** so the durable-job runner can retry and eventually dead-letter, and an
``on_*`` bus subscriber **swallows** so a failed settle never breaks activity import. The hourly sweep
(``scheduled_jobs.run_effort_sweep``) is the reconciliation net for whatever these miss.
"""

import jasil.event_versioning as platform_event_versioning
from jasil.events import Event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider
from jasil.subscribers import best_effort

import core.database as core_database
import core.logger as core_logger
import modules.activities.activity.events as activity_events
import modules.training.training_load.service as training_load_service

logger = core_logger.get_logger(__name__)

# Stable durable-subscriber ids (independent of module path) so job history and dedup survive refactors.
CREATED_SUBSCRIBER_ID = "training_load.settle_effort_created"
UPDATED_SUBSCRIBER_ID = "training_load.settle_effort_updated"


def settle_created_effort_for_event(event: Event) -> None:
    """Settle the training effort of a created activity; raises on failure.

    Args:
        event: The ``activity.created`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityCreatedPayload, event)
    with core_database.SessionLocal() as db:
        training_load_service.settle_effort(payload.activity_id, db)
    logger.debug(
        "Handled training effort for created activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


def settle_updated_effort_for_event(event: Event) -> None:
    """Settle the training effort of an activity whose analysis was applied; raises on failure.

    An update that does not write ``analysis_version`` leaves the samples as they were, so it changes no effort.

    Args:
        event: The ``activity.updated`` event.
    """
    payload = platform_event_versioning.parse_payload(activity_events.ActivityUpdatedPayload, event)
    if "analysis_version" not in payload.changed_fields:
        return
    with core_database.SessionLocal() as db:
        training_load_service.settle_effort(payload.activity_id, db)
    logger.debug(
        "Handled training effort for updated activity",
        extra=core_logger.context(activity_id=str(payload.activity_id), user_id=payload.user_id),
    )


# Bus subscribers: swallow any error so a failed settle never breaks the write that published the event; the sweep
# settles what they miss.
on_activity_created_settle_effort = best_effort(settle_created_effort_for_event)
on_activity_updated_settle_effort = best_effort(settle_updated_effort_for_event)


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register the training effort subscribers on the event bus.

    Args:
        events: The event-bus provider to subscribe on.
    """
    events.subscribe(activity_events.ACTIVITY_CREATED, on_activity_created_settle_effort)
    events.subscribe(activity_events.ACTIVITY_UPDATED, on_activity_updated_settle_effort)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the training effort handlers as durable job subscribers.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    registry.register(activity_events.ACTIVITY_CREATED, CREATED_SUBSCRIBER_ID, settle_created_effort_for_event)
    registry.register(activity_events.ACTIVITY_UPDATED, UPDATED_SUBSCRIBER_ID, settle_updated_effort_for_event)
