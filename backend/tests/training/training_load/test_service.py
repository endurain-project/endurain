"""Settling efforts and computing loads and the fitness series, on PostgreSQL."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

import core.date_range as core_date_range
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as constants
import modules.training.training_load.crud as crud
import modules.training.training_load.service as service
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity, make_multisport, make_samples
from tests._factories.training import make_effort, make_threshold
from tests._factories.users import make_user

_TYPE = activity_constants.ActivityType
_DAY = date(2025, 3, 10)


def _ride(db, user_id, day: date = _DAY, *, hour: int = 8, power: int | None = 250, **overrides):
    """Stage an hour-long ride at ``hour`` o'clock UTC on a day, at ``power`` watts normalized."""
    start = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return make_activity(
        db,
        user_id,
        activity_type=_TYPE.RIDE.stored,
        start_time=start,
        end_time=start + timedelta(hours=1),
        normalized_power=power,
        **overrides,
    )


def _ftp(db, user_id, value: int = 250, effective_from: date = date(2024, 1, 1)):
    return make_threshold(db, user_id, metric="ftp", sport="bike", value=value, effective_from=effective_from)


def _series(db, user_id, start: date, end: date):
    return service.load_series(user_id, core_date_range.DateRange(start, end), db)


class TestSettleEffort:
    def test_it_stores_the_effort_of_the_samples(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[150.0] * 5)

        assert service.settle_effort(activity.id, db) is True

        effort = crud.get_efforts([activity.id], db)[activity.id]
        assert effort.hr_min_bpm == 150
        assert effort.hr_seconds is not None and sum(effort.hr_seconds) == pytest.approx(4.0)

    def test_it_replaces_an_effort_that_no_longer_matches_the_samples(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0] * 3)
        make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), graded_speed=None)

        assert service.settle_effort(activity.id, db) is True

        assert crud.get_efforts([activity.id], db)[activity.id].hr_min_bpm == 150

    def test_it_stores_the_stamp_of_the_samples_it_read(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0] * 3)

        service.settle_effort(activity.id, db)

        stamp = dict(activity_streams_integration.list_samples_stamps(db))[activity.id]
        assert crud.get_efforts([activity.id], db)[activity.id].samples_stored_at == stamp

    def test_it_deletes_the_effort_when_the_samples_are_gone(self, db, user):
        activity = make_activity(db, user.id)
        make_effort(db, activity)

        assert service.settle_effort(activity.id, db) is False

        assert crud.get_efforts([activity.id], db) == {}

    def test_it_stores_an_empty_effort_when_the_samples_hold_none(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000], power=[100.0, 100.0])
        make_effort(db, activity)

        assert service.settle_effort(activity.id, db) is True

        effort = crud.get_efforts([activity.id], db)[activity.id]
        assert (effort.hr_min_bpm, effort.hr_seconds, effort.graded_speed) == (None, None, None)

    def test_a_multisport_activity_has_no_effort_of_its_own(self, db, user):
        parent, _legs = make_multisport(db, user.id)
        make_samples(db, parent, [0, 1000], heart_rate=[150.0, 150.0])

        assert service.settle_effort(parent.id, db) is False

        assert crud.get_efforts([parent.id], db) == {}

    def test_a_missing_activity_is_skipped(self, db):
        assert service.settle_effort(uuid.uuid4(), db) is False


class TestActivityLoad:
    def test_a_stand_alone_activity(self, db, user):
        _ftp(db, user.id)
        activity = _ride(db, user.id)

        result = service.activity_load(user.id, activity.id, db)

        assert result.load == pytest.approx(100.0)
        assert result.method is constants.TrainingLoadMethod.POWER

    def test_a_heart_rate_load_reads_the_stored_effort(self, db, user):
        for metric, value in (("resting_hr", 50), ("max_hr", 190), ("threshold_hr", 170)):
            make_threshold(db, user.id, metric=metric, value=value)
        activity = make_activity(db, user.id, average_hr=100)
        make_effort(db, activity, hr_min_bpm=170, hr_seconds=(3600.0,), graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert result.load == pytest.approx(100.0)
        assert result.method is constants.TrainingLoadMethod.HEART_RATE

    def test_a_woman_gets_the_womens_exponent(self, db):
        woman = make_user(db, timezone="UTC", gender="female")
        man = make_user(db, timezone="UTC", gender="male")
        loads = []
        for owner in (woman, man):
            for metric, value in (("resting_hr", 50), ("max_hr", 190), ("threshold_hr", 170)):
                make_threshold(db, owner.id, metric=metric, value=value)
            activity = make_activity(db, owner.id, average_hr=150)
            loads.append(service.activity_load(owner.id, activity.id, db).load)

        assert loads[0] != pytest.approx(loads[1])

    def test_a_leg(self, db, user):
        _ftp(db, user.id)
        _parent, legs = make_multisport(
            db,
            user.id,
            legs=({"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "normalized_power": 250},),
        )

        assert service.activity_load(user.id, legs[0].id, db).load == pytest.approx(100.0)

    def test_a_multisport_activity_is_the_sum_of_its_legs(self, db, user):
        _ftp(db, user.id)
        ride = {"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60}
        parent, _legs = make_multisport(
            db,
            user.id,
            legs=(
                {**ride, "normalized_power": 250},
                {"activity_type": _TYPE.TRANSITION.stored, "distance": 0, "minutes": 5},
                {**ride, "normalized_power": 200},
            ),
        )

        result = service.activity_load(user.id, parent.id, db)

        assert result.load == pytest.approx(100.0 + 64.0)
        assert (result.intensity, result.method, result.threshold_metric, result.missing, result.sport) == (
            None,
            None,
            None,
            (),
            None,
        )

    def test_a_multisport_activity_whose_legs_have_no_load_has_none(self, db, user):
        parent, _legs = make_multisport(db, user.id)

        assert service.activity_load(user.id, parent.id, db).load is None

    def test_the_activity_of_another_user_is_not_found(self, db, user, other):
        activity = _ride(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            service.activity_load(user.id, activity.id, db)

    def test_a_missing_activity_is_not_found(self, db, user):
        with pytest.raises(core_exceptions.NotFoundError):
            service.activity_load(user.id, uuid.uuid4(), db)


class TestLoadSeries:
    def test_the_default_window_is_ninety_days_ending_on_the_users_local_today(self, db, user):
        today = users_integration.local_today(user.id, db)

        series = service.load_series(user.id, core_date_range.DateRange(), db)

        assert (len(series), series[0].date, series[-1].date) == (90, today - timedelta(days=89), today)

    def test_a_start_alone_runs_to_today(self, db, user):
        today = users_integration.local_today(user.id, db)

        series = service.load_series(user.id, core_date_range.DateRange(start_date=today - timedelta(days=4)), db)

        assert [entry.date for entry in series] == [today - timedelta(days=n) for n in (4, 3, 2, 1, 0)]

    def test_both_bounds_are_included(self, db, user):
        series = _series(db, user.id, _DAY, _DAY + timedelta(days=2))

        assert [entry.date for entry in series] == [_DAY + timedelta(days=n) for n in range(3)]

    def test_without_any_load_every_day_is_zero(self, db, user):
        series = _series(db, user.id, _DAY, _DAY + timedelta(days=2))

        assert all((e.load, e.fitness, e.fatigue, e.form) == (0.0, 0.0, 0.0, 0.0) for e in series)

    def test_an_end_in_the_future_is_refused(self, db, user):
        tomorrow = users_integration.local_today(user.id, db) + timedelta(days=1)

        with pytest.raises(core_exceptions.InvalidInputError):
            service.load_series(user.id, core_date_range.DateRange(end_date=tomorrow), db)

    def test_a_start_after_the_end_is_refused(self, db, user):
        tomorrow = users_integration.local_today(user.id, db) + timedelta(days=1)

        with pytest.raises(core_exceptions.InvalidInputError):
            service.load_series(user.id, core_date_range.DateRange(start_date=tomorrow), db)

    def test_a_window_over_the_maximum_is_refused(self, db, user):
        end = _DAY + timedelta(days=constants.MAX_WINDOW_DAYS)

        with pytest.raises(core_exceptions.InvalidInputError):
            _series(db, user.id, _DAY, end)

    def test_a_window_of_the_maximum_is_served(self, db, user):
        end = users_integration.local_today(user.id, db)
        start = end - timedelta(days=constants.MAX_WINDOW_DAYS - 1)

        assert len(_series(db, user.id, start, end)) == constants.MAX_WINDOW_DAYS

    def test_one_activity_gives_the_reference_fitness_and_fatigue(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id)

        first, second = _series(db, user.id, _DAY, _DAY + timedelta(days=1))

        assert (first.load, first.fitness, first.fatigue, first.form) == (
            pytest.approx(100.0),
            pytest.approx(2.3528, abs=1e-4),
            pytest.approx(13.3122, abs=1e-4),
            0.0,
        )
        assert (second.load, second.form) == (0.0, pytest.approx(-10.9594, abs=1e-4))

    def test_two_activities_of_a_day_add_up(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id, hour=6)
        _ride(db, user.id, hour=18, power=200)

        (entry,) = _series(db, user.id, _DAY, _DAY)

        assert entry.load == pytest.approx(164.0)

    def test_history_before_the_window_counts(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id)

        (entry,) = _series(db, user.id, _DAY + timedelta(days=1), _DAY + timedelta(days=1))

        assert entry.fitness == pytest.approx(2.3528 * 2.718281828 ** (-1 / 42), abs=1e-3)

    def test_an_activity_after_the_window_is_left_out(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id, _DAY + timedelta(days=1))

        (entry,) = _series(db, user.id, _DAY, _DAY)

        assert (entry.load, entry.fitness) == (0.0, 0.0)

    def test_another_users_activities_are_left_out(self, db, user, other):
        _ftp(db, other.id)
        _ride(db, other.id)

        (entry,) = _series(db, user.id, _DAY, _DAY)

        assert entry.load == 0.0

    def test_a_back_dated_ftp_changes_the_loads_from_its_date_only(self, db, user):
        _ftp(db, user.id, 250)
        for n in range(3):
            _ride(db, user.id, _DAY + timedelta(days=n))
        before = [entry.load for entry in _series(db, user.id, _DAY, _DAY + timedelta(days=2))]
        _ftp(db, user.id, 500, _DAY + timedelta(days=1))

        after = [entry.load for entry in _series(db, user.id, _DAY, _DAY + timedelta(days=2))]

        assert before == [pytest.approx(100.0)] * 3
        assert after == [pytest.approx(100.0), pytest.approx(25.0), pytest.approx(25.0)]

    def test_an_activity_is_on_its_own_local_date(self, db, user):
        _ftp(db, user.id)
        # 23:30 UTC on the 10th is 12:30 on the 11th in Auckland, and 15:30 on the 10th in Los Angeles.
        for zone in ("Pacific/Auckland", "America/Los_Angeles"):
            start = datetime(2025, 3, 10, 23, 30, tzinfo=UTC)
            make_activity(
                db,
                user.id,
                activity_type=_TYPE.RIDE.stored,
                start_time=start,
                end_time=start + timedelta(hours=1),
                timezone=zone,
                normalized_power=250,
            )

        loads = {entry.date: entry.load for entry in _series(db, user.id, _DAY, _DAY + timedelta(days=1))}

        assert loads == {_DAY: pytest.approx(100.0), _DAY + timedelta(days=1): pytest.approx(100.0)}

    def test_a_multisport_parent_is_not_counted_with_its_legs(self, db, user):
        _ftp(db, user.id)
        make_multisport(
            db,
            user.id,
            legs=({"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "normalized_power": 250},),
            normalized_power=250,
        )

        (entry,) = _series(db, user.id, _DAY, _DAY)

        assert entry.load == pytest.approx(100.0)
