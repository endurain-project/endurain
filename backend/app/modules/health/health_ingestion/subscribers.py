"""Durable-job subscriber of the health syncs.

The channel is durable-delivery only: without ``JOBS_ENABLED`` the same body runs on an in-process pool.
"""

import jasil.runtime as platform_runtime
from jasil.jobs import ContinueJob
from jasil.jobs.registry import JobHandlerRegistry

import core.sync_runner as core_sync_runner
import modules.health.health_ingestion.events as health_ingestion_events
import modules.health.health_ingestion.sync_service as health_ingestion_sync_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store

SYNC_REQUESTED_SUBSCRIBER_ID = "health.sync_requested"


def run_sync(payload: health_ingestion_events.HealthSyncRequestedPayload, will_retry: bool) -> None:
    """Run one pass of a queued sync over the platform state.

    Args:
        payload: What to run.
        will_retry: Whether a durable worker runs it again if it raises.

    Raises:
        ContinueJob: When a range sync stopped at its pass budget with windows left; the same job resumes at its cursor.
    """
    outcome = health_ingestion_sync_service.run_sync(
        payload,
        health_ingestion_sync_state_store.HealthSyncStateStore(platform_runtime.get_state()),
        will_retry=will_retry,
    )
    if outcome is core_sync_runner.SyncOutcome.MORE_LEFT:
        raise ContinueJob(reason="health sync stopped at its pass budget")


def close_sync(payload: health_ingestion_events.HealthSyncRequestedPayload) -> None:
    """Close a sync the runner gave up on.

    Args:
        payload: What was to run.
    """
    health_ingestion_sync_service.close_dead_lettered_sync(
        payload, health_ingestion_sync_state_store.HealthSyncStateStore(platform_runtime.get_state())
    )


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the health sync as a durable job, with the dead-letter hook that closes it.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    core_sync_runner.register_sync_job(
        registry,
        health_ingestion_events.HEALTH_SYNC_REQUESTED,
        SYNC_REQUESTED_SUBSCRIBER_ID,
        health_ingestion_events.HealthSyncRequestedPayload,
        run=run_sync,
        close=close_sync,
    )
