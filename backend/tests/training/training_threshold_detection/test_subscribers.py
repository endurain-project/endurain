"""Thresholds are detected when an activity is created, its trim window changes, it changes sport, is hidden or shown,
or is left out of them or back, when the entered values change, and when the athlete's birthdate changes."""

from datetime import UTC, date, datetime, timedelta

import jasil.runtime as platform_runtime
import pydantic
import pytest
from jasil.events import new_event

import modules.activities.activity.events as activity_events
import modules.training.training_threshold_detection.subscribers as detection_subscribers
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.events as training_thresholds_events
import modules.users.users.events as users_events
from tests._factories.activities import make_activity_at, make_samples
from tests._factories.users import make_user

_METRIC = training_thresholds_constants.ThresholdMetric
_DAY = date(2024, 3, 4)


@pytest.fixture
def events():
    return platform_runtime.get_active_platform().events


@pytest.fixture
def activity(db):
    """A run of an hour at a constant 150 bpm, confirmed by one a week before, of a user whose day is read in UTC."""
    user = make_user(db, timezone="UTC")
    offsets = list(range(0, 3_600_001, 60_000))
    for day in (_DAY - timedelta(days=7), _DAY):
        run = make_activity_at(db, user.id, datetime(day.year, day.month, day.day, 8, tzinfo=UTC))
        make_samples(db, run, offsets, heart_rate=[150.0] * len(offsets))
    return run


def _created(activity):
    payload = activity_events.ActivityCreatedPayload(activity_id=activity.id, user_id=activity.user_id)
    return new_event(activity_events.ACTIVITY_CREATED, payload.model_dump(mode="json"), source="test")


def _sport_changed(activity, user_id):
    payload = activity_events.ActivitySportChangedPayload(activity_id=activity.id, user_id=user_id)
    return new_event(activity_events.ACTIVITY_SPORT_CHANGED, payload.model_dump(mode="json"), source="test")


def _hidden_changed(activity):
    payload = activity_events.ActivityHiddenChangedPayload(activity_id=activity.id, user_id=activity.user_id)
    return new_event(activity_events.ACTIVITY_HIDDEN_CHANGED, payload.model_dump(mode="json"), source="test")


def _threshold_use_changed(activity):
    payload = activity_events.ActivityThresholdUseChangedPayload(activity_id=activity.id, user_id=activity.user_id)
    return new_event(activity_events.ACTIVITY_THRESHOLD_USE_CHANGED, payload.model_dump(mode="json"), source="test")


def _updated(activity, *changed_fields: str):
    payload = activity_events.ActivityUpdatedPayload(
        activity_id=activity.id, user_id=activity.user_id, changed_fields=list(changed_fields)
    )
    return new_event(activity_events.ACTIVITY_UPDATED, payload.model_dump(mode="json"), source="test")


def _entered_changed(activity):
    payload = training_thresholds_events.EnteredThresholdsChangedPayload(user_id=activity.user_id)
    return new_event(
        training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED, payload.model_dump(mode="json"), source="test"
    )


def _body_profile_changed(activity):
    payload = users_events.BodyProfileChangedPayload(user_id=activity.user_id)
    return new_event(users_events.USERS_BODY_PROFILE_CHANGED, payload.model_dump(mode="json"), source="test")


def _detected_metrics(db, activity) -> set[_METRIC]:
    db.expire_all()
    return {
        row.metric
        for row in training_thresholds_crud.list_thresholds(activity.user_id, db)
        if row.source == training_thresholds_constants.ThresholdSource.DETECTED
    }


_BOTH = {_METRIC.MAX_HR, _METRIC.THRESHOLD_HR}


class TestDurableHandlers:
    def test_a_created_activity_settles_its_owner(self, db, activity):
        detection_subscribers.settle_created_for_event(_created(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_sport_change_settles_the_owner(self, db, activity):
        detection_subscribers.settle_sport_changed_for_event(_sport_changed(activity, activity.user_id))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_sport_change_without_an_owner_is_left_to_the_sweep(self, db, activity):
        detection_subscribers.settle_sport_changed_for_event(_sport_changed(activity, None))

        assert _detected_metrics(db, activity) == set()

    def test_hiding_or_showing_an_activity_settles_the_owner(self, db, activity):
        detection_subscribers.settle_hidden_changed_for_event(_hidden_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_leaving_an_activity_out_or_back_settles_the_owner(self, db, activity):
        detection_subscribers.settle_threshold_use_changed_for_event(_threshold_use_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_trim_change_settles_the_owner(self, db, activity):
        detection_subscribers.settle_updated_for_event(_updated(activity, "trim_start_ms", "trim_end_ms"))

        assert _detected_metrics(db, activity) == _BOTH

    def test_an_update_that_does_not_change_a_trim_leaves_detection_alone(self, db, activity):
        detection_subscribers.settle_updated_for_event(_updated(activity, "name", "private_notes"))

        assert _detected_metrics(db, activity) == set()

    def test_a_trim_change_without_an_owner_is_left_to_the_sweep(self, db, activity):
        payload = activity_events.ActivityUpdatedPayload(
            activity_id=activity.id, user_id=None, changed_fields=["trim_start_ms", "trim_end_ms"]
        )
        event = new_event(activity_events.ACTIVITY_UPDATED, payload.model_dump(mode="json"), source="test")

        detection_subscribers.settle_updated_for_event(event)

        assert _detected_metrics(db, activity) == set()

    def test_a_change_to_the_entered_values_settles_the_owner(self, db, activity):
        detection_subscribers.settle_entered_changed_for_event(_entered_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_change_to_the_birthdate_settles_the_user(self, db, activity):
        detection_subscribers.settle_body_profile_changed_for_event(_body_profile_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    @pytest.mark.parametrize(
        "handler",
        [
            detection_subscribers.settle_created_for_event,
            detection_subscribers.settle_sport_changed_for_event,
            detection_subscribers.settle_hidden_changed_for_event,
            detection_subscribers.settle_threshold_use_changed_for_event,
            detection_subscribers.settle_entered_changed_for_event,
            detection_subscribers.settle_body_profile_changed_for_event,
        ],
    )
    def test_a_malformed_event_raises_so_the_runner_retries_it(self, db, handler):
        event = new_event(activity_events.ACTIVITY_CREATED, {"user_id": "not-a-uuid"}, source="test")

        with pytest.raises(pydantic.ValidationError):
            handler(event)


class TestBus:
    def test_every_trigger_is_subscribed(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_created(activity))
        assert _detected_metrics(db, activity) == _BOTH

    def test_a_sport_change_published_on_the_bus_settles_the_owner(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_sport_changed(activity, activity.user_id))

        assert _detected_metrics(db, activity) == _BOTH

    def test_hiding_or_showing_published_on_the_bus_settles_the_owner(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_hidden_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_leaving_an_activity_out_or_back_published_on_the_bus_settles_the_owner(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_threshold_use_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_change_to_the_entered_values_published_on_the_bus_settles_the_owner(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_entered_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_change_to_the_birthdate_published_on_the_bus_settles_the_user(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_body_profile_changed(activity))

        assert _detected_metrics(db, activity) == _BOTH

    def test_a_trim_change_published_on_the_bus_settles_the_owner(self, db, events, activity):
        detection_subscribers.register_bus_subscribers(events)

        events.publish(_updated(activity, "trim_start_ms", "trim_end_ms"))

        assert _detected_metrics(db, activity) == _BOTH

    @pytest.mark.parametrize(
        "handler",
        [
            detection_subscribers.on_activity_created_settle_thresholds,
            detection_subscribers.on_activity_updated_settle_thresholds,
            detection_subscribers.on_activity_sport_changed_settle_thresholds,
            detection_subscribers.on_activity_hidden_changed_settle_thresholds,
            detection_subscribers.on_activity_threshold_use_changed_settle_thresholds,
            detection_subscribers.on_entered_thresholds_changed_settle_thresholds,
            detection_subscribers.on_body_profile_changed_settle_thresholds,
        ],
    )
    def test_a_failure_in_the_handler_never_reaches_the_publisher(self, db, handler):
        event = new_event(activity_events.ACTIVITY_CREATED, {"user_id": "not-a-uuid"}, source="test")

        handler(event)


def test_the_subscriber_ids_are_stable():
    assert (
        detection_subscribers.CREATED_SUBSCRIBER_ID,
        detection_subscribers.UPDATED_SUBSCRIBER_ID,
        detection_subscribers.SPORT_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.HIDDEN_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.THRESHOLD_USE_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.ENTERED_CHANGED_SUBSCRIBER_ID,
        detection_subscribers.BODY_PROFILE_SUBSCRIBER_ID,
    ) == (
        "training_threshold_detection.settle_created",
        "training_threshold_detection.settle_updated",
        "training_threshold_detection.settle_sport_changed",
        "training_threshold_detection.settle_hidden_changed",
        "training_threshold_detection.settle_threshold_use_changed",
        "training_threshold_detection.settle_entered_changed",
        "training_threshold_detection.settle_body_profile_changed",
    )
