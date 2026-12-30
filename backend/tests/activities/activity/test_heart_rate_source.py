"""The heart-rate sensors a stored activity's file names, as storing and recomputing it records them, on PostgreSQL."""

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity, make_parsed_activity
from tests._factories.users import make_user

_SOURCE = activity_constants.HeartRateSource


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


def _stored(db, activity_id) -> int | None:
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    return row.heart_rate_source


class TestAStoredActivity:
    @pytest.mark.parametrize(("source", "stored"), [(_SOURCE.EXTERNAL, 1), (_SOURCE.WRIST, 2), (_SOURCE.MIXED, 3)])
    def test_keeps_the_source_its_file_names(self, db, owner, source, stored):
        activity = make_activity(db, owner.id, average_hr=150, heart_rate_source=source)

        read = activity_crud.get_activity_by_id_from_user_id(activity.id, owner.id, db)

        assert read is not None
        assert read.heart_rate_source is source
        assert _stored(db, activity.id) == stored

    def test_whose_file_names_no_sensor_has_no_source(self, db, owner):
        activity = make_activity(db, owner.id, average_hr=150)

        assert activity.heart_rate_source is None
        assert _stored(db, activity.id) is None


class TestARecomputedActivity:
    def test_takes_the_source_of_the_better_file(self, db, owner):
        activity = make_activity(db, owner.id, average_hr=150)
        better = make_parsed_activity(owner.id, average_hr=150, heart_rate_source=_SOURCE.MIXED).activity

        assert activity_crud.update_recomputed_values(activity.id, better, 1, take_text=False, db=db)

        assert _stored(db, activity.id) == _SOURCE.MIXED.stored

    def test_loses_its_source_to_a_better_file_that_names_none(self, db, owner):
        activity = make_activity(db, owner.id, average_hr=150, heart_rate_source=_SOURCE.WRIST)
        assert _stored(db, activity.id) == _SOURCE.WRIST.stored
        better = make_parsed_activity(owner.id, average_hr=150).activity

        assert activity_crud.update_recomputed_values(activity.id, better, 1, take_text=False, db=db)

        assert _stored(db, activity.id) is None
