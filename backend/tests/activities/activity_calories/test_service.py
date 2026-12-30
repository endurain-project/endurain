"""What settling calories does to the activities a user holds, on PostgreSQL."""

import uuid
from datetime import date

import pytest
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.service as activity_calories_service
import modules.users.users.models as users_models
from tests._factories.activities import make_activity, make_multisport
from tests._factories.health import make_health_weight
from tests._factories.users import make_user

_TYPE = activity_constants.ActivityType
_METHOD = activity_constants.CaloriesMethod

#: A run of an hour (the activity factory's default) at 9.8 MET for a 75 kg owner (the weight factory's default).
_RUN_AT_75_KG = 735


@pytest.fixture
def owner(committed_sessions):
    """A user of 75 kg since before any activity, with no birthdate and no sex given."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        make_health_weight(db, user.id)
        db.commit()
    return user


@pytest.fixture
def stored(committed_sessions):
    """Return a function that reads an activity's calories and their method back."""

    def read(activity_id) -> tuple[int | None, activity_constants.CaloriesMethod | None]:
        with committed_sessions() as db:
            row = db.get(activity_models.Activity, activity_id)
            assert row is not None
            method = row.calories_method
            return row.calories, _METHOD.from_stored(method) if method is not None else None

    return read


def _make(committed_sessions, user_id, **overrides):
    with committed_sessions() as db:
        activity = make_activity(db, user_id, **overrides)
        db.commit()
    return activity


class TestACreatedActivity:
    def test_without_calories_gets_an_estimate(self, committed_sessions, owner, stored):
        activity = _make(committed_sessions, owner.id)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, owner.id, None, db)

        assert stored(activity.id) == (_RUN_AT_75_KG, _METHOD.MET)

    def test_estimated_moves_updated_at_and_keeps_its_version(self, committed_sessions, owner):
        activity = _make(committed_sessions, owner.id)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, owner.id, None, db)

        with committed_sessions() as db:
            row = db.get(activity_models.Activity, activity.id)
            assert row is not None
            assert row.version == activity.version
            assert row.updated_at > activity.updated_at

    def test_keeps_the_calories_it_recorded(self, committed_sessions, owner, stored):
        activity = _make(committed_sessions, owner.id, calories=420)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, owner.id, None, db)

        assert stored(activity.id) == (420, _METHOD.RECORDED)

    def test_of_an_owner_without_a_weight_has_no_calories(self, committed_sessions, stored):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            db.commit()
        activity = _make(committed_sessions, user.id, average_hr=150)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, user.id, None, db)

        assert stored(activity.id) == (None, None)

    def test_of_an_owner_whose_first_weight_came_after_it_takes_that_weight(self, committed_sessions, stored):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            make_health_weight(db, user.id, date=date(2026, 6, 1), weight_kg=80.0)
            db.commit()
        activity = _make(committed_sessions, user.id)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, user.id, None, db)

        assert stored(activity.id) == (784, _METHOD.MET)

    def test_with_power_on_a_ride_is_estimated_from_its_work(self, committed_sessions, owner, stored):
        activity = _make(committed_sessions, owner.id, activity_type=_TYPE.RIDE.stored, average_power=200)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, owner.id, None, db)

        assert stored(activity.id) == (717, _METHOD.POWER)

    def test_of_an_owner_who_is_gone_is_left_as_it_is(self, committed_sessions, owner, stored):
        activity = _make(committed_sessions, owner.id)

        with committed_sessions() as db:
            activity_calories_service.settle_activity(activity.id, activity.id, None, db)

        assert stored(activity.id) == (None, None)


class TestAMultisportActivity:
    def test_adds_up_its_legs_and_takes_the_least_direct_method(self, committed_sessions, owner, stored):
        legs = (
            {"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "calories": 900},
            {"activity_type": _TYPE.RUN.stored, "distance": 10000, "minutes": 60},
        )
        with committed_sessions() as db:
            parent, (ride, run) = make_multisport(db, owner.id, legs=legs)
            db.commit()

        with committed_sessions() as db:
            activity_calories_service.settle_activity(run.id, owner.id, parent.id, db)

        assert stored(run.id) == (_RUN_AT_75_KG, _METHOD.MET)
        assert stored(ride.id) == (900, _METHOD.RECORDED)
        assert stored(parent.id) == (900 + _RUN_AT_75_KG, _METHOD.MET)

    def test_whose_legs_have_no_calories_has_none(self, committed_sessions, stored):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            parent, _legs = make_multisport(db, user.id)
            db.commit()

        with committed_sessions() as db:
            activity_calories_service.settle_activity(parent.id, user.id, None, db)

        assert stored(parent.id) == (None, None)


class TestSettlingAUser:
    def test_moves_an_estimate_to_the_heart_rate_once_the_owner_gives_their_birthdate_and_sex(
        self, committed_sessions, owner, stored
    ):
        activity = _make(committed_sessions, owner.id, average_hr=150)
        with committed_sessions() as db:
            activity_calories_service.settle_user(owner.id, db)
        assert stored(activity.id) == (_RUN_AT_75_KG, _METHOD.MET)

        with committed_sessions() as db:
            db.execute(
                update(users_models.Users)
                .where(users_models.Users.id == owner.id)
                .values(birthdate=date(1985, 1, 1), gender="male")
            )
            db.commit()

        with committed_sessions() as db:
            changed = activity_calories_service.settle_user(owner.id, db)

        # (-55.0969 + 0.6309 * 150 + 0.1988 * 75 + 0.2017 * 40) / 4.184 kcal a minute, for 60 minutes.
        assert changed == 1
        assert stored(activity.id) == (897, _METHOD.HEART_RATE)

    def test_in_a_date_range_leaves_the_activities_outside_it(self, committed_sessions, owner, stored):
        inside = _make(committed_sessions, owner.id)
        outside = _make(
            committed_sessions, owner.id, start_time="2025-05-10T08:00:00Z", end_time="2025-05-10T09:00:00Z"
        )

        with committed_sessions() as db:
            activity_calories_service.settle_user(owner.id, db, start_date=date(2025, 3, 1), end_date=date(2025, 4, 1))

        assert stored(inside.id) == (_RUN_AT_75_KG, _METHOD.MET)
        assert stored(outside.id) == (None, None)

    def test_takes_an_estimate_away_once_the_owner_has_no_weight(self, committed_sessions, stored):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            db.commit()
        activity = _make(committed_sessions, user.id, calories=640, calories_method=_METHOD.MET.stored)

        with committed_sessions() as db:
            activity_calories_service.settle_user(user.id, db)

        assert stored(activity.id) == (None, None)

    def test_who_is_gone_changes_nothing(self, committed_sessions):
        with committed_sessions() as db:
            changed = activity_calories_service.settle_user(uuid.uuid4(), db)

        assert changed == 0


class TestTheSweep:
    def test_estimates_every_users_activities_once(self, committed_sessions, owner, stored):
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC")
            make_health_weight(db, other.id, weight_kg=60.0)
            db.commit()
        mine = _make(committed_sessions, owner.id)
        theirs = _make(committed_sessions, other.id)

        with committed_sessions() as db:
            first = activity_calories_service.sweep(db)
        with committed_sessions() as db:
            second = activity_calories_service.sweep(db)

        assert (first, second) == (2, 0)
        assert stored(mine.id) == (_RUN_AT_75_KG, _METHOD.MET)
        assert stored(theirs.id) == (588, _METHOD.MET)

    def test_a_user_whose_settling_fails_is_logged_and_the_sweep_goes_on(
        self, committed_sessions, stored, monkeypatch, caplog
    ):
        (bad, bad_run), (_, good_run) = _two_owners_with_a_run(committed_sessions)
        error = RuntimeError("boom")
        _failing_for(monkeypatch, bad, error)

        with committed_sessions() as db, caplog.at_level("INFO"):
            changed = activity_calories_service.sweep(db)

        assert changed == 1
        assert stored(bad_run.id) == (None, None)
        assert stored(good_run.id) == (_RUN_AT_75_KG, _METHOD.MET)
        [record] = [r for r in caplog.records if getattr(r, "user_id", None) == bad]
        assert record.levelname == "WARNING" and record.exc_info[1] is error

    def test_a_database_out_of_reach_stops_the_sweep(self, committed_sessions, stored, monkeypatch):
        (bad, _), (_, good_run) = _two_owners_with_a_run(committed_sessions)
        outage = OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True)
        _failing_for(monkeypatch, bad, outage)

        with committed_sessions() as db, pytest.raises(OperationalError):
            activity_calories_service.sweep(db)

        assert stored(good_run.id) == (None, None)


def _two_owners_with_a_run(committed_sessions):
    """Commit two users of 75 kg with a run each; return ``(user_id, run)`` pairs in the order the sweep visits them."""
    with committed_sessions() as db:
        users = [make_user(db, timezone="UTC").id for _ in range(2)]
        for user_id in users:
            make_health_weight(db, user_id)
        db.commit()
    return [(user_id, _make(committed_sessions, user_id)) for user_id in sorted(users)]


def _failing_for(monkeypatch, failing_user_id, error: Exception) -> None:
    """Make settling one user raise an error; every other user settles as usual."""
    settle = activity_calories_service.settle_user

    def settle_or_fail(user_id, db):
        if user_id == failing_user_id:
            raise error
        return settle(user_id, db)

    monkeypatch.setattr(activity_calories_service, "settle_user", settle_or_fail)


class TestAWeightChange:
    def test_to_the_first_weight_estimates_the_activities_before_it(self, committed_sessions, stored):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            db.commit()
        activity = _make(committed_sessions, user.id)
        with committed_sessions() as db:
            make_health_weight(db, user.id, date=date(2026, 1, 1), weight_kg=80.0)
            db.commit()

        with committed_sessions() as db:
            changed = activity_calories_service.settle_after_weight_change(user.id, [date(2026, 1, 1)], db)

        assert changed == 1
        assert stored(activity.id) == (784, _METHOD.MET)

    def test_between_two_weights_moves_only_the_activities_up_to_the_next(self, committed_sessions, owner, stored):
        before = _make(committed_sessions, owner.id, start_time="2025-02-10T08:00:00Z", end_time="2025-02-10T09:00:00Z")
        between = _make(committed_sessions, owner.id)
        after = _make(committed_sessions, owner.id, start_time="2025-06-10T08:00:00Z", end_time="2025-06-10T09:00:00Z")
        with committed_sessions() as db:
            make_health_weight(db, owner.id, date=date(2025, 6, 1), weight_kg=70.0)
            activity_calories_service.settle_user(owner.id, db)
            make_health_weight(db, owner.id, date=date(2025, 3, 1), weight_kg=80.0)
            db.commit()

        with committed_sessions() as db:
            changed = activity_calories_service.settle_after_weight_change(owner.id, [date(2025, 3, 1)], db)

        assert changed == 1
        assert stored(before.id) == (_RUN_AT_75_KG, _METHOD.MET)
        assert stored(between.id) == (784, _METHOD.MET)
        assert stored(after.id) == (686, _METHOD.MET)

    def test_of_an_owner_who_is_gone_changes_nothing(self, committed_sessions):
        with committed_sessions() as db:
            changed = activity_calories_service.settle_after_weight_change(uuid.uuid4(), [date(2025, 3, 1)], db)

        assert changed == 0
