"""The health syncs' scheduled work: the recent pull of every linked user and the redispatch of deferred ranges."""

import jasil.runtime as platform_runtime

import core.scheduler as core_scheduler
import modules.health.health_ingestion.constants as health_ingestion_constants
import modules.health.health_ingestion.sync_service as health_ingestion_sync_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store

RECENT_SYNC_LOCK = "health_recent_sync"

REDISPATCH_LOCK = "health_sync_redispatch"


def sync_recent() -> None:
    """Queue the recent days of every user linked to a health provider."""
    health_ingestion_sync_service.sync_recent(
        health_ingestion_sync_state_store.HealthSyncStateStore(platform_runtime.get_state())
    )


def redispatch_deferred() -> None:
    """Queue again the health range syncs whose rate limit has cleared."""
    health_ingestion_sync_service.redispatch_deferred(
        health_ingestion_sync_state_store.HealthSyncStateStore(platform_runtime.get_state()),
        platform_runtime.get_active_platform().clock,
    )


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the recurring scheduled jobs of the health syncs.

    Returns:
        The module's scheduled jobs, for the composition root to register.
    """
    return (
        core_scheduler.ScheduledJob(
            sync_recent,
            health_ingestion_constants.RECENT_SYNC_MINUTES,
            "pull the recent health data of every linked user",
            lock_name=RECENT_SYNC_LOCK,
        ),
        core_scheduler.ScheduledJob(
            redispatch_deferred,
            health_ingestion_constants.REDISPATCH_MINUTES,
            "queue again the health syncs whose rate limit cleared",
            lock_name=REDISPATCH_LOCK,
        ),
    )


def schedule_recent() -> None:
    """Queue one pull of the recent health data at startup.

    It runs under the recurring pull's lock, so a restart of several replicas pulls once and startup never waits on a
    provider.
    """
    core_scheduler.run_once(
        sync_recent,
        job_id="endurain_health_recent_oneshot",
        description="recent health pull",
        lock_name=RECENT_SYNC_LOCK,
    )
