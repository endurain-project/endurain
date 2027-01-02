"""Subscriber registration and reconciliation for training threshold detection."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.training.training_threshold_detection.scheduled_jobs as detection_scheduled_jobs
import modules.training.training_threshold_detection.subscribers as detection_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register threshold detection bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    detection_subscribers.register_bus_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register threshold detection durable handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    detection_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = tuple(
    DurableSubscriberNet(subscriber_id, detection_scheduled_jobs.run_detection_sweep)
    for subscriber_id in (
        detection_subscribers.CREATED_SUBSCRIBER_ID,
        detection_subscribers.UPDATED_SUBSCRIBER_ID,
        detection_subscribers.SPORT_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.HIDDEN_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.THRESHOLD_USE_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.ENTERED_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.BODY_PROFILE_SUBSCRIBER_ID,
        detection_subscribers.CATCH_UP_SUBSCRIBER_ID,
    )
)
