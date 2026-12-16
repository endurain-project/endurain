"""Subscriber registration and reconciliation for training efforts."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.training.training_load.scheduled_jobs as training_load_scheduled_jobs
import modules.training.training_load.subscribers as training_load_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register training effort bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    training_load_subscribers.register_bus_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register training effort durable handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    training_load_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = tuple(
    DurableSubscriberNet(subscriber_id, training_load_scheduled_jobs.run_effort_sweep)
    for subscriber_id in (
        training_load_subscribers.CREATED_SUBSCRIBER_ID,
        training_load_subscribers.UPDATED_SUBSCRIBER_ID,
    )
)
