"""Activities get their calories when they are created, through the bus and the durable handler."""

import jasil.runtime as platform_runtime
import pydantic
import pytest
from jasil.events import new_event

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.subscribers as calories_subscribers
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_data_sources.events as health_data_sources_events
import modules.health.health_weight.events as health_weight_events
import modules.users.users.events as users_events
from tests._factories.activities import make_activity
from tests._factories.health import DEFAULT_WEIGHT_DATE, make_health_weight
from tests._factories.users import make_user

_METHOD = activity_constants.CaloriesMethod


@pytest.fixture
def events():
    return platform_runtime.get_active_platform().events


@pytest.fixture
def created(db):
    """A run of a 75 kg owner with no calories, and its ``activity.created`` event."""
    user = make_user(db)
    make_health_weight(db, user.id)
    activity = make_activity(db, user.id)
    payload = activity_events.ActivityCreatedPayload(activity_id=activity.id, user_id=user.id)
    event = new_event(activity_events.ACTIVITY_CREATED, payload.model_dump(mode="json"), source="test")
    return activity, event


def _priority_changed(user_id, metric):
    payload = health_data_sources_events.PriorityChangedPayload(user_id=user_id, metric=metric)
    return new_event(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED, payload.model_dump(mode="json"), source="test"
    )


def _calories(db, activity) -> tuple[int | None, int | None]:
    db.expire_all()
    row = db.get(activity_models.Activity, activity.id)
    return row.calories, row.calories_method


class TestBus:
    def test_a_created_activity_gets_its_calories_when_the_event_is_published(self, db, events, created):
        activity, event = created
        calories_subscribers.register_bus_subscribers(events)

        events.publish(event)

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_a_bulk_imported_activity_still_gets_its_calories(self, db, events, created):
        activity, _event = created
        payload = activity_events.ActivityCreatedPayload(
            activity_id=activity.id, user_id=activity.user_id, channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT
        )
        event = new_event(
            activity_events.ACTIVITY_CREATED,
            payload.model_dump(mode="json"),
            source="test",
            schema_version=payload.SCHEMA_VERSION,
        )

        calories_subscribers.settle_created_activity_for_event(event)

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_a_failure_in_the_handler_never_reaches_the_publisher(self, db):
        event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": "not-a-uuid"}, source="test")

        calories_subscribers.on_activity_created_settle_calories(event)


class TestDurableHandler:
    def test_the_handler_settles_the_activity_named_in_the_event(self, db, created):
        activity, event = created

        calories_subscribers.settle_created_activity_for_event(event)

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_a_malformed_event_raises_so_the_runner_retries_it(self, db):
        event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": "not-a-uuid"}, source="test")

        with pytest.raises(pydantic.ValidationError):
            calories_subscribers.settle_created_activity_for_event(event)


def _updated(activity, *changed_fields: str):
    payload = activity_events.ActivityUpdatedPayload(
        activity_id=activity.id, user_id=activity.user_id, changed_fields=list(changed_fields)
    )
    return new_event(activity_events.ACTIVITY_UPDATED, payload.model_dump(mode="json"), source="test")


class TestAnUpdatedActivity:
    @pytest.mark.parametrize("field", ["total_timer_time", "start_time", "activity_type"])
    def test_a_new_active_time_or_start_settles_the_activity(self, db, created, field):
        activity, _event = created

        calories_subscribers.settle_updated_activity_for_event(_updated(activity, "name", field))

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_any_other_change_leaves_the_calories_alone(self, db, created):
        activity, _event = created

        calories_subscribers.settle_updated_activity_for_event(_updated(activity, "name", "distance", "end_time"))

        assert _calories(db, activity) == (None, None)

    def test_recorded_calories_are_left_as_they_are(self, db, created):
        activity, _event = created
        row = db.get(activity_models.Activity, activity.id)
        row.calories, row.calories_method = 321, _METHOD.RECORDED.stored
        db.commit()

        calories_subscribers.settle_updated_activity_for_event(_updated(activity, "total_timer_time"))

        assert _calories(db, activity) == (321, _METHOD.RECORDED.stored)

    def test_a_new_sport_settles_an_estimate_again_and_leaves_recorded_calories(self, db, created):
        activity, _event = created
        row = db.get(activity_models.Activity, activity.id)
        row.calories, row.calories_method = 1, _METHOD.MET.stored
        db.commit()

        calories_subscribers.settle_updated_activity_for_event(_updated(activity, "activity_type"))
        assert _calories(db, activity) == (735, _METHOD.MET.stored)

        row = db.get(activity_models.Activity, activity.id)
        row.calories, row.calories_method = 321, _METHOD.RECORDED.stored
        db.commit()
        calories_subscribers.settle_updated_activity_for_event(_updated(activity, "activity_type"))
        assert _calories(db, activity) == (321, _METHOD.RECORDED.stored)

    def test_the_activity_is_settled_when_the_event_is_published(self, db, events, created):
        activity, _event = created
        calories_subscribers.register_bus_subscribers(events)

        events.publish(_updated(activity, "total_timer_time"))

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_a_failure_in_the_handler_never_reaches_the_publisher(self, db):
        event = new_event(activity_events.ACTIVITY_UPDATED, {"activity_id": "not-a-uuid"}, source="test")

        calories_subscribers.on_activity_updated_settle_calories(event)

    def test_a_malformed_event_raises_so_the_runner_retries_it(self, db):
        event = new_event(activity_events.ACTIVITY_UPDATED, {"activity_id": "not-a-uuid"}, source="test")

        with pytest.raises(pydantic.ValidationError):
            calories_subscribers.settle_updated_activity_for_event(event)


class TestAChangeToTheOwnersBody:
    def test_a_birthdate_or_gender_change_settles_every_activity_of_the_user(self, db, created):
        activity, _event = created
        payload = users_events.BodyProfileChangedPayload(user_id=activity.user_id)
        event = new_event(users_events.USERS_BODY_PROFILE_CHANGED, payload.model_dump(mode="json"), source="test")

        calories_subscribers.settle_body_profile_change_for_event(event)

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_a_weight_change_settles_the_activities_whose_weight_it_moved(self, db, created):
        activity, _event = created
        payload = health_weight_events.WeightChangedPayload(user_id=activity.user_id, dates=[DEFAULT_WEIGHT_DATE])
        event = new_event(health_weight_events.HEALTH_WEIGHT_CHANGED, payload.model_dump(mode="json"), source="test")

        calories_subscribers.settle_weight_change_for_event(event)

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_every_subscriber_is_on_the_bus(self, db, events, created):
        activity, _event = created
        calories_subscribers.register_bus_subscribers(events)
        payload = users_events.BodyProfileChangedPayload(user_id=activity.user_id)

        events.publish(
            new_event(users_events.USERS_BODY_PROFILE_CHANGED, payload.model_dump(mode="json"), source="test")
        )

        assert _calories(db, activity) == (735, _METHOD.MET.stored)

    def test_another_order_of_the_weight_sources_settles_the_activities_with_the_weight_it_picks(
        self, db, events, created
    ):
        activity, event = created
        calories_subscribers.settle_created_activity_for_event(event)
        garmin = make_health_weight(db, activity.user_id, source="garmin", weight_kg=150.0)
        weight = health_data_sources_constants.HealthMetric.WEIGHT
        health_data_sources_crud.edit_priority(activity.user_id, weight, [garmin.data_source_id], db, if_match="*")
        calories_subscribers.register_bus_subscribers(events)

        events.publish(_priority_changed(activity.user_id, weight))

        assert _calories(db, activity) == (1470, _METHOD.MET.stored)

    @pytest.mark.parametrize("metric", ["steps", "water", "sleep"])
    def test_another_order_of_another_metrics_sources_settles_nothing(self, db, created, metric):
        activity, _event = created

        calories_subscribers.settle_weight_priority_change_for_event(_priority_changed(activity.user_id, metric))

        assert _calories(db, activity) == (None, None)
