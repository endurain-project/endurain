"""What the training load reads of a user's activities, on PostgreSQL."""

from datetime import UTC, date, datetime, timedelta

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.integration_service as activity_integration
from tests._factories.activities import make_activity, make_multisport
from tests._factories.users import make_user

_START = datetime(2025, 3, 10, 8, 0, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


def _at(db, user_id, start: datetime, **overrides):
    return make_activity(db, user_id, start_time=start, end_time=start + timedelta(hours=1), **overrides)


class TestListTrainingLoadInputs:
    def test_it_reads_what_the_load_needs_of_each_activity(self, db, owner):
        activity = _at(
            db,
            owner.id,
            _START,
            activity_type=activity_constants.ActivityType.RIDE.stored,
            distance=30000,
            total_timer_time=3000.0,
            normalized_power=210,
            average_hr=150,
            workout_rpe=70,
        )

        assert activity_crud.list_training_load_inputs(owner.id, db) == [
            activity_contracts.TrainingLoadInputs(
                id=activity.id,
                activity_type=activity_constants.ActivityType.RIDE,
                local_date=date(2025, 3, 10),
                active_seconds=3000.0,
                distance=30000,
                normalized_power=210,
                average_hr=150,
                workout_rpe=70,
            )
        ]

    def test_it_lists_activities_with_or_without_calories(self, db, owner):
        recorded = _at(db, owner.id, _START, calories=500)
        estimated = _at(db, owner.id, _START + timedelta(days=1))

        listed = activity_crud.list_training_load_inputs(owner.id, db)

        assert {row.id for row in listed} == {recorded.id, estimated.id}

    def test_a_multisport_parent_is_left_out_and_its_legs_are_listed(self, db, owner):
        parent, legs = make_multisport(db, owner.id)

        listed = activity_crud.list_training_load_inputs(owner.id, db)

        assert {row.id for row in listed} == {leg.id for leg in legs}
        assert parent.id not in {row.id for row in listed}

    def test_only_the_owners_activities_are_listed(self, db, owner):
        other = make_user(db, timezone="UTC")
        mine = _at(db, owner.id, _START)
        _at(db, other.id, _START)

        assert [row.id for row in activity_crud.list_training_load_inputs(owner.id, db)] == [mine.id]

    def test_the_date_is_the_day_it_started_on_in_the_activitys_own_timezone(self, db, owner):
        tokyo = _at(db, owner.id, datetime(2025, 3, 10, 23, 30, tzinfo=UTC), timezone="Asia/Tokyo")
        honolulu = _at(db, owner.id, datetime(2025, 3, 10, 5, 0, tzinfo=UTC), timezone="Pacific/Honolulu")

        dates = {row.id: row.local_date for row in activity_crud.list_training_load_inputs(owner.id, db)}

        assert dates == {tokyo.id: date(2025, 3, 11), honolulu.id: date(2025, 3, 9)}

    def test_the_end_date_is_inclusive_in_local_time(self, db, owner):
        before = _at(db, owner.id, datetime(2025, 3, 9, 23, 0, tzinfo=UTC))
        last_minute = _at(db, owner.id, datetime(2025, 3, 10, 23, 59, tzinfo=UTC))
        after = _at(db, owner.id, datetime(2025, 3, 11, 0, 0, tzinfo=UTC))
        tokyo_next_day = _at(db, owner.id, datetime(2025, 3, 10, 16, 0, tzinfo=UTC), timezone="Asia/Tokyo")

        listed = activity_crud.list_training_load_inputs(owner.id, db, end_date=date(2025, 3, 10))

        assert {row.id for row in listed} == {before.id, last_minute.id}
        assert after.id not in {row.id for row in listed}
        assert tokyo_next_day.id not in {row.id for row in listed}

    def test_the_start_date_is_inclusive_in_local_time(self, db, owner):
        _at(db, owner.id, datetime(2025, 3, 9, 23, 59, tzinfo=UTC))
        first_minute = _at(db, owner.id, datetime(2025, 3, 10, 0, 0, tzinfo=UTC))
        tokyo_same_day = _at(db, owner.id, datetime(2025, 3, 9, 16, 0, tzinfo=UTC), timezone="Asia/Tokyo")

        listed = activity_crud.list_training_load_inputs(owner.id, db, start_date=date(2025, 3, 10))

        assert {row.id for row in listed} == {first_minute.id, tokyo_same_day.id}

    def test_hidden_activities_are_left_out_only_when_asked(self, db, owner):
        shown = _at(db, owner.id, _START)
        hidden = _at(db, owner.id, _START + timedelta(days=1), is_hidden=True)

        everything = activity_integration.list_training_load_inputs(owner.id, db)
        counted = activity_integration.list_training_load_inputs(owner.id, db, exclude_hidden=True)

        assert {row.id for row in everything} == {shown.id, hidden.id}
        assert [row.id for row in counted] == [shown.id]

    def test_it_filters_to_the_given_ids(self, db, owner):
        first = _at(db, owner.id, _START)
        _at(db, owner.id, _START + timedelta(days=1))

        listed = activity_crud.list_training_load_inputs(owner.id, db, activity_ids=[first.id])

        assert [row.id for row in listed] == [first.id]

    def test_it_pages_by_id(self, db, owner):
        ids = sorted(_at(db, owner.id, _START + timedelta(days=day)).id for day in range(5))

        first = activity_crud.list_training_load_inputs(owner.id, db, limit=2)
        second = activity_crud.list_training_load_inputs(owner.id, db, after_id=first[-1].id, limit=2)
        rest = activity_crud.list_training_load_inputs(owner.id, db, after_id=second[-1].id, limit=2)

        assert [row.id for row in [*first, *second, *rest]] == ids

    def test_the_integration_service_forwards_every_filter(self, db, owner):
        ids = sorted(_at(db, owner.id, _START + timedelta(days=day)).id for day in range(4))

        listed = activity_integration.list_training_load_inputs(
            owner.id,
            db,
            after_id=ids[0],
            limit=2,
            activity_ids=ids,
            start_date=date(2025, 3, 1),
            end_date=date(2025, 3, 20),
        )

        assert [row.id for row in listed] == ids[1:3]
