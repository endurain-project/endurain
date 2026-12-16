"""An activity's training effort is settled when it is created or its analysis is applied."""

import jasil.runtime as platform_runtime
import pydantic
import pytest
from jasil.events import new_event

import modules.activities.activity.events as activity_events
import modules.training.training_load.crud as crud
import modules.training.training_load.subscribers as subscribers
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
