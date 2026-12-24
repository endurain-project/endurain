"""The Garmin Connect module's scheduled work, declared by the module that owns it.

The four-hourly health-stats pull, which queues one sync per linked user, the five-minute redispatch of the
health range syncs a rate limit deferred, and the re-encryption of the stored tokens after the FERNET_KEY list
changes. The activity pull is one refresh job per linked user,
queued by activity ingestion. Declared here so the composition root can collect them without
``core.scheduler`` importing a provider.
"""

import jasil.runtime as platform_runtime

import core.key_rotation as core_key_rotation
import core.scheduler as core_scheduler
import modules.garmin.constants as garmin_constants
import modules.garmin.rate_limit_store as garmin_rate_limit_store
import modules.garmin.service as garmin_service
import modules.garmin.sync_service as garmin_sync_service
import modules.garmin.sync_state_store as garmin_sync_state_store

HEALTH_SYNC_LOCK = "garmin_health_sync"

HEALTH_REDISPATCH_LOCK = "garmin_health_redispatch"

REENCRYPT_LOCK_NAME = "garmin_reencrypt"

reencrypt_stored_secrets = core_key_rotation.reencrypt_job(garmin_service.reencrypt_stored_secrets)


def sync_recent_health() -> None:
    """Queue the last day of Garmin Connect health stats for every linked user."""
    state = platform_runtime.get_state()
    garmin_sync_service.sync_recent_health(
        garmin_sync_state_store.GarminSyncStateStore(state), garmin_rate_limit_store.GarminRateLimitStore(state)
    )


def redispatch_deferred_health_syncs() -> None:
    """Queue again the Garmin Connect health range syncs whose rate limit has cleared.

    Scheduler-invoked, with no request to carry the providers, so this entry point resolves them.
    """
    platform = platform_runtime.get_active_platform()
    garmin_sync_service.redispatch_deferred_health_syncs(
        garmin_sync_state_store.GarminSyncStateStore(platform.state),
        garmin_rate_limit_store.GarminRateLimitStore(platform.state),
        platform.clock,
    )


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Return the Garmin Connect module's recurring scheduled jobs.

    Returns:
        The module's scheduled jobs, for the composition root to register.
    """
    return (
        core_scheduler.ScheduledJob(
            sync_recent_health,
            240,
            "retrieve last day Garmin Connect users health data",
            lock_name=HEALTH_SYNC_LOCK,
        ),
        core_scheduler.ScheduledJob(
            redispatch_deferred_health_syncs,
            garmin_constants.HEALTH_REDISPATCH_MINUTES,
            "queue again Garmin Connect health syncs whose rate limit cleared",
            lock_name=HEALTH_REDISPATCH_LOCK,
        ),
    )


def schedule_recent_health() -> None:
    """Queue one backfill of the last day of Garmin Connect health stats.

    It runs under the recurring pull's lock, so a restart of several replicas
    pulls once and startup never waits on Garmin round trips.
    """
    core_scheduler.run_once(
        sync_recent_health,
        job_id="endurain_garmin_recent_health_oneshot",
        description="recent Garmin Connect health pull",
        lock_name=HEALTH_SYNC_LOCK,
    )
