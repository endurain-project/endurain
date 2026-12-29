"""Durable command registration for the health ingestion module."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import modules.health.health_ingestion.subscribers as health_ingestion_subscribers


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the health sync's command handler.

    Args:
        registry: The durable-handler registry to register on.
    """
    health_ingestion_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        health_ingestion_subscribers.SYNC_REQUESTED_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "A sync is a command to re-read a provider's days, not durable derived state; "
            "the recurring recent pull is a separate scheduled job."
        ),
    ),
)
