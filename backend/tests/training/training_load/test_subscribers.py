"""An activity's training effort is settled when it is created or its analysis is applied."""

from datetime import date

import jasil.runtime as platform_runtime
import pydantic
import pytest
from jasil.events import new_event

import modules.activities.activity.events as activity_events
import modules.health.health_data_sources.events as health_data_sources_events
import modules.health.health_sleep.events as health_sleep_events
import modules.training.training_load.crud as crud
import modules.training.training_load.events as training_load_events
import modules.training.training_load.subscribers as subscribers
import modules.training.training_thresholds.events as training_thresholds_events
import modules.users.users.events as users_events
from tests._factories.activities import make_activity, make_multisport, make_samples


@pytest.fixture
def events():
    return platform_runtime.get_active_platform().events


@pytest.fixture
def activity(db, user):
    """A run with an hour of heart-rate samples and no effort."""
    stored = make_activity(db, user.id)
    make_samples(db, stored, [0, 1000, 2000, 3000, 4000], heart_rate=[150.0] * 5)
    return stored


def _created(activity):
    payload = activity_events.ActivityCreatedPayload(activity_id=activity.id, user_id=activity.user_id)
    return new_event(activity_events.ACTIVITY_CREATED, payload.model_dump(mode="json"), source="test")


def _updated(activity, *changed_fields: str):
    payload = activity_events.ActivityUpdatedPayload(
        activity_id=activity.id, user_id=activity.user_id, changed_fields=list(changed_fields)
    )
    return new_event(activity_events.ACTIVITY_UPDATED, payload.model_dump(mode="json"), source="test")


def _priority_changed(user_id, metric):
    payload = health_data_sources_events.PriorityChangedPayload(user_id=user_id, metric=metric)
    return new_event(
        health_data_sources_events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED, payload.model_dump(mode="json"), source="test"
    )


def _stored(db, activity):
    return crud.get_efforts([activity.id], db).get(activity.id)


class TestBus:
    def test_a_created_activity_gets_its_effort_when_the_event_is_published(self, db, events, activity):
        subscribers.register_bus_subscribers(events)

        events.publish(_created(activity))

        assert _stored(db, activity) is not None

    def test_an_updated_activity_gets_its_effort_when_its_analysis_was_applied(self, db, events, activity):
        subscribers.register_bus_subscribers(events)

        events.publish(_updated(activity, "analysis_version", "distance"))

        assert _stored(db, activity) is not None

    def test_a_failure_in_a_handler_never_reaches_the_publisher(self, db):
        event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": "not-a-uuid"}, source="test")

        subscribers.on_activity_created_settle_effort(event)
        subscribers.on_activity_updated_settle_effort(event)


class TestCreatedHandler:
    def test_it_settles_the_activity_named_in_the_event(self, db, activity):
        subscribers.settle_created_effort_for_event(_created(activity))

        assert _stored(db, activity) is not None

    def test_it_is_idempotent(self, db, activity):
        subscribers.settle_created_effort_for_event(_created(activity))
        first = _stored(db, activity)

        subscribers.settle_created_effort_for_event(_created(activity))

        assert _stored(db, activity) == first

    def test_a_multisport_parent_is_skipped(self, db, user):
        parent, _legs = make_multisport(db, user.id)
        make_samples(db, parent, [0, 1000, 2000], heart_rate=[150.0] * 3)

        subscribers.settle_created_effort_for_event(_created(parent))

        assert _stored(db, parent) is None

    def test_a_malformed_event_raises_so_the_runner_retries_it(self, db):
        event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": "not-a-uuid"}, source="test")

        with pytest.raises(pydantic.ValidationError):
            subscribers.settle_created_effort_for_event(event)


class TestUpdatedHandler:
    def test_it_settles_when_the_analysis_version_changed(self, db, activity):
        subscribers.settle_updated_effort_for_event(_updated(activity, "analysis_version"))

        assert _stored(db, activity) is not None

    def test_it_settles_when_the_trim_window_changed(self, db, activity):
        subscribers.settle_updated_effort_for_event(_updated(activity, "trim_start_ms", "trim_end_ms"))

        assert _stored(db, activity) is not None

    def test_it_is_idempotent(self, db, activity):
        subscribers.settle_updated_effort_for_event(_updated(activity, "analysis_version"))
        first = _stored(db, activity)

        subscribers.settle_updated_effort_for_event(_updated(activity, "analysis_version"))

        assert _stored(db, activity) == first

    @pytest.mark.parametrize("changed_fields", [(), ("name", "private_notes")])
    def test_it_ignores_an_update_that_leaves_the_analysis_alone(self, db, activity, changed_fields):
        subscribers.settle_updated_effort_for_event(_updated(activity, *changed_fields))

        assert _stored(db, activity) is None

    def test_a_multisport_parent_is_skipped(self, db, user):
        parent, _legs = make_multisport(db, user.id)
        make_samples(db, parent, [0, 1000, 2000], heart_rate=[150.0] * 3)

        subscribers.settle_updated_effort_for_event(_updated(parent, "analysis_version"))

        assert _stored(db, parent) is None


_STALE_DAY = date(2020, 1, 1)


def _stale(db, user_id):
    """Store a day no activity has, which a recompute drops."""
    crud.replace_days(user_id, {_STALE_DAY: 99.0}, db)
    db.commit()


def _days(db, user_id):
    return crud.get_daily_loads(user_id, None, db)


def _pending(db, user_id):
    computation = crud.get_computation(user_id, db)
    assert computation is not None
    return computation.pending


def _deleted(activity, user_id):
    payload = activity_events.ActivityDeletedPayload(activity_id=activity.id, user_id=user_id)
    return new_event(activity_events.ACTIVITY_DELETED, payload.model_dump(mode="json"), source="test")


def _user_event(name, payload_type, user_id):
    return new_event(name, payload_type(user_id=user_id).model_dump(mode="json"), source="test")


class TestDailyLoads:
    def test_a_created_activity_is_in_the_owners_days(self, db, user, activity):
        subscribers.settle_created_effort_for_event(_created(activity))

        assert set(_days(db, user.id)) == {activity.start_time.date()}
        assert not _pending(db, user.id)

    @pytest.mark.parametrize(
        "changed_field", ["distance", "start_time", "workout_rpe", "analysis_version", "is_hidden"]
    )
    def test_an_update_of_what_a_load_reads_recomputes_the_owners_days(self, db, user, activity, changed_field):
        _stale(db, user.id)

        subscribers.settle_updated_effort_for_event(_updated(activity, changed_field))

        assert set(_days(db, user.id)) == {activity.start_time.date()}
        assert not _pending(db, user.id)

    def test_an_update_of_nothing_a_load_reads_leaves_the_days_alone(self, db, user, activity):
        _stale(db, user.id)

        subscribers.settle_updated_effort_for_event(_updated(activity, "name", "private_notes"))

        assert set(_days(db, user.id)) == {_STALE_DAY}

    def test_a_deleted_activity_recomputes_the_owners_days(self, db, user, activity):
        _stale(db, user.id)

        subscribers.recompute_deleted_for_event(_deleted(activity, user.id))

        assert set(_days(db, user.id)) == {activity.start_time.date()}

    def test_a_deleted_activity_without_an_owner_recomputes_nothing(self, db, user, activity):
        _stale(db, user.id)

        subscribers.recompute_deleted_for_event(_deleted(activity, None))

        assert set(_days(db, user.id)) == {_STALE_DAY}

    @pytest.mark.parametrize(
        ("handler", "name", "payload_type"),
        [
            pytest.param(
                subscribers.recompute_entered_thresholds_for_event,
                training_thresholds_events.TRAINING_THRESHOLDS_ENTERED_CHANGED,
                training_thresholds_events.EnteredThresholdsChangedPayload,
                id="entered thresholds",
            ),
            pytest.param(
                subscribers.recompute_detected_thresholds_for_event,
                training_thresholds_events.TRAINING_THRESHOLDS_DETECTED_CHANGED,
                training_thresholds_events.DetectedThresholdsChangedPayload,
                id="detected thresholds",
            ),
            pytest.param(
                subscribers.recompute_sleep_for_event,
                health_sleep_events.HEALTH_SLEEP_CHANGED,
                health_sleep_events.SleepChangedPayload,
                id="sleep",
            ),
            pytest.param(
                subscribers.recompute_body_profile_for_event,
                users_events.USERS_BODY_PROFILE_CHANGED,
                users_events.BodyProfileChangedPayload,
                id="body profile",
            ),
        ],
    )
    def test_a_change_of_what_the_loads_read_recomputes_the_users_days(
        self, db, user, activity, handler, name, payload_type
    ):
        _stale(db, user.id)

        handler(_user_event(name, payload_type, user.id))

        assert set(_days(db, user.id)) == {activity.start_time.date()}
        assert not _pending(db, user.id)

    def test_another_order_of_the_sleep_sources_recomputes_the_users_days(self, db, user, events, activity):
        _stale(db, user.id)
        subscribers.register_bus_subscribers(events)

        events.publish(_priority_changed(user.id, "sleep"))

        assert set(_days(db, user.id)) == {activity.start_time.date()}
        assert not _pending(db, user.id)

    @pytest.mark.parametrize("metric", ["steps", "weight", "water"])
    def test_another_order_of_another_metrics_sources_recomputes_nothing(self, db, user, activity, metric):
        _stale(db, user.id)

        subscribers.recompute_sleep_priority_for_event(_priority_changed(user.id, metric))

        assert set(_days(db, user.id)) == {_STALE_DAY}

    def test_a_settings_change_recomputes_what_its_write_requested(self, db, user, activity):
        _stale(db, user.id)
        event = _user_event(
            training_load_events.TRAINING_LOAD_SETTINGS_CHANGED, training_load_events.SettingsChangedPayload, user.id
        )
        subscribers.recompute_settings_for_event(event)
        assert set(_days(db, user.id)) == {_STALE_DAY}

        crud.request_recompute(user.id, db)
        db.commit()
        subscribers.recompute_settings_for_event(event)

        assert set(_days(db, user.id)) == {activity.start_time.date()}

    def test_a_malformed_event_raises_so_the_runner_retries_it(self, db):
        event = new_event(health_sleep_events.HEALTH_SLEEP_CHANGED, {"user_id": "not-a-uuid"}, source="test")

        with pytest.raises(pydantic.ValidationError):
            subscribers.recompute_sleep_for_event(event)
