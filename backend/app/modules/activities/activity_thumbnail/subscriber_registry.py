"""Subscriber registration and reconciliation for activity thumbnails."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.activities.activity_thumbnail.scheduled_jobs as activity_thumbnail_scheduled_jobs
import modules.activities.activity_thumbnail.subscribers as activity_thumbnail_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register thumbnail bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    activity_thumbnail_subscribers.register_bus_subscribers(events)


def register_enrichment_bus_subscribers(events: EventBusProvider) -> None:
    """Register the thumbnail bus subscribers that do network work.

    Args:
        events: The event bus to subscribe on.
    """
    activity_thumbnail_subscribers.register_enrichment_bus_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register thumbnail durable handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    activity_thumbnail_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_GENERATE_SUBSCRIBER_ID,
        activity_thumbnail_scheduled_jobs.request_thumbnail_backfill,
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_RERENDER_SUBSCRIBER_ID,
        activity_thumbnail_scheduled_jobs.request_thumbnail_backfill,
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_CATCH_UP_SUBSCRIBER_ID,
        activity_thumbnail_scheduled_jobs.request_thumbnail_backfill,
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_CLEANUP_SUBSCRIBER_ID,
        activity_thumbnail_scheduled_jobs.sweep_orphaned_thumbnails,
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_SETTINGS_CHANGED_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "This is an explicit admin-triggered re-render command. Durable mode "
            "commits its outbox event atomically; without durable jobs the admin "
            "can repeat the settings update if scheduling fails."
        ),
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_SPORT_CHANGED_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "A lost re-render leaves the previous thumbnail, correct apart from the colour of the line; durable mode "
            "commits the event with the edit, and the next sport change or a tile re-render draws it again."
        ),
    ),
    DurableSubscriberNet(
        activity_thumbnail_subscribers.THUMBNAIL_BACKFILL_SUBSCRIBER_ID,
        None,
        exempt_reason="The scheduler publishes a new request every hour, so a lost one is replaced within the hour.",
    ),
)
