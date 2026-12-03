"""Durable command registration for the COROS module."""

from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import modules.coros.subscribers as coros_subscribers


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the COROS command handlers.

    Args:
        registry: The durable-handler registry to register on.
    """
    coros_subscribers.register_durable_handlers(registry)


DURABLE_SUBSCRIBER_NETS: tuple[DurableSubscriberNet, ...] = (
    DurableSubscriberNet(
        coros_subscribers.UNLINK_REQUESTED_SUBSCRIBER_ID,
        None,
        exempt_reason=(
            "An unlink is a command to revoke the user's COROS token, not durable derived state; the user "
            "queues it again if it fails, and activities are a separate ingestion job."
        ),
    ),
)
