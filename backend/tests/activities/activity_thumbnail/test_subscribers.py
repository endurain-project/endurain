"""Thumbnails follow their activity's life: created, deleted, and a changed tile source, through the bus."""

import uuid

import jasil.runtime as platform_runtime
import jasil.testing as jasil_testing
import pydantic
import pytest
from jasil.events import new_event
from jasil.jobs.registry import JobHandlerRegistry

import core.config as core_config
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import core.scheduler as core_scheduler
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_thumbnail.constants as thumbnail_constants
import modules.activities.activity_thumbnail.events as thumbnail_events
import modules.activities.activity_thumbnail.subscriber_registry as thumbnail_subscriber_registry
import modules.activities.activity_thumbnail.subscribers as thumbnail_subscribers
import modules.server_settings.events as server_settings_events
import modules.websocket.constants as websocket_constants
from tests._factories.activities import make_activity, make_multisport, make_samples
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_AREA = thumbnail_constants.THUMBNAIL_STORAGE_AREA
_ROUTE = [(38.70, -9.10), (38.72, -9.14)]


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def events():
    return platform_runtime.get_active_platform().events


def _subscribe(events) -> None:
    thumbnail_subscribers.register_bus_subscribers(events)
    thumbnail_subscribers.register_enrichment_bus_subscribers(events)


@pytest.fixture
def hints():
    return jasil_testing.capture_hints(platform_runtime.get_active_platform())


def _created(activity_id: uuid.UUID, user_id: uuid.UUID):
    payload = activity_events.ActivityCreatedPayload(activity_id=activity_id, user_id=user_id)
    return new_event(activity_events.ACTIVITY_CREATED, payload.model_dump(mode="json"), source="test")


def _deleted(activity_id: uuid.UUID):
    return new_event(activity_events.ACTIVITY_DELETED, {"activity_id": str(activity_id)}, source="test")


def _updated(activity_id: uuid.UUID, user_id: uuid.UUID, changed_fields: list[str]):
    payload = activity_events.ActivityUpdatedPayload(
        activity_id=activity_id, user_id=user_id, changed_fields=changed_fields
    )
    return new_event(activity_events.ACTIVITY_UPDATED, payload.model_dump(mode="json"), source="test")


def _tiles_changed(*, regenerate: bool):
    payload = {"changed_fields": ["tileserver_url"], "regenerate_thumbnails": regenerate}
    return new_event(server_settings_events.TILE_SETTINGS_CHANGED, payload, source="test")


def _sport_changed(
    activity_id: uuid.UUID, parent_activity_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None
):
    payload = activity_events.ActivitySportChangedPayload(
        activity_id=activity_id, user_id=user_id, parent_activity_id=parent_activity_id
    )
    return new_event(activity_events.ACTIVITY_SPORT_CHANGED, payload.model_dump(mode="json"), source="test")


def _backfill_requested():
    return new_event(thumbnail_events.THUMBNAIL_BACKFILL_REQUESTED, {}, source="test")


@pytest.fixture
def routed(db, tile_server):
    edit_server_settings(db, tileserver_url=tile_server.url())
    user = make_user(db)
    activity = make_activity(db, user.id)
    make_samples(db, activity, [0, 1000], latitude=[lat for lat, _ in _ROUTE], longitude=[lon for _, lon in _ROUTE])
    return user, activity


def _key_of(db, activity) -> str | None:
    db.expire_all()
    return db.get(activity_models.Activity, activity.id).map_thumbnail_path


class TestCreated:
    def test_a_created_activity_with_a_route_gets_its_thumbnail_through_the_bus(self, db, events, storage, routed):
        user, activity = routed
        _subscribe(events)

        events.publish(_created(activity.id, user.id))

        assert _key_of(db, activity) == f"{activity.id}.webp"
        assert storage.exists(_AREA, f"{activity.id}.webp")

    def test_an_activity_without_a_route_gets_none(self, db, events, storage, tile_server):
        user = make_user(db)
        activity = make_activity(db, user.id)
        _subscribe(events)

        events.publish(_created(activity.id, user.id))

        assert (_key_of(db, activity), list(storage.list_keys(_AREA, ""))) == (None, [])

    def test_a_tile_server_failure_is_raised_to_the_durable_runner_and_swallowed_on_the_bus(
        self, db, storage, routed, tile_server
    ):
        user, activity = routed
        tile_server.status = 500

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            thumbnail_subscribers.generate_activity_thumbnail_for_event(_created(activity.id, user.id))
        thumbnail_subscribers.on_activity_created_generate_thumbnail(_created(activity.id, user.id))

        assert _key_of(db, activity) is None

    def test_an_event_without_an_owner_is_refused_so_the_runner_retries(self):
        event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": str(uuid.uuid4())}, source="test")

        with pytest.raises(pydantic.ValidationError):
            thumbnail_subscribers.generate_activity_thumbnail_for_event(event)


class TestDeleted:
    def test_deleting_an_activity_over_http_removes_its_thumbnail(
        self, events, sign_in, people, make_owned_activity, storage
    ):
        activity = make_owned_activity()
        storage.save(_AREA, f"{activity.id}.webp", b"webp")
        _subscribe(events)

        response = sign_in(people.owner).client.delete(
            f"{core_config.ROOT_PATH}/activities/{activity.id}", headers={"If-Match": '"1"'}
        )

        assert response.status_code == 204
        assert not storage.exists(_AREA, f"{activity.id}.webp")

    def test_only_the_deleted_activitys_thumbnail_goes_and_a_repeat_is_harmless(self, events, storage):
        gone, kept = uuid.uuid4(), uuid.uuid4()
        for activity_id in (gone, kept):
            storage.save(_AREA, f"{activity_id}.webp", b"webp")
        _subscribe(events)

        events.publish(_deleted(gone))
        events.publish(_deleted(gone))

        assert list(storage.list_keys(_AREA, "")) == [f"{kept}.webp"]


class TestTileSettingsChanged:
    def test_a_change_that_asks_for_regeneration_renders_every_thumbnail_again(
        self, db, events, storage, routed, tile_server
    ):
        _, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"stale")
        activity_integration.set_thumbnail_key(activity.id, f"{activity.id}.webp", db)
        _subscribe(events)

        events.publish(_tiles_changed(regenerate=True))

        assert storage.get(_AREA, f"{activity.id}.webp") != b"stale"
        assert tile_server.requests

    async def test_with_a_scheduler_in_the_process_the_pass_is_queued_on_it_instead_of_run_inline(
        self, db, events, storage, routed, tile_server
    ):
        _, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"stale")
        _subscribe(events)
        job_id = "endurain_regenerate_all_thumbnails"
        core_scheduler.scheduler.start(paused=True)
        try:
            events.publish(_tiles_changed(regenerate=True))

            assert core_scheduler.scheduler.get_job(job_id) is not None
            assert (storage.get(_AREA, f"{activity.id}.webp"), tile_server.requests) == (b"stale", [])
        finally:
            core_scheduler.scheduler.remove_all_jobs()
            core_scheduler.scheduler.shutdown(wait=False)

    def test_a_change_that_does_not_ask_for_it_leaves_the_thumbnails_alone(
        self, db, events, storage, routed, tile_server
    ):
        _, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"stale")
        _subscribe(events)

        events.publish(_tiles_changed(regenerate=False))

        assert (storage.get(_AREA, f"{activity.id}.webp"), tile_server.requests) == (b"stale", [])


class TestSportChanged:
    def test_the_leg_and_its_multisport_activity_are_drawn_again_in_place_through_the_bus(
        self, db, events, storage, tile_server, hints
    ):
        edit_server_settings(db, tileserver_url=tile_server.url())
        user = make_user(db)
        parent, legs = make_multisport(db, user.id)
        make_samples(db, legs[2], [0, 1000], latitude=[38.70, 38.72], longitude=[-9.10, -9.14])
        for activity in (parent, legs[2]):
            storage.save(_AREA, f"{activity.id}.webp", b"stale")
            activity_integration.set_thumbnail_key(activity.id, f"{activity.id}.webp", db)
        _subscribe(events)

        events.publish(_sport_changed(legs[2].id, parent.id, user.id))

        for activity in (parent, legs[2]):
            assert _key_of(db, activity) == f"{activity.id}.webp"
            assert storage.get(_AREA, f"{activity.id}.webp") != b"stale"
        assert hints == [
            (
                f"user:{user.id}",
                {
                    "message": websocket_constants.ACTIVITY_THUMBNAIL_CHANGED_MESSAGE,
                    "activity_id": str(activity_id),
                },
            )
            for activity_id in (legs[2].id, parent.id)
        ]

    def test_an_activity_with_no_multisport_activity_is_drawn_again_alone(self, db, storage, routed):
        _, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"stale")
        activity_integration.set_thumbnail_key(activity.id, f"{activity.id}.webp", db)

        thumbnail_subscribers.rerender_thumbnails_for_sport_change_event(_sport_changed(activity.id))

        assert storage.get(_AREA, f"{activity.id}.webp") != b"stale"

    def test_a_tile_server_failure_is_raised_to_the_durable_runner_and_swallowed_on_the_bus(
        self, db, storage, routed, tile_server
    ):
        _, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"stale")
        tile_server.status = 500

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            thumbnail_subscribers.rerender_thumbnails_for_sport_change_event(_sport_changed(activity.id))
        thumbnail_subscribers.on_activity_sport_changed_rerender(_sport_changed(activity.id))

        assert storage.get(_AREA, f"{activity.id}.webp") == b"stale"


class TestBackfillRequested:
    def test_a_request_renders_the_missing_thumbnails_through_the_bus(self, db, events, storage, routed):
        _, activity = routed
        _subscribe(events)

        events.publish(_backfill_requested())

        assert _key_of(db, activity) == f"{activity.id}.webp"
        assert list(storage.list_keys(_AREA, "")) == [f"{activity.id}.webp"]

    def test_a_tile_server_failure_is_swallowed_on_the_bus_and_the_activity_stays_due(
        self, db, events, routed, tile_server
    ):
        _, activity = routed
        tile_server.status = 500
        _subscribe(events)

        events.publish(_backfill_requested())

        assert _key_of(db, activity) is None


class TestUpdated:
    """An activity whose route moved: the trim window it keeps, and nothing else that an edit writes."""

    def test_a_window_that_moved_gets_the_activity_s_route_rendered_through_the_bus(
        self, db, events, storage, routed, tile_server
    ):
        user, activity = routed
        thumbnail_subscribers.register_enrichment_bus_subscribers(events)

        events.publish(_updated(activity.id, user.id, ["trim_start_ms", "trim_end_ms"]))

        assert _key_of(db, activity) == f"{activity.id}.webp"
        assert storage.exists(_AREA, f"{activity.id}.webp")
        assert tile_server.requests

    def test_a_change_that_moves_no_route_asks_for_nothing(self, db, events, storage, routed, tile_server):
        user, activity = routed
        thumbnail_subscribers.register_enrichment_bus_subscribers(events)

        events.publish(_updated(activity.id, user.id, ["name", "private_notes"]))

        assert (_key_of(db, activity), storage.list_keys(_AREA, ""), tile_server.requests) == (None, [], [])

    def test_a_thumbnail_already_stored_is_left_as_it_is(self, db, events, storage, routed, tile_server):
        """The activity has a map of the stretch it keeps: a render of it again would cost tiles for nothing."""
        user, activity = routed
        storage.save(_AREA, f"{activity.id}.webp", b"current")
        activity_integration.set_thumbnail_key(activity.id, f"{activity.id}.webp", db)
        thumbnail_subscribers.register_enrichment_bus_subscribers(events)

        events.publish(_updated(activity.id, user.id, ["trim_start_ms", "trim_end_ms"]))

        assert (storage.get(_AREA, f"{activity.id}.webp"), tile_server.requests) == (b"current", [])

    def test_a_tile_server_failure_is_raised_to_the_durable_runner_and_swallowed_on_the_bus(
        self, db, storage, routed, tile_server
    ):
        user, activity = routed
        tile_server.status = 500

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            thumbnail_subscribers.rerender_activity_thumbnail_for_event(
                _updated(activity.id, user.id, ["trim_start_ms"])
            )
        thumbnail_subscribers.on_activity_updated_rerender_thumbnail(_updated(activity.id, user.id, ["trim_start_ms"]))

        assert _key_of(db, activity) is None

    def test_a_fresh_render_announces_the_new_image_to_the_owner_so_a_cached_map_is_refreshed(
        self, db, events, storage, routed, tile_server, hints
    ):
        """The browser may keep the old map for the whole cache window; only this hint tells it to look again."""
        user, activity = routed
        thumbnail_subscribers.register_enrichment_bus_subscribers(events)

        events.publish(_updated(activity.id, user.id, ["trim_start_ms", "trim_end_ms"]))

        assert hints == [
            (
                f"user:{user.id}",
                {
                    "message": websocket_constants.ACTIVITY_THUMBNAIL_CHANGED_MESSAGE,
                    "activity_id": str(activity.id),
                },
            )
        ]

    def test_an_update_that_leaves_a_route_less_activity_without_a_map_announces_nothing(
        self, db, events, storage, tile_server, hints
    ):
        """An activity with no GPS track has no map to announce; the hint would chase an image that never lands."""
        user = make_user(db)
        activity = make_activity(db, user.id)
        thumbnail_subscribers.register_enrichment_bus_subscribers(events)

        events.publish(_updated(activity.id, user.id, ["trim_start_ms", "trim_end_ms"]))

        assert (_key_of(db, activity), hints) == (None, [])


class TestRegistry:
    def test_the_package_registers_its_bus_subscribers_and_durable_handlers_under_stable_ids(self):
        registry = JobHandlerRegistry()

        thumbnail_subscriber_registry.register_durable_handlers(registry)

        assert registry.subscribers_for(activity_events.ACTIVITY_CREATED) == ("activity_thumbnail.generate",)
        assert registry.subscribers_for(activity_events.ACTIVITY_DELETED) == ("activity_thumbnail.cleanup",)
        assert registry.subscribers_for(server_settings_events.TILE_SETTINGS_CHANGED) == (
            "activity_thumbnail.settings_changed",
        )
        assert registry.subscribers_for(thumbnail_events.THUMBNAIL_BACKFILL_REQUESTED) == (
            "activity_thumbnail.backfill",
        )
        assert registry.subscribers_for(activity_events.ACTIVITY_UPDATED) == ("activity_thumbnail.rerender",)
        assert registry.subscribers_for(activity_events.ACTIVITY_SPORT_CHANGED) == ("activity_thumbnail.sport_changed",)
        assert registry.queue_for("activity_thumbnail.rerender") == core_job_queues.ENRICHMENT
        assert registry.queue_for("activity_thumbnail.sport_changed") == core_job_queues.ENRICHMENT

    def test_the_package_wires_the_bus_through_its_registry(self, events, storage):
        activity_id = uuid.uuid4()
        storage.save(_AREA, f"{activity_id}.webp", b"webp")

        thumbnail_subscriber_registry.register_bus_subscribers(events)
        events.publish(_deleted(activity_id))

        assert list(storage.list_keys(_AREA, "")) == []
