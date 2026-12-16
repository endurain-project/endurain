"""Where a stored activity's calories came from, as storing and recomputing it records it, on PostgreSQL."""

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity, make_parsed_activity
from tests._factories.users import make_user

_METHOD = activity_constants.CaloriesMethod


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


def _stored(db, activity_id) -> activity_models.Activity:
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    return row


class TestAStoredActivity:
    def test_whose_source_has_calories_records_them(self, db, owner):
        activity = make_activity(db, owner.id, calories=512)

        assert activity.calories_method is _METHOD.RECORDED
        assert _stored(db, activity.id).calories_method == _METHOD.RECORDED.stored

    def test_whose_source_has_none_has_no_method(self, db, owner):
        activity = make_activity(db, owner.id)

        assert activity.calories is None
        assert activity.calories_method is None

    def test_restored_with_an_estimate_keeps_the_method_it_was_estimated_by(self, db, owner):
        activity = make_activity(db, owner.id, calories=640, calories_method=_METHOD.MET.stored)

        assert activity.calories_method is _METHOD.MET

    def test_restored_with_a_method_but_no_calories_has_no_method(self, db, owner):
        activity = make_activity(db, owner.id, calories_method=_METHOD.MET.stored)

        assert activity.calories_method is None


class TestARecomputedActivity:
    def test_takes_the_calories_of_a_source_that_has_them_as_recorded(self, db, owner):
        activity = make_activity(db, owner.id, calories=640, calories_method=_METHOD.MET.stored)
        better = make_parsed_activity(owner.id, calories=700).activity

        assert activity_crud.update_recomputed_values(activity.id, better, 1, take_text=False, db=db)

        row = _stored(db, activity.id)
        assert (row.calories, row.calories_method) == (700, _METHOD.RECORDED.stored)

    def test_loses_its_estimate_to_a_source_without_calories(self, db, owner):
        activity = make_activity(db, owner.id, calories=640, calories_method=_METHOD.MET.stored)
        better = make_parsed_activity(owner.id).activity

        assert activity_crud.update_recomputed_values(activity.id, better, 1, take_text=False, db=db)

        row = _stored(db, activity.id)
        assert (row.calories, row.calories_method) == (None, None)
