"""Durable-job subscribers for the Garmin Connect module.

The gear and activity file routes answer 202 and hand the work here, because a sync is a chain of
Garmin round trips that does not belong on a request thread. The channel is durable-delivery
only: without ``JOBS_ENABLED`` the routes run the same body on an in-process pool.
"""

import jasil.runtime as platform_runtime
from jasil.jobs.registry import JobHandlerRegistry

import core.sync_runner as core_sync_runner
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.events as garmin_events
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.sync_service as garmin_sync_service
import modules.integrations.garmin.sync_state_store as garmin_sync_state_store

SYNC_REQUESTED_SUBSCRIBER_ID = "garmin.sync_requested"


def _as_health_sync(
    payload: garmin_events.SyncRequestedPayload,
) -> health_ingestion_integration.HealthSyncRequestedPayload | None:
    """Return the shared health sync a payload asks for, or ``None`` when it asks for something else.

    Only a sync queued before health syncs had an event of their own asks for one. It runs as the same job.
    """
    if payload.kind != garmin_constants.SyncKind.HEALTH:
        return None
    return health_ingestion_integration.HealthSyncRequestedPayload.model_validate(
        {
            "user_id": payload.user_id,
            "job_id": payload.job_id,
            "provider": garmin_constants.PROVIDER_NAME,
            "start_date": payload.start_date,
            "end_date": payload.end_date,
        }
    )


def _run_sync(payload: garmin_events.SyncRequestedPayload, will_retry: bool) -> None:
    """Run a queued sync over the platform state.

    Args:
        payload: What to run.
        will_retry: Whether a durable worker runs it again if it raises.
    """
    health_sync = _as_health_sync(payload)
    if health_sync is not None:
        health_ingestion_integration.run_sync_job(health_sync, will_retry)
        return
    state = platform_runtime.get_state()
    garmin_sync_service.run_sync(
        payload,
        garmin_sync_state_store.GarminSyncStateStore(state),
        garmin_rate_limit_store.GarminRateLimitStore(state),
        will_retry=will_retry,
    )


def _close_sync(payload: garmin_events.SyncRequestedPayload) -> None:
    """Close a sync the runner gave up on.

    Args:
        payload: What was to run.
    """
    health_sync = _as_health_sync(payload)
    if health_sync is not None:
        health_ingestion_integration.close_sync_job(health_sync)
        return
    garmin_sync_service.close_dead_lettered_sync(
        payload, garmin_sync_state_store.GarminSyncStateStore(platform_runtime.get_state())
    )


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register the Garmin Connect sync as a durable job, with the dead-letter hook that closes it.

    Args:
        registry: The durable-subscriber registry to register on.
    """
    core_sync_runner.register_sync_job(
        registry,
        garmin_events.GARMIN_SYNC_REQUESTED,
        SYNC_REQUESTED_SUBSCRIBER_ID,
        garmin_events.SyncRequestedPayload,
        run=_run_sync,
        close=_close_sync,
    )
