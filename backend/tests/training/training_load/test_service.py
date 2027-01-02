"""Settling efforts and computing loads and the fitness series, on PostgreSQL."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import update

import core.date_range as core_date_range
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as constants
import modules.training.training_load.contracts as contracts
import modules.training.training_load.crud as crud
import modules.training.training_load.schema as schema
import modules.training.training_load.service as service
import modules.training.training_thresholds.constants as thresholds_constants
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity, make_multisport, make_samples
from tests._factories.training import make_detected_threshold, make_effort, make_threshold, recompute_loads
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


def _activity(db, user_id, activity_type: activity_constants.ActivityType, day: date = _DAY, *, hours=1.0, **overrides):
    """Stage an activity of ``hours`` of active time at 8 o'clock UTC on a day."""
    start = datetime(day.year, day.month, day.day, 8, tzinfo=UTC)
    return make_activity(
        db,
        user_id,
        activity_type=activity_type.stored,
        start_time=start,
        end_time=start + timedelta(hours=hours),
        total_timer_time=hours * 3600,
        **overrides,
    )


def _heart_rates(db, user_id, *, threshold_sport: str | None = None):
    """Stage rest 50, max 190 and threshold 170 bpm: an hour at 170 bpm is a load of 100.

    The threshold is for all sports, or for ``threshold_sport`` only.
    """
    for metric, sport, value in (
        ("resting_hr", None, 50),
        ("max_hr", None, 190),
        ("threshold_hr", threshold_sport, 170),
    ):
        make_threshold(db, user_id, metric=metric, sport=sport, value=value)


def _ftp(db, user_id, value: int = 250, effective_from: date = date(2024, 1, 1)):
    return make_threshold(db, user_id, metric="ftp", sport="bike", value=value, effective_from=effective_from)


def _by_type(day):
    """The load of each activity type of a served day, in the order served."""
    return [(part.activity_type, part.load) for part in day.by_type]


def _series(db, user_id, start: date, end: date):
    """Recompute the stored daily loads of what the test staged, then read the window's days from them."""
    recompute_loads(db, user_id)
    return service.load_series(user_id, core_date_range.DateRange(start, end), db).days


class TestSettleEffort:
    def test_it_stores_the_effort_of_the_samples(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[150.0] * 5)

        assert service.settle_effort(activity.id, db) is True

        effort = crud.get_efforts([activity.id], db)[activity.id]
        assert effort.hr_min_bpm == 150
        assert effort.hr_seconds is not None and sum(effort.hr_seconds) == pytest.approx(4.0)

    def test_it_stores_the_recorded_time_of_samples_with_a_gap_in_the_heart_rate(self, db, user):
        activity = make_activity(db, user.id)
        heart_rate = [150.0] * 60 + [0.0] * 40 + [150.0] * 100
        make_samples(db, activity, [1000 * i for i in range(200)], heart_rate=heart_rate)

        assert service.settle_effort(activity.id, db) is True

        effort = crud.get_efforts([activity.id], db)[activity.id]
        assert effort.hr_seconds == (159.0,)
        assert effort.recorded_seconds == 199.0

    def test_it_replaces_an_effort_that_no_longer_matches_the_samples(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[150.0] * 3)
        make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)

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
        assert (effort.hr_min_bpm, effort.hr_seconds, effort.normalized_graded_speed) == (None, None, None)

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
        make_effort(db, activity, hr_min_bpm=170, hr_seconds=(3600.0,), normalized_graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert result.load == pytest.approx(100.0)
        assert result.method is constants.TrainingLoadMethod.HEART_RATE

    def test_a_heart_rate_load_is_measured_against_detected_values_aged_to_the_activitys_day(self, db, user):
        # Ten years on, 190 bpm is worth 183.0 and 170 bpm is worth 163.7.
        make_threshold(db, user.id, metric="resting_hr", value=50)
        measured_on = date(2015, 3, 10)
        for metric, sport, value in (("max_hr", None, 190), ("threshold_hr", "run", 170)):
            make_detected_threshold(
                db,
                user.id,
                metric=thresholds_constants.ThresholdMetric(metric),
                sport=sport,
                value=value,
                effective_from=measured_on,
            )
        activity = _activity(db, user.id, _TYPE.RUN, _DAY)
        make_effort(db, activity, hr_min_bpm=160, hr_seconds=(3600.0,), normalized_graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.HEART_RATE
        assert result.threshold_value == pytest.approx(163.74, abs=0.01)
        assert result.load == pytest.approx(91.64, abs=0.01)

    def test_the_route_and_the_series_count_the_heart_rate_over_the_recorded_time(self, db, user):
        _heart_rates(db, user.id)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0)
        make_effort(
            db, activity, hr_min_bpm=170, hr_seconds=(2400.0,), recorded_seconds=3600.0, normalized_graded_speed=None
        )

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(100.0))
        assert _series(db, user.id, _DAY, _DAY)[0].load == result.load

    def test_each_leg_of_a_multisport_activity_counts_over_its_own_recorded_time(self, db, user):
        _heart_rates(db, user.id)
        parent, legs = make_multisport(
            db,
            user.id,
            legs=(
                {"activity_type": _TYPE.RIDE.stored, "distance": 0, "minutes": 60},
                {"activity_type": _TYPE.RUN.stored, "distance": 0, "minutes": 30},
            ),
        )
        for leg, held, recorded in zip(legs, (2400.0, 1500.0), (3600.0, 1800.0), strict=True):
            make_effort(
                db, leg, hr_min_bpm=170, hr_seconds=(held,), recorded_seconds=recorded, normalized_graded_speed=None
            )

        loads = [service.activity_load(user.id, leg.id, db).load for leg in legs]

        assert loads == [pytest.approx(100.0), pytest.approx(50.0)]
        assert service.activity_load(user.id, parent.id, db).load == pytest.approx(150.0)

    def test_an_effort_without_a_histogram_is_measured_by_the_average(self, db, user):
        _heart_rates(db, user.id)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, average_hr=170)
        make_effort(db, activity, hr_min_bpm=None, hr_seconds=None)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(100.0))

    def test_the_seconds_above_an_entered_max_and_its_margin_count_at_the_rate_of_the_rest(self, db, user):
        _heart_rates(db, user.id)
        activity = make_activity(db, user.id, distance=0)
        make_effort(db, activity, hr_min_bpm=170, hr_seconds=(3000.0, *[0.0] * 28, 600.0), normalized_graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(100.0))

    @pytest.mark.parametrize(
        ("bpm", "method", "load"),
        [
            (191, constants.TrainingLoadMethod.HEART_RATE, 135.6429),
            (192, constants.TrainingLoadMethod.ASSUMED, 50.0),
        ],
    )
    def test_the_bound_follows_a_detected_max_aged_to_the_activitys_day(self, db, user, bpm, method, load):
        # Nine years on, 190 bpm is worth 183.7: the bound is 191.7 that day, and lower for a later activity.
        for metric, value in (("resting_hr", 50), ("threshold_hr", 170)):
            make_threshold(db, user.id, metric=metric, value=value)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0)
        make_detected_threshold(
            db,
            user.id,
            metric=thresholds_constants.ThresholdMetric.MAX_HR,
            sport=None,
            value=190,
            effective_from=date(2016, 3, 10),
            activity_id=activity.id,
        )
        make_effort(db, activity, hr_min_bpm=bpm, normalized_graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (method, pytest.approx(load, abs=1e-3))

    @pytest.mark.parametrize("samples", [True, False])
    def test_a_max_estimated_from_the_age_sets_no_bound(self, db, samples):
        athlete = make_user(db, timezone="UTC", birthdate=date(1995, 1, 1))
        for metric, value in (("resting_hr", 50), ("threshold_hr", 170)):
            make_threshold(db, athlete.id, metric=metric, value=value)
        activity = _activity(db, athlete.id, _TYPE.RUN, distance=0, average_hr=None if samples else 210)
        if samples:
            make_effort(db, activity, hr_min_bpm=210, normalized_graded_speed=None)

        result = service.activity_load(athlete.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(153.4856))

    def test_a_sport_measured_by_heart_rate_first_falls_to_the_pace_when_too_little_of_it_counts(self, db, user):
        _heart_rates(db, user.id)
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
        settings = schema.TrainingLoadSettingsUpdate(heart_rate_first_sports=[thresholds_constants.TrainingSport.RUN])
        crud.update_settings(user.id, settings, db, if_match="*")
        activity = _activity(db, user.id, _TYPE.RUN, average_hr=150)
        make_effort(db, activity, hr_min_bpm=198, hr_seconds=(1800.0, 1800.0), normalized_graded_speed=3.0)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.PACE, pytest.approx(81.0))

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
                {"activity_type": _TYPE.TRANSITION.stored, "distance": 0, "minutes": 0},
                {**ride, "normalized_power": 200},
            ),
        )

        result = service.activity_load(user.id, parent.id, db)

        assert result.load == pytest.approx(100.0 + 64.0)
        assert (result.intensity, result.method, result.threshold_metric, result.missing) == (None, None, None, ())

    def test_a_multisport_activity_whose_legs_have_no_load_has_none(self, db, user):
        parent, _legs = make_multisport(
            db, user.id, legs=({"activity_type": _TYPE.RIDE.stored, "distance": 0, "minutes": 0},)
        )

        assert service.activity_load(user.id, parent.id, db).load is None

    def test_a_multisport_activity_adds_the_estimated_loads_of_its_legs(self, db, user):
        _ftp(db, user.id)
        parent, _legs = make_multisport(
            db,
            user.id,
            legs=(
                {"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "normalized_power": 250},
                {"activity_type": _TYPE.RUN.stored, "distance": 10000, "minutes": 60},
            ),
        )

        result = service.activity_load(user.id, parent.id, db)

        assert result.load == pytest.approx(100.0 + constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE)
        assert (result.method, result.missing) == (None, ())

    def test_the_activity_of_another_user_is_not_found(self, db, user, other):
        activity = _ride(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            service.activity_load(user.id, activity.id, db)

    def test_a_missing_activity_is_not_found(self, db, user):
        with pytest.raises(core_exceptions.NotFoundError):
            service.activity_load(user.id, uuid.uuid4(), db)


class TestBorrowedThresholdHeartRate:
    """Activities of another sport or of a type without one, for an athlete whose threshold heart rate is recorded for
    running only."""

    @pytest.mark.parametrize("activity_type", [_TYPE.STRENGTH_TRAINING, _TYPE.HIKE])
    def test_the_route_and_the_series_measure_it_by_heart_rate(self, db, user, activity_type):
        _heart_rates(db, user.id, threshold_sport="run")
        activity = _activity(db, user.id, activity_type, distance=0)
        make_effort(db, activity, hr_min_bpm=170, normalized_graded_speed=None)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(100.0))
        assert _series(db, user.id, _DAY, _DAY)[0].load == result.load

    def test_a_transition_is_measured_and_added_to_its_multisport_activity(self, db, user):
        _heart_rates(db, user.id, threshold_sport="run")
        _ftp(db, user.id)
        parent, legs = make_multisport(
            db,
            user.id,
            legs=(
                {"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "normalized_power": 250},
                {"activity_type": _TYPE.TRANSITION.stored, "distance": 0, "minutes": 30, "average_hr": 170},
            ),
        )

        leg = service.activity_load(user.id, legs[1].id, db)

        assert (leg.method, leg.load) == (constants.TrainingLoadMethod.HEART_RATE, pytest.approx(50.0))
        assert service.activity_load(user.id, parent.id, db).load == pytest.approx(150.0)
        assert _series(db, user.id, _DAY, _DAY)[0].load == pytest.approx(150.0)

    def test_three_measured_activities_give_the_usual_load_of_their_type(self, db, user):
        _heart_rates(db, user.id, threshold_sport="run")
        for n in (1, 2, 3):
            _activity(db, user.id, _TYPE.YOGA, _DAY - timedelta(days=n), distance=0, average_hr=170)
        activity = _activity(db, user.id, _TYPE.YOGA, distance=0)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.USUAL, pytest.approx(100.0))

    def test_the_thresholds_of_another_user_are_not_borrowed(self, db, user, other):
        _heart_rates(db, other.id, threshold_sport="run")
        for metric, value in (("resting_hr", 50), ("max_hr", 190)):
            make_threshold(db, user.id, metric=metric, value=value)
        activity = _activity(db, user.id, _TYPE.YOGA, distance=0, average_hr=170)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert result.missing == (thresholds_constants.ThresholdMetric.THRESHOLD_HR,)


class TestEstimatedLoad:
    """Activities that no method can measure: the usual load of the sport, else an assumed one."""

    def _history(self, db, user_id, powers=(250, 200, 225), *, last: date = _DAY - timedelta(days=1)):
        """Stage one measured ride a day, ending on ``last``."""
        _ftp(db, user_id)
        for n, power in enumerate(powers):
            _ride(db, user_id, last - timedelta(days=n), power=power)

    def test_the_usual_load_is_the_median_hourly_load_of_the_sport_times_the_hours(self, db, user):
        self._history(db, user.id)
        activity = _ride(db, user.id, power=None, distance=0, total_timer_time=7200)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.USUAL
        assert result.load == pytest.approx(2 * 81.0)
        assert (result.intensity, result.threshold_metric, result.threshold_value, result.threshold_source) == (
            None,
            None,
            None,
            None,
        )

    def test_the_load_is_assumed_with_too_few_measured_activities(self, db, user):
        self._history(db, user.id, (250,) * (constants.USUAL_MIN_ACTIVITIES - 1))
        activity = _ride(db, user.id, power=None, distance=0)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert result.load == pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE)

    def test_a_type_outside_the_endurance_sports_is_assumed_lighter(self, db, user):
        activity = make_activity(db, user.id, activity_type=_TYPE.YOGA.stored, distance=0, total_timer_time=1800)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert result.load == pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_OTHER / 2)

    def test_another_sport_gives_no_usual_load(self, db, user):
        self._history(db, user.id)
        start = datetime(2025, 3, 10, 8, tzinfo=UTC)
        activity = make_activity(
            db, user.id, activity_type=_TYPE.RUN.stored, start_time=start, end_time=start + timedelta(hours=1)
        )

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.ASSUMED

    def test_types_without_a_sport_do_not_share_their_usual_load(self, db, user):
        for metric, value in (("resting_hr", 50), ("max_hr", 190), ("threshold_hr", 170)):
            make_threshold(db, user.id, metric=metric, value=value)
        start = datetime(2025, 3, 10, 8, tzinfo=UTC)
        for n in range(1, constants.USUAL_MIN_ACTIVITIES + 1):
            day = start - timedelta(days=n)
            make_activity(
                db,
                user.id,
                activity_type=_TYPE.TENNIS.stored,
                start_time=day,
                end_time=day + timedelta(hours=1),
                average_hr=170,
            )
        methods = {}
        for activity_type in (_TYPE.TENNIS, _TYPE.YOGA):
            activity = make_activity(
                db,
                user.id,
                activity_type=activity_type.stored,
                start_time=start,
                end_time=start + timedelta(hours=1),
            )
            methods[activity_type] = service.activity_load(user.id, activity.id, db).method

        assert methods == {
            _TYPE.TENNIS: constants.TrainingLoadMethod.USUAL,
            _TYPE.YOGA: constants.TrainingLoadMethod.ASSUMED,
        }

    def test_the_first_day_of_the_window_counts(self, db, user):
        oldest = _DAY - timedelta(days=constants.USUAL_WINDOW_DAYS)
        self._history(db, user.id, last=oldest + timedelta(days=2))
        activity = _ride(db, user.id, power=None, distance=0)

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.USUAL

    def test_a_measured_activity_before_the_window_does_not_count(self, db, user):
        oldest = _DAY - timedelta(days=constants.USUAL_WINDOW_DAYS)
        self._history(db, user.id, last=oldest + timedelta(days=1))
        activity = _ride(db, user.id, power=None, distance=0)

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.ASSUMED

    def test_the_activities_of_the_same_day_and_later_do_not_count(self, db, user):
        self._history(db, user.id, last=_DAY + timedelta(days=2))
        activity = _ride(db, user.id, hour=18, power=None, distance=0)

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.ASSUMED

    def test_an_estimated_load_never_feeds_the_usual_one(self, db, user):
        self._history(db, user.id, (250, 250), last=_DAY - timedelta(days=5))
        for n in range(1, 4):
            _ride(db, user.id, _DAY - timedelta(days=n), power=None, distance=0)
        activity = _ride(db, user.id, power=None, distance=0)

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.ASSUMED

    def test_an_estimated_load_still_names_the_thresholds_that_would_measure_it(self, db, user):
        activity = _ride(db, user.id, distance=0)

        result = service.activity_load(user.id, activity.id, db)

        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert result.missing == (thresholds_constants.ThresholdMetric.FTP,)

    def test_an_activity_without_active_time_has_no_load(self, db, user):
        activity = _ride(db, user.id, power=None, distance=0, total_timer_time=0)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.load, result.method) == (None, None)

    def test_an_activity_without_active_time_reads_no_history(self, db, user, monkeypatch):
        activity = _ride(db, user.id, power=None, distance=0, total_timer_time=0)

        def unread(*args, **kwargs):
            raise AssertionError("the history was read")

        monkeypatch.setattr(service, "_measure_each", unread)

        assert service.activity_load(user.id, activity.id, db).load is None

    def test_the_history_of_another_user_does_not_count(self, db, user, other):
        self._history(db, other.id)
        activity = _ride(db, user.id, power=None, distance=0)

        assert service.activity_load(user.id, activity.id, db).method is constants.TrainingLoadMethod.ASSUMED

    def test_a_sport_measured_by_heart_rate_first_is_so_in_the_series_and_in_the_usual_load(self, db, user):
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=270)
        _heart_rates(db, user.id)
        settings = schema.TrainingLoadSettingsUpdate(heart_rate_first_sports=[thresholds_constants.TrainingSport.RUN])
        crud.update_settings(user.id, settings, db, if_match="*")
        runs = []
        for n in (3, 2, 1):
            run = _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=n), distance=10000)
            # An hour at 170 bpm is a load of 100; its grade-adjusted 3 m/s against a 4:30 pace gives 66.
            make_effort(db, run, hr_min_bpm=170)
            runs.append(run)
        later = _activity(db, user.id, _TYPE.RUN, distance=0)

        measured = [service.activity_load(user.id, run.id, db) for run in runs]
        estimated = service.activity_load(user.id, later.id, db)
        series = _series(db, user.id, _DAY - timedelta(days=3), _DAY)

        assert [result.method for result in measured] == [constants.TrainingLoadMethod.HEART_RATE] * 3
        assert (estimated.method, estimated.load) == (constants.TrainingLoadMethod.USUAL, pytest.approx(100.0))
        assert [entry.load for entry in series] == [result.load for result in measured] + [estimated.load]

    # The last holds 70 % of the hour, a fifth of it above the bound: 56 % of the hour counts.
    @pytest.mark.parametrize("hr_seconds", [(1800.0, 1800.0), (0.0, 3600.0), (2016.0, 504.0)])
    def test_a_heart_rate_too_little_of_which_counts_leaves_the_load_to_the_estimate(self, db, user, hr_seconds):
        _heart_rates(db, user.id)
        # The summary's average of 150 bpm is under the bound and would give a load of 63.
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, average_hr=150)
        make_effort(
            db, activity, hr_min_bpm=198, hr_seconds=hr_seconds, recorded_seconds=3600.0, normalized_graded_speed=None
        )

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.ASSUMED, pytest.approx(50.0))
        assert result.missing == ()

    @pytest.mark.parametrize(
        ("average_hr", "method", "load"),
        [
            (198, constants.TrainingLoadMethod.HEART_RATE, 153.4856),
            (199, constants.TrainingLoadMethod.ASSUMED, 50.0),
        ],
    )
    def test_an_average_heart_rate_above_the_bound_leaves_the_load_to_the_estimate(
        self, db, user, average_hr, method, load
    ):
        _heart_rates(db, user.id)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, average_hr=average_hr)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load, result.missing) == (method, pytest.approx(load), ())

    def test_the_series_bounds_the_heart_rate_as_the_route_does(self, db, user):
        _heart_rates(db, user.id)
        runs = []
        # An hour recorded: all at 198 bpm, then 60 % of it, then a second less, the rest one bpm above the bound, then
        # 56 % with 14 % above the bound.
        for n, hr_seconds in enumerate(((3600.0, 0.0), (2160.0, 1440.0), (2159.0, 1441.0), (2016.0, 504.0))):
            run = _activity(db, user.id, _TYPE.RUN, _DAY + timedelta(days=n), distance=0, average_hr=150)
            make_effort(
                db, run, hr_min_bpm=198, hr_seconds=hr_seconds, recorded_seconds=3600.0, normalized_graded_speed=None
            )
            runs.append(run)

        alone = [service.activity_load(user.id, run.id, db).load for run in runs]
        series = _series(db, user.id, _DAY, _DAY + timedelta(days=3))

        assert alone == [pytest.approx(load) for load in (153.4856, 153.4856, 50.0, 50.0)]
        assert [entry.load for entry in series] == alone

    @pytest.mark.parametrize(
        ("bpm", "method", "load"),
        [
            (198, constants.TrainingLoadMethod.USUAL, 100.0),
            (199, constants.TrainingLoadMethod.ASSUMED, 50.0),
        ],
    )
    def test_a_heart_rate_that_does_not_count_feeds_no_usual_load(self, db, user, bpm, method, load):
        _heart_rates(db, user.id)
        for n, held in ((1, 170), (2, 170), (3, bpm)):
            run = _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=n), distance=0)
            make_effort(db, run, hr_min_bpm=held, normalized_graded_speed=None)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (method, pytest.approx(load))

    @pytest.mark.parametrize(
        ("activity_type", "data", "missing"),
        [
            (_TYPE.RIDE, {"normalized_power": 200, "distance": 0}, (thresholds_constants.ThresholdMetric.FTP,)),
            (_TYPE.LAP_SWIMMING, {"distance": 2000}, (thresholds_constants.ThresholdMetric.CSS,)),
            (_TYPE.ROWING, {"normalized_power": 200, "distance": 0}, ()),
        ],
    )
    def test_a_ride_a_swim_or_a_row_without_its_threshold_is_assumed_at_fifty_an_hour(
        self, db, user, activity_type, data, missing
    ):
        activity = _activity(db, user.id, activity_type, hours=1.5, **data)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.ASSUMED, pytest.approx(75.0))
        assert result.missing == missing

    @pytest.mark.parametrize(
        ("activity_type", "data", "threshold"),
        [
            (_TYPE.RIDE, {"normalized_power": 200, "distance": 0}, thresholds_constants.ThresholdMetric.FTP),
            (_TYPE.LAP_SWIMMING, {"distance": 2000}, thresholds_constants.ThresholdMetric.CSS),
        ],
    )
    def test_a_ride_or_a_swim_without_its_threshold_takes_the_usual_load_of_its_sport(
        self, db, user, activity_type, data, threshold
    ):
        _heart_rates(db, user.id)
        for n, average_hr in ((1, 170), (2, 150), (3, 170)):
            _activity(db, user.id, activity_type, _DAY - timedelta(days=n), distance=0, average_hr=average_hr)
        activity = _activity(db, user.id, activity_type, hours=1.5, **data)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == (constants.TrainingLoadMethod.USUAL, pytest.approx(150.0))
        assert result.missing == (threshold,)

    def test_a_type_without_a_sport_is_estimated_apart_in_the_series(self, db, user):
        _heart_rates(db, user.id)
        for n in (1, 2, 3):
            _activity(db, user.id, _TYPE.TENNIS, _DAY - timedelta(days=n), average_hr=170)
        _activity(db, user.id, _TYPE.TENNIS)
        _activity(db, user.id, _TYPE.YOGA)

        (entry,) = _series(db, user.id, _DAY, _DAY)

        assert entry.load == pytest.approx(100.0 + constants.ASSUMED_LOAD_PER_HOUR_OTHER)

    def test_a_leg_takes_the_usual_load_of_the_stand_alone_activities_of_its_sport(self, db, user):
        self._history(db, user.id)
        parent, legs = make_multisport(
            db,
            user.id,
            legs=(
                {"activity_type": _TYPE.RUN.stored, "distance": 0, "minutes": 30},
                {"activity_type": _TYPE.RIDE.stored, "distance": 0, "minutes": 90},
            ),
        )

        leg = service.activity_load(user.id, legs[1].id, db)

        assert (leg.method, leg.load) == (constants.TrainingLoadMethod.USUAL, pytest.approx(1.5 * 81.0))
        expected = 1.5 * 81.0 + constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE / 2
        assert service.activity_load(user.id, parent.id, db).load == pytest.approx(expected)
        assert _series(db, user.id, _DAY, _DAY)[0].load == pytest.approx(expected)

    def test_the_series_estimates_each_user_from_their_own_history(self, db, user, other):
        self._history(db, other.id)
        for owner in (user, other):
            _ride(db, owner.id, power=None, distance=0)

        loads = [_series(db, owner.id, _DAY, _DAY)[0].load for owner in (user, other)]

        assert loads == [pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE), pytest.approx(81.0)]

    def test_an_estimated_load_never_feeds_the_usual_one_in_the_series(self, db, user):
        self._history(db, user.id, (250, 250), last=_DAY - timedelta(days=10))
        # Estimates fed back would change a later one unless the ids fell in reverse day order: one chance in 5040.
        for n in range(7):
            _ride(db, user.id, _DAY - timedelta(days=n), power=None, distance=0)

        series = _series(db, user.id, _DAY - timedelta(days=6), _DAY)

        assert [entry.load for entry in series] == [pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE)] * 7

    def test_the_series_gives_every_activity_the_load_of_its_own_route(self, db, user):
        _ftp(db, user.id)
        powers = {0: None, 1: 250, 2: 180, 3: None, 4: 225, 5: 200, 6: None, 7: 240, 8: None}
        rides = {
            n: _ride(db, user.id, _DAY + timedelta(days=n), power=power, distance=0, total_timer_time=3600 + 600 * n)
            for n, power in reversed(powers.items())
        }

        series = _series(db, user.id, _DAY, _DAY + timedelta(days=8))

        alone = [service.activity_load(user.id, rides[n].id, db) for n in powers]
        assert [entry.load for entry in series] == [result.load for result in alone]
        method = constants.TrainingLoadMethod
        assert [alone[n].method for n in (0, 3, 6, 8)] == [method.ASSUMED, method.ASSUMED, method.USUAL, method.USUAL]


class TestRpeEstimate:
    """Activities that no method measures but that have a perceived exertion, on PostgreSQL."""

    #: Five runs rated 40 at 50 an hour and five rated 80 at 100 an hour: the line gives 100 at 80, the usual is 75.
    _LINE = ((40, 1800.0),) * 5 + ((80, 3600.0),) * 5

    def _rated(self, db, user_id, levels=_LINE, *, last: date = _DAY - timedelta(days=1), samples=True):
        """Stage one hour-long run a day, ending on ``last``, with a perceived exertion and seconds at 170 bpm.

        Without ``samples`` a run has an average heart rate instead: 170 bpm, or 150 when it held 170 for half an hour.
        """
        for n, (rpe, seconds_at_threshold) in enumerate(levels):
            day = last - timedelta(days=n)
            if samples:
                run = _activity(db, user_id, _TYPE.RUN, day, distance=0, workout_rpe=rpe)
                make_effort(db, run, hr_min_bpm=170, hr_seconds=(seconds_at_threshold,), normalized_graded_speed=None)
            else:
                average_hr = 170 if seconds_at_threshold == 3600.0 else 150
                _activity(db, user_id, _TYPE.RUN, day, distance=0, workout_rpe=rpe, average_hr=average_hr)

    def test_a_rated_activity_takes_the_load_of_its_perceived_exertion_in_the_route_and_the_series(self, db, user):
        _heart_rates(db, user.id)
        self._rated(db, user.id)
        activity = _activity(db, user.id, _TYPE.RUN, hours=1.5, distance=10000, workout_rpe=80)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == ("rpe", pytest.approx(150.0))
        assert (result.intensity, result.threshold_metric, result.threshold_value, result.threshold_source) == (
            None,
            None,
            None,
            None,
        )
        assert result.missing == (thresholds_constants.ThresholdMetric.THRESHOLD_PACE,)
        assert _series(db, user.id, _DAY, _DAY)[0].load == result.load

    @pytest.mark.parametrize(
        ("levels", "method"),
        [
            pytest.param(_LINE, "rpe", id="ten activities"),
            pytest.param(_LINE[:-1], "usual", id="nine activities"),
            pytest.param(((60, 3600.0),) * 10, "usual", id="a single level"),
            pytest.param(((40, 3600.0),) * 5 + ((80, 1800.0),) * 5, "usual", id="a falling line"),
        ],
    )
    def test_without_a_line_the_usual_load_applies(self, db, user, levels, method):
        _heart_rates(db, user.id)
        self._rated(db, user.id, levels)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, workout_rpe=80)

        assert service.activity_load(user.id, activity.id, db).method == method

    @pytest.mark.parametrize(("samples", "method"), [(True, "rpe"), (False, "usual")])
    def test_a_heart_rate_load_from_the_average_does_not_calibrate(self, db, user, samples, method):
        _heart_rates(db, user.id)
        self._rated(db, user.id, samples=samples)
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, workout_rpe=80)

        assert service.activity_load(user.id, activity.id, db).method == method

    def test_runs_measured_by_pace_calibrate_by_heart_rate_whatever_the_setting(self, db, user):
        _heart_rates(db, user.id)
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=270)
        runs = []
        for n, (rpe, seconds_at_threshold) in enumerate(self._LINE):
            run = _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=n + 1), distance=10000, workout_rpe=rpe)
            make_effort(db, run, hr_min_bpm=170, hr_seconds=(seconds_at_threshold,), normalized_graded_speed=3.0)
            runs.append(run)
        activity = _activity(db, user.id, _TYPE.RUN, hours=1.5, distance=0, workout_rpe=80)

        pace_methods = {service.activity_load(user.id, run.id, db).method for run in runs}
        by_pace = service.activity_load(user.id, activity.id, db)
        first = schema.TrainingLoadSettingsUpdate(heart_rate_first_sports=[thresholds_constants.TrainingSport.RUN])
        crud.update_settings(user.id, first, db, if_match="*")
        heart_rate_methods = {service.activity_load(user.id, run.id, db).method for run in runs}
        by_heart_rate = service.activity_load(user.id, activity.id, db)

        assert (pace_methods, heart_rate_methods) == ({"pace"}, {"heart_rate"})
        assert (by_pace.method, by_pace.load) == ("rpe", pytest.approx(150.0))
        assert by_heart_rate == by_pace

    @pytest.mark.parametrize(
        ("hr_seconds", "method"),
        [((3600.0, 0.0), "rpe"), ((1800.0, 1800.0), "usual"), ((2016.0, 504.0), "usual")],
    )
    def test_a_heart_rate_too_little_of_which_counts_does_not_calibrate(self, db, user, hr_seconds, method):
        _heart_rates(db, user.id)
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
        self._rated(db, user.id, self._LINE[:-1])
        # The tenth rated run is measured by its pace, so only the calibration reads its heart rate.
        tenth = _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=10), workout_rpe=80)
        make_effort(
            db, tenth, hr_min_bpm=198, hr_seconds=hr_seconds, recorded_seconds=3600.0, normalized_graded_speed=3.0
        )
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, workout_rpe=80)

        assert service.activity_load(user.id, tenth.id, db).method == "pace"
        assert service.activity_load(user.id, activity.id, db).method == method

    @pytest.mark.parametrize(("days_after", "method"), [(-1, "rpe"), (0, "usual"), (2, "usual")])
    def test_the_activities_of_the_same_day_and_later_do_not_calibrate(self, db, user, days_after, method):
        _heart_rates(db, user.id)
        self._rated(db, user.id, last=_DAY + timedelta(days=days_after))
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, workout_rpe=80)

        assert service.activity_load(user.id, activity.id, db).method == method

    @pytest.mark.parametrize(("oldest", "method"), [(constants.USUAL_WINDOW_DAYS, "rpe"), (181, "assumed")])
    def test_only_the_window_calibrates(self, db, user, oldest, method):
        _heart_rates(db, user.id)
        self._rated(db, user.id, last=_DAY - timedelta(days=oldest - 9))
        # Yoga has no usual load of its own, so the oldest run decides between the line and the assumed load.
        activity = _activity(db, user.id, _TYPE.YOGA, workout_rpe=80)

        assert service.activity_load(user.id, activity.id, db).method == method

    def test_an_estimated_load_feeds_neither_the_line_nor_the_usual_load(self, db, user):
        _heart_rates(db, user.id)
        # Measured runs out of the window of the activity, in that of ten rated runs without data in between.
        self._rated(db, user.id, last=_DAY - timedelta(days=181))
        estimated = [
            _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=100 + n), distance=0, workout_rpe=rpe)
            for n, (rpe, _) in enumerate(self._LINE)
        ]
        activity = _activity(db, user.id, _TYPE.RUN, distance=0, workout_rpe=80)

        methods = {service.activity_load(user.id, run.id, db).method for run in estimated}
        result = service.activity_load(user.id, activity.id, db)

        assert methods == {"rpe"}
        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert _series(db, user.id, _DAY, _DAY)[0].load == pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE)

    def test_a_type_without_a_sport_is_estimated_from_the_runs(self, db, user):
        _heart_rates(db, user.id)
        self._rated(db, user.id)
        activity = _activity(db, user.id, _TYPE.STRENGTH_TRAINING, distance=0, workout_rpe=80)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.method, result.load) == ("rpe", pytest.approx(100.0))

    def test_a_leg_is_estimated_from_its_perceived_exertion(self, db, user):
        _heart_rates(db, user.id)
        self._rated(db, user.id)
        parent, legs = make_multisport(
            db,
            user.id,
            start=datetime(2025, 3, 10, 8, tzinfo=UTC),
            legs=(
                {"activity_type": _TYPE.RUN.stored, "distance": 0, "minutes": 30, "workout_rpe": 80},
                {"activity_type": _TYPE.RIDE.stored, "distance": 0, "minutes": 60},
            ),
        )

        leg = service.activity_load(user.id, legs[0].id, db)

        assert (leg.method, leg.load) == ("rpe", pytest.approx(50.0))
        expected = 50.0 + constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE
        assert service.activity_load(user.id, parent.id, db).load == pytest.approx(expected)
        assert _series(db, user.id, _DAY, _DAY)[0].load == pytest.approx(expected)

    def test_the_activities_of_another_user_do_not_calibrate(self, db, user, other):
        for owner in (user, other):
            _heart_rates(db, owner.id)
        self._rated(db, other.id)
        mine, theirs = (_activity(db, owner.id, _TYPE.YOGA, workout_rpe=80) for owner in (user, other))
        pairs = ((user, mine), (other, theirs))

        methods = [service.activity_load(owner.id, activity.id, db).method for owner, activity in pairs]

        assert methods == ["assumed", "rpe"]


class TestLoadSeries:
    def test_the_default_window_is_ninety_days_ending_on_the_users_local_today(self, db, user):
        today = users_integration.local_today(user.id, db)

        series = service.load_series(user.id, core_date_range.DateRange(), db).days

        assert (len(series), series[0].date, series[-1].date) == (90, today - timedelta(days=89), today)

    def test_a_start_alone_runs_to_today(self, db, user):
        today = users_integration.local_today(user.id, db)

        series = service.load_series(user.id, core_date_range.DateRange(start_date=today - timedelta(days=4)), db).days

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

    @pytest.mark.parametrize("stored", [True, False])
    def test_without_any_load_only_the_load_of_the_week_is_known(self, db, user, stored):
        if stored:
            recompute_loads(db, user.id)
        end = users_integration.local_today(user.id, db)
        start = end - timedelta(days=constants.MAX_WINDOW_DAYS - 1)

        series = service.load_series(user.id, core_date_range.DateRange(start, end), db)

        assert series.week == contracts.WeekLoad(0, None, ())
        assert series.trend == contracts.LoadTrend(None, None)

    def test_the_week_adds_up_every_sport(self, db, user):
        _ftp(db, user.id)
        for days_ago in (0, 1, 8):
            _ride(db, user.id, _DAY - timedelta(days=days_ago))
        _activity(db, user.id, _TYPE.RUN, _DAY - timedelta(days=3))
        _activity(db, user.id, _TYPE.YOGA, _DAY - timedelta(days=7))
        recompute_loads(db, user.id)

        week = service.load_series(user.id, core_date_range.DateRange(_DAY, _DAY), db).week

        # A ride at FTP, and an hour of running and of yoga at their assumed loads.
        assert week.load == pytest.approx(100 + 50 + 20)

    # At any instant, one of these zones is on another date than UTC.
    @pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago"])
    def test_the_week_ends_before_the_users_local_today(self, db, zone):
        athlete = make_user(db, timezone=zone)
        today = users_integration.local_today(athlete.id, db)
        recompute_loads(db, athlete.id)
        crud.replace_days(athlete.id, {today: 30.0, today - timedelta(days=7): 70.0}, {}, db)
        db.commit()

        assert service.load_series(athlete.id, core_date_range.DateRange(), db).week.load == 70.0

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
        assert _by_type(entry) == [(_TYPE.RIDE, pytest.approx(100.0))]

    def test_each_leg_of_a_multisport_activity_is_under_its_own_type_and_day(self, db, user):
        _ftp(db, user.id)
        make_multisport(
            db,
            user.id,
            start=datetime(2025, 3, 10, 21, 45, tzinfo=UTC),
            legs=(
                {"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 90, "normalized_power": 250},
                {"activity_type": _TYPE.TRANSITION.stored, "distance": 0, "minutes": 60},
                {"activity_type": _TYPE.RUN.stored, "distance": 10000, "minutes": 60},
            ),
        )

        first, second = _series(db, user.id, _DAY, _DAY + timedelta(days=1))

        assert _by_type(first) == [
            (_TYPE.RIDE, pytest.approx(150.0)),
            (_TYPE.TRANSITION, pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_OTHER)),
        ]
        # The run starts at 00:15, on the day after the multisport activity.
        assert _by_type(second) == [(_TYPE.RUN, pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE))]


class TestHiddenActivities:
    """An activity its owner hid from everyone adds no load, and keeps the load shown on its own page."""

    def _set_hidden(self, db, activity, hidden: bool):
        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == activity.id).values(is_hidden=hidden)
        )

    def test_it_adds_nothing_to_its_day(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id)
        _ride(db, user.id, hour=12, is_hidden=True)
        _activity(db, user.id, _TYPE.RUN, is_hidden=True)

        [day] = _series(db, user.id, _DAY, _DAY)

        assert day.load == pytest.approx(100.0)
        assert _by_type(day) == [(_TYPE.RIDE, pytest.approx(100.0))]

    def test_it_does_not_shape_the_estimate_of_another_activity(self, db, user):
        _ftp(db, user.id)
        for n in range(constants.USUAL_MIN_ACTIVITIES):
            _ride(db, user.id, _DAY - timedelta(days=n + 1), power=250, is_hidden=True)
        activity = _ride(db, user.id, power=None, distance=0)

        result = service.activity_load(user.id, activity.id, db)
        [day] = _series(db, user.id, _DAY, _DAY)

        assert result.method is constants.TrainingLoadMethod.ASSUMED
        assert day.load == pytest.approx(result.load)

    def test_its_own_page_still_shows_its_load(self, db, user):
        _ftp(db, user.id)
        activity = _ride(db, user.id, is_hidden=True)

        result = service.activity_load(user.id, activity.id, db)

        assert (result.load, result.method) == (pytest.approx(100.0), constants.TrainingLoadMethod.POWER)

    def test_the_page_of_a_hidden_multisport_activity_still_shows_the_sum_of_its_legs(self, db, user):
        _ftp(db, user.id)
        parent, _ = make_multisport(
            db,
            user.id,
            start=datetime(_DAY.year, _DAY.month, _DAY.day, 8, tzinfo=UTC),
            legs=[{"activity_type": _TYPE.RIDE.stored, "distance": 40000, "minutes": 60, "normalized_power": 250}],
            is_hidden=True,
        )

        result = service.activity_load(user.id, parent.id, db)

        assert result.load == pytest.approx(100.0)

    def test_hiding_and_showing_it_again_gives_the_days_it_had(self, db, user):
        _ftp(db, user.id)
        _ride(db, user.id, _DAY - timedelta(days=1), power=200)
        activity = _ride(db, user.id)
        before = _series(db, user.id, _DAY - timedelta(days=1), _DAY)

        self._set_hidden(db, activity, True)
        hidden = _series(db, user.id, _DAY - timedelta(days=1), _DAY)
        self._set_hidden(db, activity, False)
        shown = _series(db, user.id, _DAY - timedelta(days=1), _DAY)

        assert [day.load for day in hidden] == [pytest.approx(64.0), 0.0]
        assert shown == before
