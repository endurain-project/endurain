"""Subscriber registration and reconciliation for training efforts and daily loads."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider

import modules.training.training_load.scheduled_jobs as training_load_scheduled_jobs
import modules.training.training_load.subscribers as training_load_subscribers


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register training effort and daily load bus subscribers.

    Args:
        events: The event bus to subscribe on.
    """
    training_load_subscribers.register_bus_subscribers(events)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register training effort and daily load durable handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    training_load_subscribers.register_durable_handlers(registry)


# The effort subscribers also recompute the loads, which the effort sweep's settles request and the load sweep
# drains.
DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    tuple(
        DurableSubscriberNet(subscriber_id, training_load_scheduled_jobs.run_effort_sweep)
        for subscriber_id in (
            training_load_subscribers.CREATED_SUBSCRIBER_ID,
            training_load_subscribers.UPDATED_SUBSCRIBER_ID,
        )
    )
    + tuple(
        DurableSubscriberNet(subscriber_id, training_load_scheduled_jobs.run_load_sweep)
        for subscriber_id in training_load_subscribers.RECOMPUTE_SUBSCRIBER_IDS
    )
    + (
        DurableSubscriberNet(
            training_load_subscribers.CATCH_UP_SUBSCRIBER_ID, training_load_scheduled_jobs.run_effort_sweep
        ),
    )
)
