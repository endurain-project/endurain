"""Application composition for installed module runtime contributions."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import jasil.audit as jasil_audit
import jasil.retention as jasil_retention
import jasil.settings as jasil_settings
from jasil.events import Event
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry
from jasil.providers import EventBusProvider, RealtimeProvider

import core.config as core_config
import core.database as core_database
import core.geocoding as core_geocoding
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.mail as core_mail
import core.scheduler as core_scheduler
import migrations.activity_best_efforts as migrations_activity_best_efforts
import migrations.activity_file_compression as migrations_activity_file_compression
import migrations.activity_heart_rate_sources as migrations_activity_heart_rate_sources
import migrations.activity_lengths as migrations_activity_lengths
import migrations.activity_media_sizes as migrations_activity_media_sizes
import migrations.activity_peaks as migrations_activity_peaks
import migrations.activity_reprocess as migrations_activity_reprocess
import migrations.activity_workout_types as migrations_activity_workout_types
import migrations.threshold_detection as migrations_threshold_detection
import migrations.thumbnail_colors as migrations_thumbnail_colors
import migrations.track_overviews as migrations_track_overviews
import migrations.training_efforts as migrations_training_efforts
import migrations.upgrade_service as migrations_upgrade_service
import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.scheduled_jobs as activity_scheduled_jobs
import modules.activities.activity.subscriber_registry as activity_subscriber_registry
import modules.activities.activity_best_efforts.integration_service as activity_best_efforts_integration
import modules.activities.activity_calories.integration_service as activity_calories_integration
import modules.activities.activity_calories.scheduled_jobs as activity_calories_scheduled_jobs
import modules.activities.activity_calories.subscriber_registry as activity_calories_subscriber_registry
import modules.activities.activity_climbs.integration_service as activity_climbs_integration
import modules.activities.activity_export.audit_actions as activity_export_audit_actions
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_file_storage.scheduled_jobs as activity_file_storage_scheduled_jobs
import modules.activities.activity_file_storage.subscriber_registry as activity_file_storage_subscriber_registry
import modules.activities.activity_geocoding.scheduled_jobs as activity_geocoding_scheduled_jobs
import modules.activities.activity_geocoding.subscriber_registry as activity_geocoding_subscriber_registry
import modules.activities.activity_ingestion.audit_actions as activity_ingestion_audit_actions
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_ingestion.scheduled_jobs as activity_ingestion_scheduled_jobs
import modules.activities.activity_ingestion.subscriber_registry as activity_ingestion_subscriber_registry
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_lengths.integration_service as activity_lengths_integration
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.integration_service as activity_media_integration
import modules.activities.activity_media.scheduled_jobs as activity_media_scheduled_jobs
import modules.activities.activity_media.subscriber_registry as activity_media_subscriber_registry
import modules.activities.activity_profile_transfer.integration_service as activity_profile_transfer_integration
import modules.activities.activity_sets.integration_service as activity_sets_integration
import modules.activities.activity_social.audit_actions as activity_social_audit_actions
import modules.activities.activity_social.integration_service as activity_social_integration
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.activity_thumbnail.constants as activity_thumbnail_constants
import modules.activities.activity_thumbnail.integration_service as activity_thumbnail_integration
import modules.activities.activity_thumbnail.scheduled_jobs as activity_thumbnail_scheduled_jobs
import modules.activities.activity_thumbnail.subscriber_registry as activity_thumbnail_subscriber_registry
import modules.activities.activity_workout_steps.integration_service as activity_workout_steps_integration
import modules.activities.contributor_registry as activities_contributor_registry
import modules.activities.contributors as activities_contributors
import modules.auth.account_security.audit_actions as account_security_audit_actions
import modules.auth.account_security.subscriber_registry as account_security_subscriber_registry
import modules.auth.api_keys.scheduled_jobs as api_keys_scheduled_jobs
import modules.auth.authentication.audit_actions as authentication_audit_actions
import modules.auth.authentication.subscriber_registry as authentication_subscriber_registry
import modules.auth.dependencies as auth_dependencies
import modules.auth.identity_provider_links.scheduled_jobs as identity_provider_links_scheduled_jobs
import modules.auth.identity_providers.audit_actions as identity_providers_audit_actions
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.scheduled_jobs as identity_providers_scheduled_jobs
import modules.auth.identity_providers.subscriber_registry as identity_providers_subscriber_registry
import modules.auth.known_devices.scheduled_jobs as known_devices_scheduled_jobs
import modules.auth.lockout.audit_actions as lockout_audit_actions
import modules.auth.login_audit.audit_actions as login_audit_actions
import modules.auth.mfa.scheduled_jobs as mfa_scheduled_jobs
import modules.auth.mfa_backup_codes.audit_actions as mfa_backup_codes_audit_actions
import modules.auth.oauth_state.scheduled_jobs as oauth_state_scheduled_jobs
import modules.auth.onboarding.audit_actions as onboarding_audit_actions
import modules.auth.onboarding.scheduled_jobs as onboarding_scheduled_jobs
import modules.auth.password_reset_tokens.audit_actions as password_reset_tokens_audit_actions
import modules.auth.password_reset_tokens.scheduled_jobs as password_reset_tokens_scheduled_jobs
import modules.auth.password_reset_tokens.subscriber_registry as password_reset_tokens_subscriber_registry
import modules.auth.rotated_refresh_tokens.scheduled_jobs as rotated_refresh_tokens_scheduled_jobs
import modules.auth.sessions.audit_actions as sessions_audit_actions
import modules.auth.sessions.scheduled_jobs as auth_sessions_scheduled_jobs
import modules.auth.sign_up_tokens.audit_actions as sign_up_tokens_audit_actions
import modules.auth.sign_up_tokens.scheduled_jobs as sign_up_tokens_scheduled_jobs
import modules.auth.sign_up_tokens.subscriber_registry as sign_up_tokens_subscriber_registry
import modules.followers.audit_actions as followers_audit_actions
import modules.followers.contributor_registry as followers_contributor_registry
import modules.followers.contributors as followers_contributors
import modules.followers.integration_service as followers_integration
import modules.gears.contributor_registry as gears_contributor_registry
import modules.gears.contributors as gears_contributors
import modules.gears.gear.constants as gear_constants
import modules.gears.gear.integration_service as gear_integration
import modules.gears.gear.scheduled_jobs as gear_scheduled_jobs
import modules.gears.gear.subscriber_registry as gear_subscriber_registry
import modules.gears.gear_components.constants as gear_components_constants
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.gears.gear_components.scheduled_jobs as gear_components_scheduled_jobs
import modules.health.health_data_sources.audit_actions as health_data_sources_audit_actions
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_fasting.integration_service as health_fasting_integration
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.health.health_ingestion.scheduled_jobs as health_ingestion_scheduled_jobs
import modules.health.health_ingestion.subscriber_registry as health_ingestion_subscriber_registry
import modules.health.health_poop.integration_service as health_poop_integration
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_targets.integration_service as health_targets_integration
import modules.health.health_water.integration_service as health_water_integration
import modules.health.health_weight.integration_service as health_weight_integration
import modules.health.scheduled_jobs as health_scheduled_jobs
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.integration_service as garmin_integration
import modules.integrations.garmin.scheduled_jobs as garmin_scheduled_jobs
import modules.integrations.garmin.subscriber_registry as garmin_subscriber_registry
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.integration_service as strava_integration
import modules.integrations.strava.scheduled_jobs as strava_scheduled_jobs
import modules.integrations.strava.subscriber_registry as strava_subscriber_registry
import modules.notifications.integration_service as notifications_integration
import modules.notifications.scheduled_jobs as notifications_scheduled_jobs
import modules.notifications.subscriber_registry as notifications_subscriber_registry
import modules.server_settings.audit_actions as server_settings_audit_actions
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.integration_service as server_settings_integration
import modules.server_settings.scheduled_jobs as server_settings_scheduled_jobs
import modules.training.training_load.events as training_load_events
import modules.training.training_load.integration_service as training_load_integration
import modules.training.training_load.scheduled_jobs as training_load_scheduled_jobs
import modules.training.training_load.subscriber_registry as training_load_subscriber_registry
import modules.training.training_threshold_detection.scheduled_jobs as threshold_detection_scheduled_jobs
import modules.training.training_threshold_detection.subscriber_registry as threshold_detection_subscriber_registry
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.training.training_zones.integration_service as training_zones_integration
import modules.users.contributor_registry as users_contributor_registry
import modules.users.contributors as users_contributors
import modules.users.users.audit_actions as users_audit_actions
import modules.users.users.constants as users_constants
import modules.users.users.integration_service as users_integration
import modules.users.users.scheduled_jobs as users_scheduled_jobs
import modules.users.users.subscriber_registry as users_subscriber_registry
import modules.users.users_default_gear.integration_service as users_default_gear_integration
import modules.users.users_goals.integration_service as users_goals_integration
import modules.users.users_profile.audit_actions as users_profile_audit_actions
import modules.users.users_profile.constants as users_profile_constants
import modules.users.users_profile.contracts as users_profile_contracts
import modules.users.users_profile.integration_service as users_profile_integration
import modules.users.users_profile.scheduled_jobs as users_profile_scheduled_jobs
import modules.users.users_profile.subscriber_registry as users_profile_subscriber_registry
import modules.users.users_streaks.constants as users_streaks_constants
import modules.users.users_streaks.integration_service as users_streaks_integration
import modules.websocket.subscriber_registry as websocket_subscriber_registry

logger = core_logger.get_logger(__name__)

#: How long the mail and geocoding settings are reused before the database is read again.
_SETTINGS_CACHE_SECONDS = 5.0

# Small on purpose: derived work (training data, cleanup, notifications) must not
# compete with request threads for the process. A subscriber past the queue bound is
# dropped and left to its reconciliation net, so a burst cannot grow the queue without limit.
_deferred_pool = core_local_pool.BoundedPool("event-subscriber", workers=2, max_pending=500)
# The subscribers that wait on the network at a provider's pace (map tiles, reverse geocoding), the in-process
# counterpart of the durable enrichment queue: they hold their threads for long, so they get their own and cannot push
# the quick work, or an email, out of the other pool.
_enrichment_pool = core_local_pool.BoundedPool("enrichment-subscriber", workers=2, max_pending=500)

#: The events whose subscribers wait for a slot instead of being dropped: they repair what a full pool dropped, and
#: are published when a burst has just filled the pools.
_NEVER_DROPPED_EVENTS = frozenset(
    {
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        training_load_events.TRAINING_LOAD_EFFORTS_CAUGHT_UP,
    }
)
#: The longest the publisher of one of those events waits for the slot, which a full pool frees as soon as a job ends.
_SLOT_WAIT_SECONDS = 60.0


def shutdown_deferred_subscribers() -> None:
    """Stop the subscriber pools without waiting; queued work is repaired by the reconciliation nets."""
    _deferred_pool.shutdown()
    _enrichment_pool.shutdown()


def shutdown_module_pools() -> None:
    """Stop the subscriber pools and every in-process pool an installed module declares.

    Each entry point calls this one function, so a pool a module adds is released wherever the module runs.
    """
    shutdown_deferred_subscribers()
    for module in MODULES:
        if module.shutdown is not None:
            module.shutdown()


class _DeferredSubscriptions:
    """Event-bus facade that runs each subscriber on one background pool.

    The in-process bus calls subscribers inline, so a request that publishes
    would wait for every subscriber (map tiles, storage deletes, notifications).
    Handlers registered through this facade are queued instead, and run with the
    publisher's context so the request id still correlates their logs. Everything but
    ``subscribe`` is the wrapped bus's own, so the facade is an ``EventBusProvider`` wherever
    a module's registration expects one.
    """

    def __init__(self, events: EventBusProvider, pool: core_local_pool.BoundedPool) -> None:
        self._events = events
        self._pool = pool

    def publish(self, event: Event) -> None:
        """Publish an event on the wrapped bus.

        Args:
            event: The event to publish.
        """
        self._events.publish(event)

    def start(self) -> None:
        """Start the wrapped bus."""
        self._events.start()

    def stop(self) -> None:
        """Stop the wrapped bus."""
        self._events.stop()

    def subscribe(self, event_type: str, handler: Callable[[Event], None]) -> None:
        """Subscribe a handler that runs off the publishing thread.

        Args:
            event_type: The event channel.
            handler: The subscriber to run.
        """
        # A callable need not have a name; the event bus names one the same way.
        handler_name = getattr(handler, "__name__", repr(handler))

        wait_seconds = _SLOT_WAIT_SECONDS if event_type in _NEVER_DROPPED_EVENTS else 0

        def deferred(event: Event) -> None:
            try:
                self._pool.submit_waiting(wait_seconds, handler, event)
            except core_local_pool.PoolFullError:
                logger.warning(
                    "Dropped an event subscriber: the %s pool is full; its reconciliation net repairs it",
                    self._pool.name,
                    extra=core_logger.context(handler=handler_name, event_type=event_type, pool=self._pool.name),
                )

        deferred.__name__ = handler_name
        self._events.subscribe(event_type, deferred)


RegisterBus = Callable[[EventBusProvider], None]
RegisterRealtime = Callable[[RealtimeProvider], None]
RegisterDurable = Callable[[JobHandlerRegistry], None]
RecurringJobs = Callable[[], tuple[core_scheduler.ScheduledJob, ...]]


@dataclass(frozen=True)
class StartupTask:
    """One best-effort startup task contributed by a module."""

    name: str
    description: str
    func: Callable[[], None]
    lock_name: str | None = None

    def run(self) -> None:
        """Run the task, holding its distributed lock when it declares one.

        A replica that does not get the lock skips the task, so a purge every replica starts at once runs once.
        """
        if self.lock_name is None:
            self.func()
        else:
            core_scheduler.run_locked_job(self.lock_name, self.func)


@dataclass(frozen=True, kw_only=True)
class RuntimeModule:
    """Runtime wiring published by one installed module."""

    name: str
    register_bus: RegisterBus | None = None
    #: Bus subscribers that wait on the network at a provider's pace, the ones whose durable handlers are on the
    #: enrichment queue; in-process they run on a pool of their own.
    register_bus_enrichment: RegisterBus | None = None
    register_realtime: RegisterRealtime | None = None
    register_durable: RegisterDurable | None = None
    nets: tuple[DurableSubscriberNet, ...] = ()
    recurring_jobs: RecurringJobs | None = None
    startup_tasks: tuple[StartupTask, ...] = ()
    #: The audit actions the module writes, registered in the audit catalog at composition.
    audit_actions: tuple[jasil_audit.AuditAction, ...] = ()
    #: Stops the in-process pools the module runs work on; a no-op when it never started one.
    shutdown: Callable[[], None] | None = None


MODULES: tuple[RuntimeModule, ...] = (
    RuntimeModule(
        name="authentication",
        register_bus=authentication_subscriber_registry.register_bus_subscribers,
        audit_actions=authentication_audit_actions.ACTIONS,
    ),
    RuntimeModule(
        name="account_security",
        register_bus=account_security_subscriber_registry.register_bus_subscribers,
        register_durable=account_security_subscriber_registry.register_durable_handlers,
        nets=account_security_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        audit_actions=account_security_audit_actions.ACTIONS,
    ),
    RuntimeModule(
        name="activity",
        register_durable=activity_subscriber_registry.register_durable_handlers,
        nets=activity_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_scheduled_jobs.recurring_jobs,
        audit_actions=activity_audit_actions.ACTIONS,
        shutdown=activity_integration.shutdown_bulk_edit_pool,
    ),
    RuntimeModule(
        name="activity_thumbnail",
        register_bus=activity_thumbnail_subscriber_registry.register_bus_subscribers,
        register_bus_enrichment=activity_thumbnail_subscriber_registry.register_enrichment_bus_subscribers,
        register_durable=activity_thumbnail_subscriber_registry.register_durable_handlers,
        nets=activity_thumbnail_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_thumbnail_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "generate_missing_thumbnails",
                "Scheduling missing activity map thumbnail generation",
                activity_thumbnail_scheduled_jobs.schedule_missing_thumbnail_generation,
            ),
        ),
    ),
    RuntimeModule(
        name="activity_geocoding",
        register_bus_enrichment=activity_geocoding_subscriber_registry.register_bus_subscribers,
        register_durable=activity_geocoding_subscriber_registry.register_durable_handlers,
        nets=activity_geocoding_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_geocoding_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "backfill_missing_locations",
                "Scheduling missing activity location backfill",
                activity_geocoding_scheduled_jobs.schedule_missing_location_backfill,
            ),
        ),
    ),
    RuntimeModule(
        name="activity_calories",
        register_bus=activity_calories_subscriber_registry.register_bus_subscribers,
        register_durable=activity_calories_subscriber_registry.register_durable_handlers,
        nets=activity_calories_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_calories_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "settle_calories",
                "Scheduling the activity calorie sweep",
                activity_calories_scheduled_jobs.schedule_calorie_sweep,
            ),
        ),
    ),
    RuntimeModule(
        name="training_load",
        register_bus=training_load_subscriber_registry.register_bus_subscribers,
        register_durable=training_load_subscriber_registry.register_durable_handlers,
        nets=training_load_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=training_load_scheduled_jobs.recurring_jobs,
    ),
    RuntimeModule(
        name="training_threshold_detection",
        register_bus=threshold_detection_subscriber_registry.register_bus_subscribers,
        register_durable=threshold_detection_subscriber_registry.register_durable_handlers,
        nets=threshold_detection_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=threshold_detection_scheduled_jobs.recurring_jobs,
    ),
    RuntimeModule(name="activity_export", audit_actions=activity_export_audit_actions.ACTIONS),
    RuntimeModule(
        name="activity_file_storage",
        register_bus=activity_file_storage_subscriber_registry.register_bus_subscribers,
        register_durable=activity_file_storage_subscriber_registry.register_durable_handlers,
        nets=activity_file_storage_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_file_storage_scheduled_jobs.recurring_jobs,
    ),
    RuntimeModule(
        name="activity_media",
        register_bus=activity_media_subscriber_registry.register_bus_subscribers,
        register_bus_enrichment=activity_media_subscriber_registry.register_enrichment_bus_subscribers,
        register_durable=activity_media_subscriber_registry.register_durable_handlers,
        nets=activity_media_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_media_scheduled_jobs.recurring_jobs,
    ),
    RuntimeModule(
        name="activity_ingestion",
        register_durable=activity_ingestion_subscriber_registry.register_durable_handlers,
        nets=activity_ingestion_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=activity_ingestion_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "fail_orphaned_local_refreshes",
                "Failing default-window provider refreshes lost with the previous process",
                activity_ingestion_scheduled_jobs.fail_orphaned_local_refreshes,
            ),
            StartupTask(
                "resume_orphaned_local_jobs",
                "Resuming uploads, bulk imports and date-range activity syncs lost with the previous process",
                activity_ingestion_scheduled_jobs.resume_orphaned_local_jobs,
            ),
            StartupTask(
                "queue_provider_refreshes",
                "Queueing a provider activity refresh for every linked user",
                activity_ingestion_scheduled_jobs.schedule_provider_refresh,
            ),
        ),
        audit_actions=activity_ingestion_audit_actions.ACTIONS,
        shutdown=activity_ingestion_integration.shutdown_background_ingestion,
    ),
    RuntimeModule(
        name="oauth_state",
        recurring_jobs=oauth_state_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "purge_expired_oauth_states",
                "Purging expired OAuth states",
                oauth_state_scheduled_jobs.delete_expired_oauth_states_from_db,
                lock_name=oauth_state_scheduled_jobs.PURGE_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(name="api_keys", recurring_jobs=api_keys_scheduled_jobs.recurring_jobs),
    RuntimeModule(
        name="sessions",
        recurring_jobs=auth_sessions_scheduled_jobs.recurring_jobs,
        audit_actions=sessions_audit_actions.ACTIONS,
    ),
    RuntimeModule(
        name="rotated_refresh_tokens",
        recurring_jobs=rotated_refresh_tokens_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "reencrypt_rotated_refresh_tokens",
                "Re-encrypting rotated refresh tokens under the first FERNET_KEY",
                rotated_refresh_tokens_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=rotated_refresh_tokens_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(name="known_devices", recurring_jobs=known_devices_scheduled_jobs.recurring_jobs),
    RuntimeModule(
        name="gear",
        register_durable=gear_subscriber_registry.register_durable_handlers,
        nets=gear_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=gear_scheduled_jobs.recurring_jobs,
        shutdown=gear_integration.shutdown_deletion_pool,
    ),
    RuntimeModule(name="gear_components", recurring_jobs=gear_components_scheduled_jobs.recurring_jobs),
    RuntimeModule(
        name="health",
        recurring_jobs=health_scheduled_jobs.recurring_jobs,
        audit_actions=health_data_sources_audit_actions.ACTIONS,
    ),
    RuntimeModule(
        name="health_ingestion",
        register_durable=health_ingestion_subscriber_registry.register_durable_handlers,
        nets=health_ingestion_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=health_ingestion_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "retrieve_recent_health",
                "Scheduling the recent health data pull from the linked providers",
                health_ingestion_scheduled_jobs.schedule_recent,
            ),
        ),
        shutdown=health_ingestion_integration.shutdown_sync_pool,
    ),
    RuntimeModule(name="lockout", audit_actions=lockout_audit_actions.ACTIONS),
    RuntimeModule(name="login_audit", audit_actions=login_audit_actions.ACTIONS),
    RuntimeModule(name="mfa_backup_codes", audit_actions=mfa_backup_codes_audit_actions.ACTIONS),
    RuntimeModule(
        name="identity_providers",
        recurring_jobs=identity_providers_scheduled_jobs.recurring_jobs,
        register_bus=identity_providers_subscriber_registry.register_bus_subscribers,
        register_durable=identity_providers_subscriber_registry.register_durable_handlers,
        nets=identity_providers_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        startup_tasks=(
            StartupTask(
                "reencrypt_identity_provider_secrets",
                "Re-encrypting identity provider credentials under the first FERNET_KEY",
                identity_providers_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=identity_providers_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
        audit_actions=identity_providers_audit_actions.ACTIONS,
    ),
    RuntimeModule(
        name="identity_provider_links",
        startup_tasks=(
            StartupTask(
                "reencrypt_identity_provider_link_tokens",
                "Re-encrypting identity provider refresh tokens under the first FERNET_KEY",
                identity_provider_links_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=identity_provider_links_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(
        name="mfa",
        startup_tasks=(
            StartupTask(
                "reencrypt_mfa_secrets",
                "Re-encrypting MFA secrets under the first FERNET_KEY",
                mfa_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=mfa_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(
        name="onboarding",
        audit_actions=onboarding_audit_actions.ACTIONS,
        startup_tasks=(
            StartupTask(
                "issue_onboarding_token",
                "Checking whether first-run onboarding is required",
                onboarding_scheduled_jobs.issue_onboarding_token_if_needed,
            ),
        ),
    ),
    RuntimeModule(
        name="password_reset_tokens",
        register_bus=password_reset_tokens_subscriber_registry.register_bus_subscribers,
        register_durable=password_reset_tokens_subscriber_registry.register_durable_handlers,
        nets=password_reset_tokens_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=password_reset_tokens_scheduled_jobs.recurring_jobs,
        audit_actions=password_reset_tokens_audit_actions.ACTIONS,
        startup_tasks=(
            StartupTask(
                "purge_expired_password_reset_tokens",
                "Purging expired password reset tokens",
                password_reset_tokens_scheduled_jobs.delete_expired_tokens_from_db,
                lock_name=password_reset_tokens_scheduled_jobs.PURGE_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(
        name="sign_up_tokens",
        register_bus=sign_up_tokens_subscriber_registry.register_bus_subscribers,
        register_durable=sign_up_tokens_subscriber_registry.register_durable_handlers,
        nets=sign_up_tokens_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=sign_up_tokens_scheduled_jobs.recurring_jobs,
        audit_actions=sign_up_tokens_audit_actions.ACTIONS,
        startup_tasks=(
            StartupTask(
                "purge_expired_sign_up_tokens",
                "Purging expired sign-up tokens",
                sign_up_tokens_scheduled_jobs.delete_expired_tokens_from_db,
                lock_name=sign_up_tokens_scheduled_jobs.PURGE_LOCK_NAME,
            ),
            StartupTask(
                "purge_unverified_sign_ups",
                "Purging unverified sign-ups",
                sign_up_tokens_scheduled_jobs.delete_unverified_sign_ups_from_db,
                lock_name=sign_up_tokens_scheduled_jobs.UNVERIFIED_PURGE_LOCK_NAME,
            ),
        ),
    ),
    RuntimeModule(
        name="notifications",
        register_bus=notifications_subscriber_registry.register_bus_subscribers,
        register_durable=notifications_subscriber_registry.register_durable_handlers,
        nets=notifications_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=notifications_scheduled_jobs.recurring_jobs,
    ),
    RuntimeModule(
        name="users",
        register_durable=users_subscriber_registry.register_durable_handlers,
        nets=users_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=users_scheduled_jobs.recurring_jobs,
        audit_actions=users_audit_actions.ACTIONS,
        shutdown=users_integration.shutdown_deletion_pool,
    ),
    RuntimeModule(
        name="users_profile",
        register_bus=users_profile_subscriber_registry.register_bus_subscribers,
        register_durable=users_profile_subscriber_registry.register_durable_handlers,
        nets=users_profile_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=users_profile_scheduled_jobs.recurring_jobs,
        audit_actions=users_profile_audit_actions.ACTIONS,
        shutdown=users_profile_integration.shutdown_transfer_pool,
    ),
    RuntimeModule(
        name="garmin",
        register_durable=garmin_subscriber_registry.register_durable_handlers,
        nets=garmin_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        startup_tasks=(
            StartupTask(
                "reencrypt_garmin_secrets",
                "Re-encrypting Garmin Connect tokens under the first FERNET_KEY",
                garmin_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=garmin_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
        audit_actions=garmin_audit_actions.ACTIONS,
        shutdown=garmin_integration.shutdown_pools,
    ),
    RuntimeModule(
        name="strava",
        register_durable=strava_subscriber_registry.register_durable_handlers,
        nets=strava_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=strava_scheduled_jobs.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "reencrypt_strava_secrets",
                "Re-encrypting Strava clients and tokens under the first FERNET_KEY",
                strava_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=strava_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
        audit_actions=strava_audit_actions.ACTIONS,
        shutdown=strava_integration.shutdown_pools,
    ),
    RuntimeModule(
        name="server_settings",
        startup_tasks=(
            StartupTask(
                "reencrypt_server_setting_secrets",
                "Re-encrypting server setting secrets under the first FERNET_KEY",
                server_settings_scheduled_jobs.reencrypt_stored_secrets,
                lock_name=server_settings_scheduled_jobs.REENCRYPT_LOCK_NAME,
            ),
        ),
        audit_actions=server_settings_audit_actions.ACTIONS,
    ),
    RuntimeModule(name="followers", audit_actions=followers_audit_actions.ACTIONS),
    RuntimeModule(name="activity_social", audit_actions=activity_social_audit_actions.ACTIONS),
    RuntimeModule(
        name="migrations",
        register_durable=migrations_activity_reprocess.register_durable_handlers,
        nets=migrations_activity_reprocess.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_reprocess.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_reprocess",
                "Requesting the activity reprocess",
                migrations_activity_reprocess.request_reprocess,
            ),
        ),
        shutdown=migrations_activity_reprocess.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_file_compression",
        register_durable=migrations_activity_file_compression.register_durable_handlers,
        nets=migrations_activity_file_compression.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_file_compression.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_file_compression",
                "Requesting the compression of the activity files stored before v2027.1",
                migrations_activity_file_compression.request_activity_file_compression,
            ),
        ),
        shutdown=migrations_activity_file_compression.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_peaks",
        register_durable=migrations_activity_peaks.register_durable_handlers,
        nets=migrations_activity_peaks.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_peaks.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_peaks",
                "Requesting the computation of the peaks of the samples stored without them",
                migrations_activity_peaks.request_activity_peaks,
            ),
        ),
        shutdown=migrations_activity_peaks.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_threshold_detection",
        register_durable=migrations_threshold_detection.register_durable_handlers,
        nets=migrations_threshold_detection.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_threshold_detection.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_threshold_detection",
                "Requesting the detection of the training thresholds of the activities stored before v2027.1",
                migrations_threshold_detection.request_threshold_detection,
            ),
        ),
        shutdown=migrations_threshold_detection.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_track_overviews",
        register_durable=migrations_track_overviews.register_durable_handlers,
        nets=migrations_track_overviews.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_track_overviews.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_track_overviews",
                "Requesting the track overviews of the samples stored before them",
                migrations_track_overviews.request_track_overviews,
            ),
        ),
        shutdown=migrations_track_overviews.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_thumbnail_colors",
        register_durable=migrations_thumbnail_colors.register_durable_handlers,
        nets=migrations_thumbnail_colors.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_thumbnail_colors.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_thumbnail_colors",
                "Requesting the recolouring of the stored map thumbnails",
                migrations_thumbnail_colors.request_thumbnail_colors,
            ),
        ),
        shutdown=migrations_thumbnail_colors.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_training_efforts",
        register_durable=migrations_training_efforts.register_durable_handlers,
        nets=migrations_training_efforts.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_training_efforts.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_training_efforts",
                "Requesting the computation of the training efforts of the stored activities",
                migrations_training_efforts.request_training_efforts,
            ),
        ),
        shutdown=migrations_training_efforts.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_heart_rate_sources",
        register_durable=migrations_activity_heart_rate_sources.register_durable_handlers,
        nets=migrations_activity_heart_rate_sources.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_heart_rate_sources.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_heart_rate_sources",
                "Requesting the heart-rate sources of the activities stored before them",
                migrations_activity_heart_rate_sources.request_activity_heart_rate_sources,
            ),
        ),
        shutdown=migrations_activity_heart_rate_sources.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_workout_types",
        register_durable=migrations_activity_workout_types.register_durable_handlers,
        nets=migrations_activity_workout_types.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_workout_types.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_workout_types",
                "Requesting the correction of the types of activities stored as a workout",
                migrations_activity_workout_types.request_activity_workout_types,
            ),
        ),
        shutdown=migrations_activity_workout_types.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_lengths",
        register_durable=migrations_activity_lengths.register_durable_handlers,
        nets=migrations_activity_lengths.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_lengths.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_lengths",
                "Requesting the pool lengths of the lap swims stored before them",
                migrations_activity_lengths.request_activity_lengths,
            ),
        ),
        shutdown=migrations_activity_lengths.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_best_efforts",
        register_durable=migrations_activity_best_efforts.register_durable_handlers,
        nets=migrations_activity_best_efforts.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_best_efforts.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_best_efforts",
                "Requesting the best efforts of the samples stored before them",
                migrations_activity_best_efforts.request_activity_best_efforts,
            ),
        ),
        shutdown=migrations_activity_best_efforts.shutdown_pool,
    ),
    RuntimeModule(
        name="migrations_activity_media_sizes",
        register_durable=migrations_activity_media_sizes.register_durable_handlers,
        nets=migrations_activity_media_sizes.DURABLE_SUBSCRIBER_NETS,
        recurring_jobs=migrations_activity_media_sizes.recurring_jobs,
        startup_tasks=(
            StartupTask(
                "request_activity_media_sizes",
                "Requesting the sizes of the activity media stored before them",
                migrations_activity_media_sizes.request_activity_media_sizes,
            ),
        ),
        shutdown=migrations_activity_media_sizes.shutdown_pool,
    ),
    RuntimeModule(name="migrations_upgrade", recurring_jobs=migrations_upgrade_service.recurring_jobs),
    RuntimeModule(
        name="websocket",
        register_bus=websocket_subscriber_registry.register_bus_subscribers,
        register_realtime=websocket_subscriber_registry.register_realtime_subscribers,
        register_durable=websocket_subscriber_registry.register_durable_handlers,
        nets=websocket_subscriber_registry.DURABLE_SUBSCRIBER_NETS,
    ),
)


def configure_activity_contributors() -> None:
    """Install activity package contributors from the composition root."""
    activities_contributor_registry.clear()
    for ingestion_contributor in (
        activity_laps_integration.ingestion_contributor(),
        activity_lengths_integration.ingestion_contributor(),
        activity_sets_integration.ingestion_contributor(),
        activity_climbs_integration.ingestion_contributor(),
        activity_streams_integration.samples_ingestion_contributor(),
        activity_workout_steps_integration.ingestion_contributor(),
    ):
        activities_contributor_registry.register_activity_ingestion(ingestion_contributor)
    for profile_contributor in (
        activity_laps_integration.profile_contributor(),
        activity_lengths_integration.profile_contributor(),
        activity_sets_integration.profile_contributor(),
        activity_climbs_integration.profile_contributor(),
        activity_streams_integration.profile_contributor(),
        activity_workout_steps_integration.profile_contributor(),
        activity_media_integration.profile_contributor(),
        activity_integration.sources_profile_contributor(),
    ):
        activities_contributor_registry.register_profile_activity(profile_contributor)
    activities_contributor_registry.mark_profile_installed()
    activities_contributor_registry.register_thumbnail_url_resolver(activity_thumbnail_integration.thumbnail_url)
    activities_contributor_registry.register_media_resolver(activity_media_integration.media_for_activities)
    activities_contributor_registry.register_social_resolver(activity_social_integration.social_for_activities)
    activities_contributor_registry.register_records_resolver(activity_best_efforts_integration.records_for_activities)
    activities_contributor_registry.register_completed_goals_resolver(
        users_goals_integration.completed_goals_for_activities
    )
    activities_contributor_registry.register_absorbed_stagers(
        activities_contributors.AbsorbedStagers(
            interactions=activity_social_integration.move_to,
            interaction_notifications=notifications_integration.repoint_interaction_notifications,
        )
    )
    activities_contributor_registry.register_exercise_catalogue(activity_file_import_integration.exercise_catalogue())
    activities_contributor_registry.register_calorie_operations(activity_calories_integration.calorie_operations())
    activities_contributor_registry.register_retained_start_offsets(activity_streams_integration.retained_start_offsets)


def configure_gear_contributors() -> None:
    """Install the readers the gears namespace asks the activities and component packages to answer."""
    gears_contributor_registry.register(
        gears_contributors.GearReaders(
            usage=activity_integration.get_gear_usage_totals,
            usage_by_window=activity_integration.get_gear_usage_totals_by_window,
            components_cost=gear_components_integration.get_gear_components_total_cost,
            count_components_outside_type=gear_components_integration.count_components_outside_gear_type,
            count_activities_refusing_type=activity_integration.count_activities_refusing_gear_type,
            count_default_gear_refusing_type=users_default_gear_integration.count_default_gear_refusing_gear_type,
            clear_activities_gear=activity_integration.clear_activities_gear,
            is_gear_on_activities=activity_integration.is_gear_on_activities,
            clear_default_gear=users_default_gear_integration.clear_default_gears,
            record_component_deletions=gear_components_integration.record_gear_component_deletions,
        )
    )


def configure_followers_contributors() -> None:
    """Install the clean-ups a new block asks the activity-social and notification packages to run."""
    followers_contributor_registry.register(
        followers_contributors.BlockCleaners(
            interactions=activity_social_integration.delete_interactions_between,
            interaction_notifications=notifications_integration.delete_interaction_notifications_between,
        )
    )


def configure_application() -> None:
    """Install everything the API and the standalone worker both need before they run work.

    The contributors and erasers the namespaces ask composition for, the activity and health providers ingestion
    pulls from, the audit catalog with its context provider, and the retention of the platform's records. A job
    claimed by the worker resolves the same seams a request does, so a registration made by one entrypoint and
    not the other would silently do nothing wherever it runs; one call from both is what keeps them from
    drifting.
    """
    configure_activity_contributors()
    configure_gear_contributors()
    configure_followers_contributors()
    configure_user_contributors()
    strava_integration.register_activity_provider()
    garmin_integration.register_activity_provider()
    garmin_integration.register_health_provider()
    configure_audit()
    # Read at each prune, so a saved change applies without a restart.
    jasil_retention.configure_retention_source(_load_record_retention)


def configure_audit() -> None:
    """Register every module's audit actions and install the context and the retention the audit trail uses.

    An action must be registered before a row can be written for it, wherever the row is written, so the API and
    the worker both register the whole catalog. Only the API publishes it (``jasil.audit.sync_catalog``).
    The audit maintenance reads the retention at each run, so a saved change applies without a restart.
    """
    catalog = jasil_audit.get_catalog()
    for module in MODULES:
        for action in module.audit_actions:
            catalog.register(action)
    jasil_audit.configure_provider(auth_dependencies.audit_context_from_request)
    jasil_audit.configure_retention_source(_load_audit_retention)


def configure_user_contributors() -> None:
    """Install what the users namespace asks other modules to answer: erasures, lifecycle staging and profile reads."""
    users_contributor_registry.clear()
    users_contributor_registry.register(
        users_contributors.UserErasers(
            delete_activities=activity_integration.delete_activities_batch_for_user,
            delete_notifications=notifications_integration.delete_notifications_naming_user,
            delete_activity_files=activity_file_storage_integration.erase_user_files,
            delete_staged_files=users_profile_integration.delete_staged_transfers,
            delete_bulk_import_errors=activity_ingestion_integration.delete_bulk_import_errors,
        )
    )
    users_contributor_registry.register_lifecycle_hooks(
        users_contributors.UserLifecycleHooks(
            new_user_stagers=(
                health_data_sources_integration.stage_new_user,
                health_targets_integration.create_health_targets,
                strava_integration.create_strava_rows,
                garmin_integration.create_garmin_link,
                training_load_integration.create_settings,
                training_load_integration.create_computation,
                users_streaks_integration.create_settings,
            ),
            stage_height_change=health_weight_integration.recalculate_bmi_for_user,
        )
    )
    users_contributor_registry.register_profile_readers(
        users_contributors.ProfileReaders(
            follow_counts=followers_integration.get_profile_follow_counts,
            strava_status=strava_integration.get_profile_status,
            garmin_status=garmin_integration.get_profile_status,
            media_usage=activity_media_integration.get_used_bytes,
        )
    )
    # Sections run in this order on import, so a section follows the ones whose ids it reads.
    users_contributor_registry.register_profile_section(
        users_profile_contracts.ProfileRecordsSection(
            key=gear_constants.PROFILE_ARCHIVE_KEY,
            export=gear_integration.get_gear_user,
            restore=gear_integration.restore_profile_gears,
        )
    )
    users_contributor_registry.register_profile_section(
        users_profile_contracts.ProfileRecordsSection(
            key=gear_components_constants.PROFILE_ARCHIVE_KEY,
            export=gear_components_integration.get_gear_components_user,
            restore=gear_components_integration.restore_profile_gear_components,
        )
    )
    users_contributor_registry.register_profile_section(activity_profile_transfer_integration.profile_section())
    users_contributor_registry.register_profile_section(activity_social_integration.profile_comments_section())
    users_contributor_registry.register_profile_section(activity_social_integration.profile_likes_section())
    users_contributor_registry.register_profile_section(health_data_sources_integration.profile_section())
    users_contributor_registry.register_profile_section(health_weight_integration.profile_section())
    users_contributor_registry.register_profile_section(health_targets_integration.profile_section())
    users_contributor_registry.register_profile_section(health_sleep_integration.profile_section())
    users_contributor_registry.register_profile_section(health_steps_integration.profile_section())
    users_contributor_registry.register_profile_section(health_water_integration.profile_section())
    users_contributor_registry.register_profile_section(health_fasting_integration.profile_section())
    users_contributor_registry.register_profile_section(health_poop_integration.profile_section())
    users_contributor_registry.register_profile_section(strava_integration.profile_section())
    users_contributor_registry.register_profile_section(garmin_integration.profile_section())
    users_contributor_registry.register_profile_section(training_thresholds_integration.profile_section())
    users_contributor_registry.register_profile_section(training_zones_integration.profile_section())
    users_contributor_registry.register_profile_section(training_load_integration.profile_section())
    users_contributor_registry.register_profile_section(
        users_profile_contracts.ProfileRecordsSection(
            key=users_streaks_constants.PROFILE_ARCHIVE_KEY,
            export=users_streaks_integration.export_settings,
            restore=users_streaks_integration.restore_profile_records,
        )
    )


def register_bus_subscribers(events: EventBusProvider) -> None:
    """Register bus subscribers from every installed module.

    On the in-process bus (``memory://``) subscribers would run inside the
    publishing request, so they are deferred to a background pool, the network-bound
    ones to their own. A Redis bus already delivers on its own consumer thread, and
    acknowledges after the handler returns, so it is left alone.
    """
    in_process = core_config.settings.resolved_events_uri.startswith("memory://")
    quick = _DeferredSubscriptions(events, _deferred_pool) if in_process else events
    enrichment = _DeferredSubscriptions(events, _enrichment_pool) if in_process else events
    for module in MODULES:
        if module.register_bus is not None:
            module.register_bus(quick)
        if module.register_bus_enrichment is not None:
            module.register_bus_enrichment(enrichment)


def register_realtime_subscribers(realtime: RealtimeProvider) -> None:
    """Subscribe the process to the realtime hint channel from every installed module.

    Only the API calls this: the worker holds no sockets and just publishes.
    """
    for module in MODULES:
        if module.register_realtime is not None:
            module.register_realtime(realtime)


def register_durable_handlers(registry: JobHandlerRegistry) -> None:
    """Register durable handlers from every installed module."""
    for module in MODULES:
        if module.register_durable is not None:
            module.register_durable(registry)


def recurring_jobs() -> tuple[core_scheduler.ScheduledJob, ...]:
    """Collect recurring jobs from every installed module."""
    return tuple(job for module in MODULES if module.recurring_jobs is not None for job in module.recurring_jobs())


def startup_tasks() -> tuple[StartupTask, ...]:
    """Collect best-effort startup tasks from every installed module."""
    return tuple(task for module in MODULES for task in module.startup_tasks)


def _load_mail_settings() -> jasil_settings.MailSettings:
    """Read the operator-edited mail settings for the substrate to apply.

    Reads and maps only: the substrate validates the result and decides what a failed
    read or an invalid configuration means.

    Returns:
        The stored mail settings; unset when mail is disabled.
    """
    with core_database.SessionLocal() as db:
        return core_mail.to_mail_settings(server_settings_integration.get_mail_config(db))


def _load_audit_retention() -> jasil_audit.AuditRetention:
    """Read the operator-edited audit retention for the audit maintenance to apply.

    Returns:
        The stored retention and legal hold.

    Raises:
        ServiceUnavailableError: If the settings row does not exist; the maintenance then prunes nothing.
    """
    with core_database.SessionLocal() as db:
        return server_settings_integration.get_audit_retention(db)


def _load_record_retention() -> jasil_retention.RecordRetention:
    """Read the operator-edited retention of the event log and the job history for the platform's prune to apply.

    Returns:
        The stored retentions.

    Raises:
        ServiceUnavailableError: If the settings row does not exist; the prune then deletes nothing.
    """
    with core_database.SessionLocal() as db:
        return server_settings_integration.get_record_retention(db)


def _load_geocoding_settings() -> jasil_settings.GeocodingSettings:
    """Read the operator-edited geocoding settings for the substrate to apply.

    Reads and maps only: the substrate validates the result and decides what a failed
    read or an unusable configuration means.

    Returns:
        The stored geocoding settings; unset when the settings are unavailable.
    """
    with core_database.SessionLocal() as db:
        return core_geocoding.to_geocoding_settings(server_settings_integration.get_geocoding_config(db))


def _cached[T](load: Callable[[], T]) -> Callable[[], T]:
    """Cache a settings loader for a few seconds in this process.

    The substrate asks for the settings on every send and every lookup; without this each
    call would open a database session. A failed load is not cached. Another replica's
    change is seen within ``_SETTINGS_CACHE_SECONDS``.

    Args:
        load: The loader to cache.

    Returns:
        A loader that reloads at most once per ``_SETTINGS_CACHE_SECONDS``.
    """
    lock = threading.Lock()
    cached: tuple[float, T] | None = None

    def read() -> T:
        nonlocal cached
        with lock:
            now = time.monotonic()
            if cached is None or now - cached[0] >= _SETTINGS_CACHE_SECONDS:
                cached = (now, load())
            return cached[1]

    return read


def runtime_sources() -> jasil_settings.RuntimeSources:
    """Return the callables the substrate uses to read operator-edited settings at runtime.

    Returns:
        The runtime sources, shared by the API and the standalone worker.
    """
    return jasil_settings.RuntimeSources(mail=_cached(_load_mail_settings), geocoding=_cached(_load_geocoding_settings))


def isolation_preload() -> tuple[str, ...]:
    """Return the modules the fork server isolated calls start from imports once.

    The activity file parsers, so a parse's child starts with them loaded instead of importing them per file.

    Returns:
        The importable module names.
    """
    return (activity_file_import_integration.__name__,)


def storage_plain_areas() -> frozenset[str]:
    """Return the storage areas the local backend keeps as browsable files.

    Every area the application owns is listed, so on ``local://`` the whole blob
    store is ordinary files under ``{data_dir}/{area}/{key}`` rather than JASIL's
    hashed layout. S3 ignores the set and behaves identically for every area.

    Returns:
        The areas whose local objects live at ``{data_dir}/{area}/{key}``.
    """
    return frozenset(
        {
            activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA,
            activity_ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA,
            activity_media_constants.MEDIA_STORAGE_AREA,
            activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA,
            server_settings_constants.LOGIN_PHOTO_STORAGE_AREA,
            identity_providers_constants.ICON_STORAGE_AREA,
            users_constants.USER_IMAGE_STORAGE_AREA,
            users_profile_constants.EXPORT_STAGING_AREA,
            users_profile_constants.IMPORT_STAGING_AREA,
        }
    )
