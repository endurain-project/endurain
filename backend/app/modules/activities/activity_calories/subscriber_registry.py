"""Subscriber registration and reconciliation for activity calories."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.activities.activity_calories.scheduled_jobs as activity_calories_scheduled_jobs
import modules.activities.activity_calories.subscribers as activity_calories_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register calorie bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    activity_calories_subscribers.register_bus_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register calorie durable handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    activity_calories_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = tuple(
    DurableSubscriberNet(subscriber_id, activity_calories_scheduled_jobs.run_calorie_sweep)
    for subscriber_id in (
        activity_calories_subscribers.CREATED_SUBSCRIBER_ID,
        activity_calories_subscribers.UPDATED_SUBSCRIBER_ID,
        activity_calories_subscribers.BODY_PROFILE_SUBSCRIBER_ID,
        activity_calories_subscribers.WEIGHT_SUBSCRIBER_ID,
        activity_calories_subscribers.WEIGHT_PRIORITY_SUBSCRIBER_ID,
        activity_calories_subscribers.CATCH_UP_SUBSCRIBER_ID,
    )
)
