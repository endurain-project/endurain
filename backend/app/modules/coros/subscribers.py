"""Durable-job subscribers for the COROS module."""

import jasil.runtime as platform_runtime
from jasil.jobs.registry import JobHandlerRegistry

import core.sync_runner as core_sync_runner
import modules.coros.events as coros_events
import modules.coros.sync_state_store as coros_sync_state_store
import modules.coros.unlink_service as coros_unlink_service

UNLINK_REQUESTED_SUBSCRIBER_ID = "coros.unlink_requested"


def _run_unlink(payload: coros_events.UnlinkRequestedPayload, will_retry: bool) -> None:
    """Run one queued unlink over the platform state.

    Args:
        payload: What to run.
        will_retry: Whether a durable worker runs it again if it raises.
    """
    coros_unlink_service.run_unlink(
        payload,
        coros_sync_state_store.CorosSyncStateStore(platform_runtime.get_state()),
        will_retry=will_retry,
    )


def _close_unlink(payload: coros_events.UnlinkRequestedPayload) -> None:
    """Close an unlink the runner gave up on.

    Args:
        payload: What was to run.
    """
    coros_unlink_service.close_dead_lettered_unlink(
        payload, coros_sync_state_store.CorosSyncStateStore(platform_runtime.get_state())
    )


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the COROS unlink as a durable job.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    core_sync_runner.register_sync_job(
        registry,
        coros_events.COROS_UNLINK_REQUESTED,
        UNLINK_REQUESTED_SUBSCRIBER_ID,
        coros_events.UnlinkRequestedPayload,
        run=_run_unlink,
        close=_close_unlink,
    )
