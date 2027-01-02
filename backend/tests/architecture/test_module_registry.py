"""Tests for installed module runtime composition."""

from unittest.mock import MagicMock

import jasil.audit as jasil_audit
import jasil.testing as jasil_testing
import pytest
from jasil.jobs.registry import JobHandlerRegistry

import core.job_queues as core_job_queues
import migrations.activity_reprocess as migrations_activity_reprocess
import module_registry as runtime_module_registry
import modules.activities.activity.events as activity_events
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_ingestion.events as ingestion_events
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry
import modules.activities.activity_social.models as social_models
import modules.activities.contributor_registry as activities_contributor_registry
import modules.followers.contributor_registry as followers_contributor_registry
import modules.gears.contributor_registry as gears_contributor_registry
import modules.health.health_ingestion.provider_registry as health_ingestion_provider_registry
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.strava.constants as strava_constants
import modules.users.contributor_registry as users_contributor_registry
from tests._factories.activities import make_activity, make_activity_media, make_like
from tests._factories.users import make_user

_EXPECTED_CREATED_SUBSCRIBERS = {
    "activity_calories.settle_created",
    "training_threshold_detection.settle_created",
    "activity_thumbnail.generate",
    "activity.notify_created",
    "activity_best_efforts.notify_personal_record",
    "activity_geocoding.reverse_geocode",
    "training_load.settle_effort_created",
}
_EXPECTED_DELETED_SUBSCRIBERS = {
    "activity_thumbnail.cleanup",
    "activity_file_storage.cleanup",
    "activity_media.cleanup",
    "training_load.recompute_activity_deleted",
}

#: Long work a user asked for and waits to finish, which a dedicated background worker may take.
_BACKGROUND_SUBSCRIBERS = {
    "activity_ingestion.bulk_import",
    "activity_ingestion.bulk_import_undo",
    "users.profile_export_requested",
    "users.profile_import_requested",
    "gears.deletion_requested",
    "users.deletion_requested",
}

#: Work derived from stored activities, which nobody waits on.
_ENRICHMENT_SUBSCRIBERS = {
    "activity_thumbnail.generate",
    "activity_thumbnail.rerender",
    "activity_thumbnail.settings_changed",
    "activity_thumbnail.backfill",
    "activity_thumbnail.sport_changed",
    "activity_thumbnail.catch_up_bulk_import",
    "activity_geocoding.reverse_geocode",
    "activity_geocoding.catch_up_bulk_import",
    "activity_calories.catch_up_bulk_import",
    "activity_media.webp_conversion",
    "training_load.catch_up_bulk_import",
    "training_threshold_detection.catch_up_efforts",
    "migrations.activity_reprocess",
    "migrations.activity_file_compression",
    "migrations.activity_media_sizes",
    "migrations.activity_peaks",
    "migrations.threshold_detection",
    "migrations.track_overviews",
    "migrations.thumbnail_colors",
    "migrations.training_efforts",
    "migrations.activity_heart_rate_sources",
    "migrations.activity_workout_types",
    "migrations.activity_lengths",
    "migrations.activity_best_efforts",
}


def _register_durable_handlers() -> JobHandlerRegistry:
    registry = JobHandlerRegistry()
    runtime_module_registry.register_durable_handlers(registry)
    return registry


class TestRuntimeModuleRegistry:
    def test_configures_all_installed_activity_contributors_idempotently(self):
        runtime_module_registry.configure_activity_contributors()
        runtime_module_registry.configure_activity_contributors()

        assert {item.key for item in activities_contributor_registry.activity_ingestion_contributors()} == {
            "laps",
            "lengths",
            "sets",
            "climbs",
            "samples",
            "workout_steps",
        }
        assert {item.key for item in activities_contributor_registry.profile_activity_contributors()} == {
            "laps",
            "lengths",
            "sets",
            "climbs",
            "samples",
            "workout_steps",
            "media",
            "sources",
        }

    def test_installs_the_thumbnail_url_resolver(self):
        """Without it every serialized activity silently loses its thumbnail URL.

        The root activity package asks the registry rather than importing the
        thumbnail package, so a missing registration is not an import error — it
        is a null URL on every activity in the API.
        """
        activities_contributor_registry.clear()
        assert activities_contributor_registry.resolve_thumbnail_url("42.webp", 42) is None

        runtime_module_registry.configure_activity_contributors()

        assert activities_contributor_registry.resolve_thumbnail_url("42.webp", 42) is not None
        assert activities_contributor_registry.resolve_thumbnail_url(None, 42) is None

    def test_installs_the_exercise_catalogue(self):
        """Without it every workout step and set silently loses its exercise keys.

        The step and set packages ask the registry rather than importing the file parser that names the codes,
        so a missing registration is a null key on every exercise in the API.
        """
        activities_contributor_registry.clear()
        assert activities_contributor_registry.resolve_exercise_category_key(28) is None

        runtime_module_registry.configure_activity_contributors()

        assert activities_contributor_registry.resolve_exercise_category_key(28) == "squat"
        assert activities_contributor_registry.resolve_exercise_key(28, 61) == "squat"
        assert activities_contributor_registry.resolve_exercise_category_key(None) is None
        assert activities_contributor_registry.resolve_exercise_key(28, None) is None

    def test_installs_the_media_resolver(self, db):
        """Without it every activity list silently loses its photos.

        The root activity package asks the registry rather than importing the
        media package, so a missing registration is an empty ``media`` on every
        activity in the API.
        """
        activity = make_activity(db, make_user(db).id)
        stored = make_activity_media(db, activity, "0_photo.jpg")

        activities_contributor_registry.clear()
        try:
            assert activities_contributor_registry.resolve_media([activity], activity.user_id, db) == {}

            runtime_module_registry.configure_activity_contributors()
            media = activities_contributor_registry.resolve_media([activity], activity.user_id, db)
        finally:
            runtime_module_registry.configure_activity_contributors()

        assert [(item.id, item.activity_id) for item in media[activity.id]] == [(stored.id, activity.id)]

    def test_installs_the_absorbed_stagers(self, db):
        """Without it the likes and comments of activities grouped into a multisport activity stay on legs no route
        reads, so a missing registration fails the regroup instead.
        """
        owner, friend = make_user(db), make_user(db)
        parent, leg = make_activity(db, owner.id), make_activity(db, owner.id)
        like = make_like(db, leg, friend.id)

        activities_contributor_registry.clear()
        try:
            with pytest.raises(RuntimeError):
                activities_contributor_registry.stage_absorbed([leg.id], parent.id, db)

            runtime_module_registry.configure_activity_contributors()
            activities_contributor_registry.stage_absorbed([leg.id], parent.id, db)
        finally:
            runtime_module_registry.configure_activity_contributors()

        db.expire_all()
        assert db.get(social_models.ActivityLike, like.id).activity_id == parent.id

    def test_registers_every_activity_bus_subscriber(self):
        events = MagicMock()
        runtime_module_registry.register_bus_subscribers(events)
        event_types = [call.args[0] for call in events.subscribe.call_args_list]
        assert event_types.count(activity_events.ACTIVITY_CREATED) == 7
        assert event_types.count(activity_events.ACTIVITY_DELETED) == 4

    def test_registers_every_activity_durable_handler(self):
        registry = _register_durable_handlers()
        assert set(registry.subscribers_for(activity_events.ACTIVITY_CREATED)) == _EXPECTED_CREATED_SUBSCRIBERS
        assert set(registry.subscribers_for(activity_events.ACTIVITY_DELETED)) == _EXPECTED_DELETED_SUBSCRIBERS
        assert set(registry.subscribers_for(ingestion_events.ACTIVITY_BULK_IMPORT_CONTINUE)) == {
            "activity_ingestion.bulk_import"
        }
        assert set(registry.subscribers_for(ingestion_events.ACTIVITY_FILE_UPLOADED)) == {
            "activity_ingestion.uploaded_file"
        }
        assert set(registry.subscribers_for(ingestion_events.ACTIVITY_REFRESH_REQUESTED)) == {
            "activity_ingestion.refresh_requested"
        }

    def test_profile_restore_reactions_are_declared(self):
        registry = _register_durable_handlers()
        nets = {net.subscriber_id: net for module in runtime_module_registry.MODULES for net in module.nets}
        healed: set[str] = set()
        exempt: set[str] = set()
        for subscriber_id in registry.subscribers_for(activity_events.ACTIVITY_CREATED):
            net = nets[subscriber_id]
            if net.backfill is not None:
                healed.add(subscriber_id)
            else:
                assert net.exempt_reason
                exempt.add(subscriber_id)
        assert healed == {
            "activity_calories.settle_created",
            "training_threshold_detection.settle_created",
            "activity_thumbnail.generate",
            "activity_geocoding.reverse_geocode",
            "training_load.settle_effort_created",
        }
        assert exempt == {"activity.notify_created", "activity_best_efforts.notify_personal_record"}

    def test_all_registered_handlers_resolve(self):
        registry = _register_durable_handlers()
        for subscriber_id in registry.subscriber_ids():
            assert registry.get(subscriber_id) is not None


class TestConfigureApplication:
    """The API and the standalone worker install the same seams through one call."""

    def test_installs_contributors_erasers_and_providers_together(self, db):
        """A seam missing from this one call is a silent no-op in whichever process relies on it."""
        activity = make_activity(db, make_user(db).id)
        stored = make_activity_media(db, activity, "0_photo.jpg")
        jasil_testing.reset_all()
        activities_contributor_registry.clear()
        gears_contributor_registry.clear()
        followers_contributor_registry.clear()
        users_contributor_registry.clear()
        activity_ingestion_provider_registry.clear()
        with pytest.raises(RuntimeError):
            activities_contributor_registry.stage_absorbed([], activity.id, db)
        with pytest.raises(RuntimeError):
            gears_contributor_registry.readers()
        with pytest.raises(RuntimeError):
            followers_contributor_registry.cleaners()
        with pytest.raises(RuntimeError):
            users_contributor_registry.erasers()
        assert activity_ingestion_provider_registry.registered() == ()

        runtime_module_registry.configure_application()

        assert {item.key for item in activities_contributor_registry.activity_ingestion_contributors()} == {
            "laps",
            "lengths",
            "sets",
            "climbs",
            "samples",
            "workout_steps",
        }
        assert {item.key for item in activities_contributor_registry.profile_activity_contributors()} == {
            "laps",
            "lengths",
            "sets",
            "climbs",
            "samples",
            "workout_steps",
            "media",
            "sources",
        }
        assert activities_contributor_registry.resolve_thumbnail_url("42.webp", 42) is not None
        media = activities_contributor_registry.resolve_media([activity], activity.user_id, db)
        assert [(item.id, item.activity_id) for item in media[activity.id]] == [(stored.id, activity.id)]
        activities_contributor_registry.stage_absorbed([], activity.id, db)
        assert gears_contributor_registry.readers() is not None
        assert followers_contributor_registry.cleaners() is not None
        assert users_contributor_registry.erasers() is not None
        assert users_contributor_registry.lifecycle_hooks() is not None
        assert users_contributor_registry.profile_readers() is not None
        assert [section.key for section in users_contributor_registry.profile_sections()] == [
            "gears",
            "gear_components",
            "activities",
            "activity_comments",
            "activity_likes",
            "health_data_sources",
            "health_weight",
            "health_targets",
            "health_sleep",
            "health_steps",
            "health_water",
            "health_fasting",
            "health_poop",
            "strava_integration",
            "garmin_integration",
            "training_thresholds",
            "training_zone_sets",
            "training_load_settings",
            "streak_settings",
        ]
        assert {provider.name for provider in activity_ingestion_provider_registry.registered()} == {
            strava_constants.PROVIDER_NAME,
            garmin_constants.PROVIDER_NAME,
        }
        assert [provider.name for provider in health_ingestion_provider_registry.registered()] == [
            garmin_constants.PROVIDER_NAME
        ]
        strava_format = activity_ingestion_provider_registry.get_bulk_format(strava_constants.BULK_IMPORT_FORMAT_NAME)
        assert strava_format is not None
        catalog = jasil_audit.get_catalog()
        for module in runtime_module_registry.MODULES:
            for action in module.audit_actions:
                assert action.id in catalog
        # Outside a request the installed provider says the worker is acting; the built-in default does not.
        context = jasil_audit.get_context()
        assert context.actor_type is jasil_audit.ActorType.SYSTEM
        assert context.source is jasil_audit.Source.WORKER

    def test_preloads_only_the_pure_file_parsers_into_the_isolated_parse_fork_server(self):
        assert runtime_module_registry.isolation_preload() == (activity_file_import_integration.__name__,)


class TestConfigureUserContributors:
    """Composition installs the users namespace's callbacks, and installing twice is harmless."""

    def test_installs_erasers_hooks_and_readers_idempotently(self):
        import modules.users.contributor_registry as users_contributor_registry

        runtime_module_registry.configure_user_contributors()
        runtime_module_registry.configure_user_contributors()

        assert users_contributor_registry.erasers() is not None
        hooks = users_contributor_registry.lifecycle_hooks()
        assert hooks.new_user_stagers == (
            runtime_module_registry.health_data_sources_integration.stage_new_user,
            runtime_module_registry.health_targets_integration.create_health_targets,
            runtime_module_registry.strava_integration.create_strava_rows,
            runtime_module_registry.garmin_integration.create_garmin_link,
            runtime_module_registry.training_load_integration.create_settings,
            runtime_module_registry.training_load_integration.create_computation,
            runtime_module_registry.users_streaks_integration.create_settings,
        )
        assert hooks.stage_height_change is runtime_module_registry.health_weight_integration.recalculate_bmi_for_user
        readers = users_contributor_registry.profile_readers()
        assert readers.follow_counts is runtime_module_registry.followers_integration.get_profile_follow_counts
        assert readers.strava_status is runtime_module_registry.strava_integration.get_profile_status
        assert readers.garmin_status is runtime_module_registry.garmin_integration.get_profile_status

    def test_registers_the_profile_sections_in_import_order(self):
        import modules.users.contributor_registry as users_contributor_registry

        runtime_module_registry.configure_user_contributors()
        runtime_module_registry.configure_user_contributors()

        sections = users_contributor_registry.profile_sections()
        assert [section.key for section in sections] == [
            "gears",
            "gear_components",
            "activities",
            "activity_comments",
            "activity_likes",
            "health_data_sources",
            "health_weight",
            "health_targets",
            "health_sleep",
            "health_steps",
            "health_water",
            "health_fasting",
            "health_poop",
            "strava_integration",
            "garmin_integration",
            "training_thresholds",
            "training_zone_sets",
            "training_load_settings",
            "streak_settings",
        ]
        assert len({section.key for section in sections}) == len(sections)

    def test_the_likes_and_comments_sections_are_export_only(self):
        import modules.users.contributor_registry as users_contributor_registry

        runtime_module_registry.configure_user_contributors()

        restores = {section.key: section.restore for section in users_contributor_registry.profile_sections()}
        assert restores["activity_comments"] is None
        assert restores["activity_likes"] is None


class TestConfigureAudit:
    """Every module's audit actions are registered, and the auth provider says who is acting."""

    def test_registers_every_declared_action_and_installs_the_provider(self):
        import jasil.audit as jasil_audit
        import jasil.testing as jasil_testing

        jasil_testing.reset_all()
        runtime_module_registry.configure_audit()

        catalog = jasil_audit.get_catalog()
        for module in runtime_module_registry.MODULES:
            for action in module.audit_actions:
                assert catalog.get(action.id) == action
        # The installed provider answers; outside a request the system is acting.
        assert jasil_audit.get_context().actor_type is jasil_audit.ActorType.SYSTEM

    def test_action_ids_are_unique_across_modules(self):
        ids = [action.id for module in runtime_module_registry.MODULES for action in module.audit_actions]
        assert len(ids) == len(set(ids))


class TestDeferredSubscriptions:
    """The in-process facade is a full event bus, so a module's registration needs no cast."""

    def test_publish_start_and_stop_reach_the_wrapped_bus(self):
        bus = MagicMock()
        facade = runtime_module_registry._DeferredSubscriptions(bus, MagicMock())
        event = MagicMock()

        facade.publish(event)
        facade.start()
        facade.stop()

        bus.publish.assert_called_once_with(event)
        bus.start.assert_called_once_with()
        bus.stop.assert_called_once_with()

    def test_a_subscriber_is_handed_to_the_bus_under_its_own_name(self):
        bus = MagicMock()

        def handler(event):
            return None

        runtime_module_registry._DeferredSubscriptions(bus, MagicMock()).subscribe("x.y", handler)

        event_type, deferred = bus.subscribe.call_args.args
        assert event_type == "x.y"
        assert deferred.__name__ == "handler"


class TestShutdownModulePools:
    """Each module declares what it must release; the entry points release it all through one call."""

    def test_every_declared_pool_and_the_subscriber_pool_are_released(self, monkeypatch):
        released: list[str] = []
        modules = (
            *(
                runtime_module_registry.RuntimeModule(name=name, shutdown=lambda name=name: released.append(name))
                for name in ("first", "second")
            ),
            runtime_module_registry.RuntimeModule(name="no_pool"),
        )
        monkeypatch.setattr(runtime_module_registry, "MODULES", modules)
        monkeypatch.setattr(
            runtime_module_registry, "shutdown_deferred_subscribers", lambda: released.append("subscribers")
        )

        runtime_module_registry.shutdown_module_pools()

        assert released == ["subscribers", "first", "second"]

    def test_the_modules_that_run_pools_declare_their_release(self):
        declared = {module.name for module in runtime_module_registry.MODULES if module.shutdown is not None}

        assert {
            "activity",
            "activity_ingestion",
            "garmin",
            "strava",
            "users",
            "users_profile",
            "migrations",
        } <= declared


class TestActivityReprocessWiring:
    def test_the_request_is_a_startup_task_that_takes_no_lock_of_its_own(self):
        tasks = {task.name: task for task in runtime_module_registry.startup_tasks()}

        task = tasks["request_activity_reprocess"]
        assert (task.func, task.lock_name) == (migrations_activity_reprocess.request_reprocess, None)

    def test_the_pool_is_released_at_shutdown(self):
        module = next(module for module in runtime_module_registry.MODULES if module.name == "migrations")

        assert module.shutdown is migrations_activity_reprocess.shutdown_pool


class TestJobQueues:
    def test_long_requested_work_is_on_background_derived_work_on_enrichment_and_the_rest_on_default(self):
        registry = _register_durable_handlers()
        queues = {subscriber: registry.queue_for(subscriber) for subscriber in registry.subscriber_ids()}

        assert {s for s, queue in queues.items() if queue == core_job_queues.BACKGROUND} == _BACKGROUND_SUBSCRIBERS
        assert {s for s, queue in queues.items() if queue == core_job_queues.ENRICHMENT} == _ENRICHMENT_SUBSCRIBERS
        assert set(queues.values()) == set(core_job_queues.ALL)
