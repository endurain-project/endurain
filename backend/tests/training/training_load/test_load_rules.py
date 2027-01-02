"""The rules that pick an activity's training load method, from in-memory inputs, efforts and thresholds."""

import dataclasses
import uuid
from datetime import date, timedelta

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_load.constants as constants
import modules.training.training_load.contracts as contracts
import modules.training.training_load.service as service
import modules.training.training_thresholds.constants as thresholds_constants
import modules.training.training_thresholds.contracts as thresholds_contracts
import modules.training.training_thresholds.schema as thresholds_schema

_METRIC = thresholds_constants.ThresholdMetric
_METHOD = constants.TrainingLoadMethod
_TYPE = activity_constants.ActivityType
_SPORT = thresholds_constants.TrainingSport
_DAY = date(2025, 3, 10)
_USER = uuid.uuid4()
_K = constants.HRSS_K_MALE


def _row(metric: _METRIC, value: int, sport: _SPORT | None = None, effective_from: date = date(2024, 1, 1)):
    return thresholds_schema.TrainingThresholdRead(
        id=uuid.uuid4(),
        user_id=_USER,
        metric=metric,
        sport=sport,
        value=value,
        effective_from=effective_from,
        source=thresholds_constants.ThresholdSource.ENTERED,
    )


def _detected(value: int, sport: _SPORT, effective_from: date) -> thresholds_contracts.DetectedThreshold:
    return thresholds_contracts.DetectedThreshold(
        metric=_METRIC.THRESHOLD_HR, sport=sport, value=value, effective_from=effective_from, activity_id=uuid.uuid4()
    )


def _timeline(*rows, birthdate: date | None = None) -> thresholds_contracts.ThresholdTimeline:
    return thresholds_contracts.ThresholdTimeline(recorded=tuple(rows), birthdate=birthdate, resting_nights=())


def _inputs(
    activity_type: _TYPE = _TYPE.RUN,
    *,
    seconds: float | None = 3600.0,
    distance: int = 0,
    normalized_power: int | None = None,
    average_hr: int | None = None,
    day: date = _DAY,
    workout_rpe: int | None = None,
) -> activity_contracts.TrainingLoadInputs:
    return activity_contracts.TrainingLoadInputs(
        id=uuid.uuid4(),
        activity_type=activity_type,
        local_date=day,
        active_seconds=seconds,
        distance=distance,
        normalized_power=normalized_power,
        average_hr=average_hr,
        workout_rpe=workout_rpe,
    )


def _effort(
    *,
    hr_min_bpm=None,
    hr_seconds=None,
    recorded_seconds=None,
    normalized_graded_speed=None,
    moving_seconds=None,
    hr_rejected=False,
):
    """Return an effort, whose recorded time is the one of its histogram and moving time an hour when not given."""
    if recorded_seconds is None and hr_seconds is not None:
        recorded_seconds = sum(hr_seconds)
    if moving_seconds is None and normalized_graded_speed is not None:
        moving_seconds = 3600.0
    return activity_streams_contracts.TrainingEffort(
        hr_min_bpm=hr_min_bpm,
        hr_seconds=hr_seconds,
        normalized_graded_speed=normalized_graded_speed,
        moving_seconds=moving_seconds,
        recorded_seconds=recorded_seconds,
        hr_rejected=hr_rejected,
    )


#: Rest 50, max 190 and threshold 170 bpm: an hour at 170 bpm is a load of 100.
_HR_ROWS = (_row(_METRIC.RESTING_HR, 50), _row(_METRIC.MAX_HR, 190), _row(_METRIC.THRESHOLD_HR, 170))
_HOUR_AT_170 = _effort(hr_min_bpm=170, hr_seconds=(3600.0,))
#: An hour recorded, 40 minutes of it with a heart rate, all at 170 bpm.
_HOUR_WITH_A_GAP = _effort(hr_min_bpm=170, hr_seconds=(2400.0,), recorded_seconds=3600.0)
#: An hour and a half recorded, 4000 s of it with a heart rate, all at 170 bpm.
_NINETY_MINUTES_WITH_A_GAP = _effort(hr_min_bpm=170, hr_seconds=(4000.0,), recorded_seconds=5400.0)
#: An effort of a version that did not keep the recorded time.
_WITHOUT_RECORDED_TIME = dataclasses.replace(_HOUR_AT_170, recorded_seconds=None)


class TestPriority:
    def test_power_is_used_first(self):
        timeline = _timeline(
            _row(_METRIC.FTP, 250, _SPORT.RUN), _row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN), *_HR_ROWS
        )
        inputs = _inputs(distance=15000, normalized_power=250, average_hr=170)

        result = service._load_of(inputs, _HOUR_AT_170, timeline, _K, ())

        assert result.method is _METHOD.POWER
        assert result.load == pytest.approx(100.0)
        assert result.intensity == pytest.approx(1.0)
        assert (result.threshold_metric, result.threshold_value) == (_METRIC.FTP, 250.0)
        assert result.threshold_source is thresholds_constants.ThresholdSource.ENTERED
        assert result.missing == ()

    def test_pace_is_used_when_there_is_no_ftp(self):
        timeline = _timeline(_row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN), *_HR_ROWS)
        inputs = _inputs(distance=15000, normalized_power=250, average_hr=170)

        result = service._load_of(inputs, _HOUR_AT_170, timeline, _K, ())

        assert result.method is _METHOD.PACE
        assert (result.threshold_metric, result.threshold_value) == (_METRIC.THRESHOLD_PACE, 240.0)
        assert result.missing == ()

    def test_heart_rate_is_used_when_nothing_else_applies(self):
        inputs = _inputs(distance=15000, normalized_power=250, average_hr=170)

        result = service._load_of(inputs, _HOUR_AT_170, _timeline(*_HR_ROWS), _K, ())

        assert result.method is _METHOD.HEART_RATE
        assert result.load == pytest.approx(100.0)
        assert result.intensity is None
        assert (result.threshold_metric, result.threshold_value) == (_METRIC.THRESHOLD_HR, 170.0)
        assert result.missing == ()

    def test_a_sport_specific_ftp_beats_an_all_sports_one(self):
        timeline = _timeline(
            _row(_METRIC.FTP, 500), _row(_METRIC.FTP, 250, _SPORT.BIKE), _row(_METRIC.FTP, 100, _SPORT.RUN)
        )
        inputs = _inputs(_TYPE.RIDE, normalized_power=250)

        result = service._load_of(inputs, None, timeline, _K, ())

        assert (result.threshold_value, result.load) == (250.0, pytest.approx(100.0))

    def test_a_sport_specific_threshold_heart_rate_beats_an_all_sports_one(self):
        rows = (_row(_METRIC.RESTING_HR, 50), _row(_METRIC.MAX_HR, 190), _row(_METRIC.THRESHOLD_HR, 150))
        timeline = _timeline(*rows, _row(_METRIC.THRESHOLD_HR, 170, _SPORT.RUN))

        result = service._load_of(_inputs(), _HOUR_AT_170, timeline, _K, ())

        assert (result.threshold_value, result.load) == (170.0, pytest.approx(100.0))

    def test_the_threshold_in_force_on_the_activity_date_is_used(self):
        timeline = _timeline(
            _row(_METRIC.FTP, 200, _SPORT.BIKE, date(2025, 1, 1)), _row(_METRIC.FTP, 250, _SPORT.BIKE, date(2025, 6, 1))
        )

        result = service._load_of(_inputs(_TYPE.RIDE, normalized_power=200), None, timeline, _K, ())

        assert result.threshold_value == 200.0


class TestHeartRateFirst:
    _INPUTS = _inputs(distance=10000, normalized_power=250)
    _ROWS = (*_HR_ROWS, _row(_METRIC.THRESHOLD_PACE, 270, _SPORT.RUN), _row(_METRIC.FTP, 250, _SPORT.RUN))

    def test_a_sport_set_to_heart_rate_first_uses_it_before_power_and_pace(self):
        result = service._load_of(self._INPUTS, _HOUR_AT_170, _timeline(*self._ROWS), _K, [_SPORT.RUN])

        assert result.method is _METHOD.HEART_RATE

    def test_an_average_heart_rate_alone_comes_before_power_and_pace_too(self):
        inputs = _inputs(distance=10000, normalized_power=250, average_hr=170)

        result = service._load_of(inputs, None, _timeline(*self._ROWS), _K, [_SPORT.RUN])

        assert result.method is _METHOD.HEART_RATE

    def test_a_sport_set_to_heart_rate_first_is_measured_over_the_recorded_time(self):
        result = service._load_of(self._INPUTS, _HOUR_WITH_A_GAP, _timeline(*self._ROWS), _K, [_SPORT.RUN])

        assert (result.method, result.load) == (_METHOD.HEART_RATE, pytest.approx(100.0))

    def test_another_sport_keeps_the_default_order(self):
        result = service._load_of(self._INPUTS, _HOUR_AT_170, _timeline(*self._ROWS), _K, [_SPORT.BIKE])

        assert result.method is _METHOD.POWER

    def test_without_a_heart_rate_the_default_order_follows(self):
        result = service._load_of(self._INPUTS, None, _timeline(*self._ROWS[-2:]), _K, [_SPORT.RUN])

        assert result.method is _METHOD.POWER

    def test_without_the_heart_rate_thresholds_the_default_order_follows(self):
        result = service._load_of(self._INPUTS, _HOUR_AT_170, _timeline(*self._ROWS[-2:]), _K, [_SPORT.RUN])

        assert result.method is _METHOD.POWER

    def test_without_any_threshold_the_heart_rate_ones_are_missing_first(self):
        result = service._load_of(_inputs(distance=10000), _HOUR_AT_170, _timeline(), _K, [_SPORT.RUN])

        assert result.missing == (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR, _METRIC.THRESHOLD_PACE)

    def test_a_ride_set_to_heart_rate_first_uses_it_before_power(self):
        inputs = _inputs(_TYPE.RIDE, distance=30000, normalized_power=250)
        timeline = _timeline(_row(_METRIC.FTP, 250, _SPORT.BIKE), *_HR_ROWS)

        default = service._load_of(inputs, _HOUR_AT_170, timeline, _K, ())
        chosen = service._load_of(inputs, _HOUR_AT_170, timeline, _K, [_SPORT.BIKE])

        assert (default.method, chosen.method) == (_METHOD.POWER, _METHOD.HEART_RATE)

    def test_a_swim_set_to_heart_rate_first_uses_it_before_css(self):
        inputs = _inputs(_TYPE.OPEN_WATER_SWIMMING, distance=3600)
        timeline = _timeline(_row(_METRIC.CSS, 100, _SPORT.SWIM), *_HR_ROWS)

        default = service._load_of(inputs, _HOUR_AT_170, timeline, _K, ())
        chosen = service._load_of(inputs, _HOUR_AT_170, timeline, _K, [_SPORT.SWIM])

        assert (default.method, chosen.method) == (_METHOD.SWIM, _METHOD.HEART_RATE)

    def test_a_type_without_a_sport_is_measured_as_without_the_setting_when_every_sport_is_chosen(self):
        inputs = _inputs(_TYPE.STRENGTH_TRAINING, distance=1000, normalized_power=250, average_hr=170)
        timeline = _timeline(
            _row(_METRIC.FTP, 250, _SPORT.BIKE), _row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN), *_HR_ROWS
        )

        chosen = service._load_of(inputs, None, timeline, _K, list(_SPORT))

        assert chosen == service._load_of(inputs, None, timeline, _K, ())
        assert service._load_of(inputs, None, _timeline(), _K, list(_SPORT)).missing == (
            _METRIC.THRESHOLD_HR,
            _METRIC.RESTING_HR,
            _METRIC.MAX_HR,
        )

    def test_heart_rate_thresholds_that_cannot_be_used_fall_back_to_the_next_method(self):
        rows = (_row(_METRIC.RESTING_HR, 100), _row(_METRIC.MAX_HR, 190), _row(_METRIC.THRESHOLD_HR, 90))
        timeline = _timeline(*rows, _row(_METRIC.THRESHOLD_PACE, 270, _SPORT.RUN))

        result = service._load_of(_inputs(distance=10000, average_hr=150), None, timeline, _K, [_SPORT.RUN])

        assert (result.method, result.threshold_metric, result.missing) == (_METHOD.PACE, _METRIC.THRESHOLD_PACE, ())


class TestSwim:
    def test_a_swim_is_measured_against_css(self):
        timeline = _timeline(_row(_METRIC.CSS, 100, _SPORT.SWIM))

        result = service._load_of(_inputs(_TYPE.OPEN_WATER_SWIMMING, distance=3600), None, timeline, _K, ())

        assert result.method is _METHOD.SWIM
        assert result.load == pytest.approx(100.0)
        assert result.intensity == pytest.approx(1.0)
        assert (result.threshold_metric, result.threshold_value) == (_METRIC.CSS, 100.0)

    def test_css_is_not_used_for_another_sport(self):
        timeline = _timeline(_row(_METRIC.CSS, 100, _SPORT.SWIM))

        result = service._load_of(_inputs(_TYPE.RUN, distance=3600), None, timeline, _K, ())

        assert (result.load, result.method, result.missing) == (None, None, (_METRIC.THRESHOLD_PACE,))

    def test_a_swim_has_no_pace_load(self):
        timeline = _timeline(_row(_METRIC.THRESHOLD_PACE, 240, _SPORT.SWIM))

        result = service._load_of(_inputs(_TYPE.OPEN_WATER_SWIMMING, distance=3600), None, timeline, _K, ())

        assert (result.load, result.method, result.missing) == (None, None, (_METRIC.CSS,))


class TestPaceSpeed:
    _TIMELINE = _timeline(_row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN))
    _AT_THRESHOLD = 1000 / 240

    def test_the_normalized_graded_speed_is_used_for_a_run(self):
        result = service._load_of(
            _inputs(_TYPE.RUN, distance=1000),
            _effort(normalized_graded_speed=self._AT_THRESHOLD),
            self._TIMELINE,
            _K,
            (),
        )

        assert (result.method, result.load) == (_METHOD.PACE, pytest.approx(100.0))

    @pytest.mark.parametrize(("moving", "load"), [(1800.0, 50.0), (5400.0, 150.0)])
    def test_the_load_lasts_the_moving_time_of_the_speed_not_the_timer_time(self, moving, load):
        effort = _effort(normalized_graded_speed=self._AT_THRESHOLD, moving_seconds=moving)

        result = service._load_of(_inputs(_TYPE.RUN, distance=1000), effort, self._TIMELINE, _K, ())

        assert (result.method, result.intensity, result.load) == (_METHOD.PACE, pytest.approx(1.0), pytest.approx(load))

    def test_a_run_without_a_normalized_graded_speed_uses_distance_over_time(self):
        for effort in (None, _effort(hr_min_bpm=100, hr_seconds=(1.0,))):
            result = service._load_of(_inputs(distance=10800), effort, self._TIMELINE, _K, ())

            assert result.intensity == pytest.approx(3.0 / self._AT_THRESHOLD)

    def test_an_effort_without_a_heart_rate_reading_gives_the_same_load_as_none(self):
        inputs = _inputs(distance=10800, average_hr=170)
        timeline = _timeline(*_HR_ROWS)

        assert service._load_of(inputs, _effort(), timeline, _K, ()) == service._load_of(inputs, None, timeline, _K, ())

    def test_a_rejected_heart_rate_does_not_give_the_load_of_an_effort_without_one(self):
        inputs = _inputs(distance=10800, average_hr=170)
        timeline = _timeline(*_HR_ROWS)

        rejected = service._load_of(inputs, _effort(hr_rejected=True), timeline, _K, ())

        assert rejected != service._load_of(inputs, None, timeline, _K, ())
        assert rejected.method is None

    def test_pace_needs_a_speed(self):
        result = service._load_of(_inputs(distance=0), None, self._TIMELINE, _K, ())

        assert (result.load, result.method, result.missing) == (None, None, ())

    def test_a_normalized_graded_speed_gives_a_speed_even_without_distance(self):
        result = service._load_of(
            _inputs(distance=0), _effort(normalized_graded_speed=self._AT_THRESHOLD), self._TIMELINE, _K, ()
        )

        assert result.method is _METHOD.PACE


class TestHeartRate:
    def test_the_histogram_beats_the_average(self):
        low_average = _inputs(average_hr=100)

        result = service._load_of(low_average, _HOUR_AT_170, _timeline(*_HR_ROWS), _K, ())

        assert result.load == pytest.approx(100.0)

    def test_the_histogram_is_counted_over_the_recorded_time_of_the_effort(self):
        result = service._load_of(_inputs(average_hr=100), _HOUR_WITH_A_GAP, _timeline(*_HR_ROWS), _K, ())

        assert (result.method, result.load) == (_METHOD.HEART_RATE, pytest.approx(100.0))

    def test_a_recorded_time_longer_than_the_active_time_counts_in_full(self):
        inputs = _inputs(seconds=3600.0)

        result = service._load_of(inputs, _NINETY_MINUTES_WITH_A_GAP, _timeline(*_HR_ROWS), _K, ())

        assert (result.method, result.load) == (_METHOD.HEART_RATE, pytest.approx(150.0))

    def test_the_average_is_used_when_the_histogram_has_no_recorded_time(self):
        inputs = _inputs(average_hr=150)
        timeline = _timeline(*_HR_ROWS)

        result = service._load_of(inputs, _WITHOUT_RECORDED_TIME, timeline, _K, ())

        assert result.method is _METHOD.HEART_RATE
        assert result.load is not None and result.load < 100.0
        assert result == service._load_of(inputs, None, timeline, _K, ())

    def test_the_average_is_used_without_a_histogram(self):
        result = service._load_of(_inputs(average_hr=170), None, _timeline(*_HR_ROWS), _K, ())

        assert result.load == pytest.approx(100.0)

    def test_the_average_is_used_when_the_samples_hold_no_heart_rate_reading(self):
        result = service._load_of(
            _inputs(average_hr=170), _effort(normalized_graded_speed=3.0), _timeline(*_HR_ROWS), _K, ()
        )

        assert (result.method, result.load) == (_METHOD.HEART_RATE, pytest.approx(100.0))

    def test_a_histogram_alone_is_enough(self):
        result = service._load_of(_inputs(seconds=None), _HOUR_AT_170, _timeline(*_HR_ROWS), _K, ())

        assert result.load == pytest.approx(100.0)

    def test_the_exponent_follows_the_sex(self):
        timeline = _timeline(*_HR_ROWS)
        inputs = _inputs(average_hr=150)

        male = service._load_of(inputs, None, timeline, constants.HRSS_K_MALE, ())
        female = service._load_of(inputs, None, timeline, constants.HRSS_K_FEMALE, ())

        assert male.load != pytest.approx(female.load)

    def test_the_estimated_max_heart_rate_is_used_without_an_entered_one(self):
        timeline = _timeline(_row(_METRIC.RESTING_HR, 50), _row(_METRIC.THRESHOLD_HR, 170), birthdate=date(1995, 3, 10))

        result = service._load_of(_inputs(average_hr=150), None, timeline, _K, ())

        assert result.load is not None
        assert result.missing == ()

    def test_thresholds_that_resolve_but_cannot_be_used_are_not_missing(self):
        rows = (_row(_METRIC.RESTING_HR, 100), _row(_METRIC.MAX_HR, 190), _row(_METRIC.THRESHOLD_HR, 90))

        result = service._load_of(_inputs(average_hr=150), None, _timeline(*rows), _K, ())

        assert (result.load, result.method, result.threshold_metric, result.missing) == (None, None, None, ())

    def test_a_max_heart_rate_below_the_resting_one_is_not_missing(self):
        rows = (_row(_METRIC.RESTING_HR, 100), _row(_METRIC.MAX_HR, 90), _row(_METRIC.THRESHOLD_HR, 150))

        result = service._load_of(_inputs(average_hr=150), None, _timeline(*rows), _K, ())

        assert (result.load, result.missing) == (None, ())


class TestRejectedHeartRate:
    """A heart rate the cleaning refused counts as absent: its average is never used either."""

    _REJECTED = _effort(hr_rejected=True)

    def test_the_average_does_not_measure_it(self):
        result = service._load_of(_inputs(average_hr=170), self._REJECTED, _timeline(*_HR_ROWS), _K, ())

        assert (result.load, result.method, result.threshold_metric, result.missing) == (None, None, None, ())

    def test_a_run_with_a_threshold_pace_is_measured_by_pace_even_when_set_to_heart_rate_first(self):
        inputs = _inputs(distance=10000, average_hr=170)
        timeline = _timeline(_row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN), *_HR_ROWS)

        default = service._load_of(inputs, self._REJECTED, timeline, _K, ())
        chosen = service._load_of(inputs, self._REJECTED, timeline, _K, [_SPORT.RUN])

        assert (default.method, chosen.method) == (_METHOD.PACE, _METHOD.PACE)
        assert chosen == default

    def test_a_ride_with_an_ftp_is_measured_by_power_even_when_set_to_heart_rate_first(self):
        inputs = _inputs(_TYPE.RIDE, distance=30000, normalized_power=250, average_hr=170)
        timeline = _timeline(_row(_METRIC.FTP, 250, _SPORT.BIKE), *_HR_ROWS)

        default = service._load_of(inputs, self._REJECTED, timeline, _K, ())
        chosen = service._load_of(inputs, self._REJECTED, timeline, _K, [_SPORT.BIKE])

        assert (default.method, chosen.method) == (_METHOD.POWER, _METHOD.POWER)
        assert chosen.load == pytest.approx(100.0)

    def test_a_swim_set_to_heart_rate_first_is_measured_against_css(self):
        inputs = _inputs(_TYPE.OPEN_WATER_SWIMMING, distance=3600, average_hr=170)
        timeline = _timeline(_row(_METRIC.CSS, 100, _SPORT.SWIM), *_HR_ROWS)

        result = service._load_of(inputs, self._REJECTED, timeline, _K, [_SPORT.SWIM])

        assert result.method is _METHOD.SWIM

    def test_with_nothing_else_measurable_the_load_is_estimated(self):
        inputs = _inputs(average_hr=170)

        result = service._with_estimate(
            inputs, service._load_of(inputs, self._REJECTED, _timeline(*_HR_ROWS), _K, ()), service._History()
        )

        assert result.method is _METHOD.ASSUMED
        assert result.load == pytest.approx(constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE)

    def test_the_heart_rate_thresholds_are_not_missing(self):
        inputs = _inputs(distance=10000, average_hr=170)

        default = service._load_of(inputs, self._REJECTED, _timeline(), _K, ())
        chosen = service._load_of(inputs, self._REJECTED, _timeline(), _K, [_SPORT.RUN])

        assert (default.missing, chosen.missing) == ((_METRIC.THRESHOLD_PACE,), (_METRIC.THRESHOLD_PACE,))

    def test_it_lends_nothing_to_the_calibration(self):
        inputs = _inputs(average_hr=170, workout_rpe=50)

        assert service._rated(inputs, self._REJECTED, _timeline(*_HR_ROWS), _K) is None


class TestBorrowedThresholdHeartRate:
    """An activity without a threshold heart rate of its sport or for all sports borrows the highest of the sports."""

    _REST, _MAX, _ALL_SPORTS = _HR_ROWS
    _OF_RUNNING = _row(_METRIC.THRESHOLD_HR, 170, _SPORT.RUN)

    @pytest.mark.parametrize(
        ("average_hr", "effort"),
        [pytest.param(None, _HOUR_AT_170, id="histogram"), pytest.param(170, None, id="average")],
    )
    def test_the_detected_value_of_a_sport_measures_it_aged_to_its_day(self, average_hr, effort):
        # Ten years on, 170 bpm is worth 163.7.
        timeline = _timeline(self._REST, self._MAX, _detected(170, _SPORT.RUN, date(2015, 3, 10)))

        result = service._load_of(_inputs(_TYPE.STRENGTH_TRAINING, average_hr=average_hr), effort, timeline, _K, ())
        run = service._load_of(_inputs(average_hr=average_hr), effort, timeline, _K, ())

        assert (result.method, result.threshold_metric) == (_METHOD.HEART_RATE, _METRIC.THRESHOLD_HR)
        assert result.threshold_value == pytest.approx(163.74, abs=0.01)
        assert result.threshold_source is thresholds_constants.ThresholdSource.DETECTED
        assert result.missing == ()
        assert result.load is not None and result.load > 100.0
        assert result.load == run.load

    @pytest.mark.parametrize("sport", list(_SPORT))
    def test_the_value_of_any_sport_measures_it(self, sport):
        timeline = _timeline(self._REST, self._MAX, _row(_METRIC.THRESHOLD_HR, 170, sport))

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.threshold_value, result.load) == (170.0, pytest.approx(100.0))

    @pytest.mark.parametrize(
        ("higher", "lower"),
        [(_SPORT.RUN, _SPORT.BIKE), (_SPORT.BIKE, _SPORT.RUN), (_SPORT.INLINE_SKATING, _SPORT.RUN)],
    )
    def test_the_highest_value_of_the_sports_is_used(self, higher, lower):
        values = (_row(_METRIC.THRESHOLD_HR, 170, higher), _row(_METRIC.THRESHOLD_HR, 150, lower))
        timeline = _timeline(self._REST, self._MAX, *values)

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.threshold_value, result.load) == (170.0, pytest.approx(100.0))

    @pytest.mark.parametrize(
        ("of_cycling", "of_running", "source"),
        [
            (_detected(160, _SPORT.BIKE, _DAY), _row(_METRIC.THRESHOLD_HR, 160, _SPORT.RUN), "entered"),
            (_row(_METRIC.THRESHOLD_HR, 160, _SPORT.BIKE), _detected(160, _SPORT.RUN, _DAY), "detected"),
        ],
        ids=["running entered", "running detected"],
    )
    def test_the_first_sport_is_used_when_values_are_equal(self, of_cycling, of_running, source):
        timeline = _timeline(self._REST, self._MAX, of_cycling, of_running)

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.threshold_value, result.threshold_source) == (160.0, source)

    def test_values_are_compared_as_aged_to_the_day(self):
        # The 170 bpm of running is worth 163.7 on the day, less than the 165 of cycling.
        timeline = _timeline(
            self._REST,
            self._MAX,
            _detected(170, _SPORT.RUN, date(2015, 3, 10)),
            _row(_METRIC.THRESHOLD_HR, 165, _SPORT.BIKE),
        )

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.threshold_value, result.threshold_source) == (165.0, "entered")

    def test_before_every_value_the_highest_of_the_earliest_ones_is_used(self):
        timeline = _timeline(
            self._REST,
            self._MAX,
            _row(_METRIC.THRESHOLD_HR, 150, _SPORT.RUN, date(2025, 6, 1)),
            _row(_METRIC.THRESHOLD_HR, 172, _SPORT.RUN, date(2025, 9, 1)),
            _row(_METRIC.THRESHOLD_HR, 160, _SPORT.BIKE, date(2025, 7, 1)),
        )

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert result.threshold_value == 160.0

    def test_a_value_not_yet_in_force_is_used_when_it_is_above_one_in_force_for_another_sport(self):
        timeline = _timeline(
            self._REST,
            self._MAX,
            _row(_METRIC.THRESHOLD_HR, 150, _SPORT.BIKE, date(2024, 1, 1)),
            _row(_METRIC.THRESHOLD_HR, 172, _SPORT.RUN, date(2025, 6, 1)),
        )

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert result.threshold_value == 172.0

    def test_only_the_resting_heart_rate_is_missing_when_a_sport_has_a_threshold(self):
        timeline = _timeline(self._MAX, self._OF_RUNNING)

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.load, result.missing) == (None, (_METRIC.RESTING_HR,))

    def test_a_value_of_a_sport_not_above_the_resting_heart_rate_is_not_missing(self):
        timeline = _timeline(_row(_METRIC.RESTING_HR, 100), self._MAX, _row(_METRIC.THRESHOLD_HR, 90, _SPORT.RUN))

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.load, result.method, result.missing) == (None, None, ())

    def test_it_calibrates_the_perceived_exertion(self):
        timeline = _timeline(self._REST, self._MAX, self._OF_RUNNING)

        rated = service._rated(_inputs(_TYPE.STRENGTH_TRAINING, workout_rpe=50), _HOUR_AT_170, timeline, _K)

        assert rated == service._Rated(_DAY, 50, pytest.approx(100.0))

    @pytest.mark.parametrize("effective_from", [date(2024, 1, 1), date(2026, 1, 1)])
    def test_a_value_for_all_sports_is_used_even_below_that_of_a_sport(self, effective_from):
        for_all = _row(_METRIC.THRESHOLD_HR, 150, effective_from=effective_from)
        timeline = _timeline(self._REST, self._MAX, for_all, self._OF_RUNNING)

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert result.threshold_value == 150.0

    def test_without_a_value_for_any_sport_it_is_missing_and_the_load_is_estimated(self):
        inputs = _inputs(_TYPE.YOGA)
        measured = service._load_of(inputs, _HOUR_AT_170, _timeline(self._REST, self._MAX), _K, ())

        result = service._with_estimate(inputs, measured, service._History())

        assert (result.method, result.missing) == (_METHOD.ASSUMED, (_METRIC.THRESHOLD_HR,))

    def test_a_rejected_heart_rate_is_not_measured(self):
        inputs = _inputs(_TYPE.YOGA, average_hr=170)
        timeline = _timeline(self._REST, self._MAX, self._OF_RUNNING)
        measured = service._load_of(inputs, _effort(hr_rejected=True), timeline, _K, ())

        result = service._with_estimate(inputs, measured, service._History())

        assert (result.method, result.missing) == (_METHOD.ASSUMED, ())

    @pytest.mark.parametrize("activity_type", [_TYPE.WALK, _TYPE.HIKE, _TYPE.ROWING, _TYPE.NORDIC_SKI])
    def test_a_sport_without_a_value_borrows_the_highest_of_the_sports(self, activity_type):
        of_cycling = _row(_METRIC.THRESHOLD_HR, 160, _SPORT.BIKE)
        timeline = _timeline(self._REST, self._MAX, self._OF_RUNNING, of_cycling)

        result = service._load_of(_inputs(activity_type), _HOUR_AT_170, timeline, _K, ())

        assert (result.method, result.threshold_value, result.missing) == (_METHOD.HEART_RATE, 170.0, ())
        assert result.load == pytest.approx(100.0)

    def test_a_sport_with_a_value_of_its_own_does_not_borrow(self):
        timeline = _timeline(self._REST, self._MAX, self._OF_RUNNING, _row(_METRIC.THRESHOLD_HR, 150, _SPORT.WALK))

        result = service._load_of(_inputs(_TYPE.WALK), _HOUR_AT_170, timeline, _K, ())

        assert result.threshold_value == 150.0

    def test_a_sport_without_a_value_for_any_sport_is_missing_it(self):
        result = service._load_of(_inputs(_TYPE.HIKE), _HOUR_AT_170, _timeline(self._REST, self._MAX), _K, ())

        assert (result.load, result.missing) == (None, (_METRIC.THRESHOLD_HR,))

    def test_a_type_without_a_sport_has_no_power_method_even_with_an_ftp_for_cycling(self):
        timeline = _timeline(_row(_METRIC.FTP, 250, _SPORT.BIKE))

        result = service._load_of(_inputs(_TYPE.YOGA, normalized_power=250), None, timeline, _K, ())

        assert (result.load, result.method, result.missing) == (None, None, ())

    def test_the_max_heart_rate_of_a_sport_is_not_borrowed(self):
        timeline = _timeline(self._REST, self._ALL_SPORTS, _row(_METRIC.MAX_HR, 190, _SPORT.RUN))

        result = service._load_of(_inputs(_TYPE.YOGA), _HOUR_AT_170, timeline, _K, ())

        assert (result.load, result.missing) == (None, (_METRIC.MAX_HR,))


class TestMissingThresholds:
    def test_no_data_is_missing_nothing(self):
        result = service._load_of(_inputs(), None, _timeline(), _K, ())

        assert result == contracts.ActivityLoad(None, None, None, None, None, None, ())

    def test_power_data_names_the_ftp_then_the_pace(self):
        result = service._load_of(_inputs(distance=10000, normalized_power=200), None, _timeline(), _K, ())

        assert result.missing == (_METRIC.FTP, _METRIC.THRESHOLD_PACE)

    def test_every_method_with_data_names_what_it_lacks_in_method_order(self):
        inputs = _inputs(distance=10000, normalized_power=200, average_hr=150)

        result = service._load_of(inputs, None, _timeline(), _K, ())

        assert result.missing == (
            _METRIC.FTP,
            _METRIC.THRESHOLD_PACE,
            _METRIC.THRESHOLD_HR,
            _METRIC.RESTING_HR,
            _METRIC.MAX_HR,
        )

    def test_a_swim_names_css_then_the_heart_rates(self):
        inputs = _inputs(_TYPE.OPEN_WATER_SWIMMING, distance=1500, average_hr=140)

        result = service._load_of(inputs, None, _timeline(), _K, ())

        assert result.missing == (_METRIC.CSS, _METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

    def test_a_sport_without_a_sport_names_only_what_its_data_asks_for(self):
        inputs = _inputs(_TYPE.STRENGTH_TRAINING, distance=1000, average_hr=120)

        result = service._load_of(inputs, None, _timeline(), _K, ())

        assert result.missing == (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

    def test_power_without_a_sport_names_no_ftp(self):
        inputs = _inputs(_TYPE.STRENGTH_TRAINING, normalized_power=250, average_hr=120)

        result = service._load_of(inputs, None, _timeline(), _K, ())

        assert result.missing == (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

    def test_a_sport_without_a_sport_gets_heart_rate_only(self):
        timeline = _timeline(
            _row(_METRIC.FTP, 250, _SPORT.BIKE), _row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN), *_HR_ROWS
        )
        inputs = _inputs(_TYPE.STRENGTH_TRAINING, distance=1000, normalized_power=250, average_hr=170)

        result = service._load_of(inputs, None, timeline, _K, ())

        assert (result.method, result.load) == (_METHOD.HEART_RATE, pytest.approx(100.0))

    def test_only_the_heart_rates_that_are_lacking_are_named(self):
        timeline = _timeline(_row(_METRIC.THRESHOLD_HR, 170), _row(_METRIC.MAX_HR, 190))

        result = service._load_of(_inputs(average_hr=150), None, timeline, _K, ())

        assert result.missing == (_METRIC.RESTING_HR,)

    def test_power_data_without_time_names_no_ftp(self):
        result = service._load_of(_inputs(seconds=None, normalized_power=200), None, _timeline(), _K, ())

        assert result.missing == ()

    def test_average_heart_rate_without_time_names_no_heart_rates(self):
        result = service._load_of(_inputs(seconds=0.0, average_hr=150), None, _timeline(), _K, ())

        assert result.missing == ()

    def test_a_histogram_without_time_still_names_the_heart_rates(self):
        result = service._load_of(_inputs(seconds=None), _HOUR_AT_170, _timeline(), _K, ())

        assert result.missing == (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

    def test_a_sport_without_an_ftp_or_a_threshold_pace_names_neither(self):
        inputs = _inputs(_TYPE.ROWING, distance=2000, normalized_power=200, average_hr=150)

        result = service._load_of(inputs, None, _timeline(), _K, ())

        assert result.missing == (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

    @pytest.mark.parametrize("activity_type", [_TYPE.RIDE, _TYPE.WALK, _TYPE.HIKE])
    def test_only_a_run_names_a_threshold_pace(self, activity_type):
        result = service._load_of(
            _inputs(activity_type, distance=5000), _effort(normalized_graded_speed=3.0), _timeline(), _K, ()
        )

        assert result.missing == ()

    def test_a_load_that_applies_leaves_nothing_missing(self):
        timeline = _timeline(_row(_METRIC.THRESHOLD_PACE, 240, _SPORT.RUN))
        inputs = _inputs(distance=10000, normalized_power=200, average_hr=150)

        result = service._load_of(inputs, None, timeline, _K, ())

        assert (result.method, result.missing) == (_METHOD.PACE, ())


class TestHistory:
    """What the estimate of an activity reads of the measured activities before it."""

    def test_it_reads_the_window_of_days_before_the_activity_in_day_order(self):
        history = service._History()
        window = constants.USUAL_WINDOW_DAYS
        for days_before in (1, window + 1, 0, window, -1, 30):
            history.add(_inputs(_TYPE.RIDE, day=_DAY - timedelta(days=days_before)), 50.0)

        read = history.before(_inputs(_TYPE.RIDE))

        assert [measured.day for measured in read] == [_DAY - timedelta(days=n) for n in (window, 30, 1)]

    def test_it_reads_the_hourly_load(self):
        history = service._History()
        history.add(_inputs(_TYPE.RIDE, seconds=1800.0, day=_DAY - timedelta(days=1)), 50.0)

        assert [measured.hourly_load for measured in history.before(_inputs(_TYPE.RIDE))] == [100.0]

    def test_it_reads_the_sport_of_the_activity_or_its_type_without_a_sport(self):
        history = service._History()
        yesterday = _DAY - timedelta(days=1)
        for activity_type in (_TYPE.RIDE, _TYPE.VIRTUAL_RIDE, _TYPE.TENNIS):
            history.add(_inputs(activity_type, day=yesterday), 50.0)

        counts = {
            activity_type: len(history.before(_inputs(activity_type)))
            for activity_type in (_TYPE.RIDE, _TYPE.RUN, _TYPE.TENNIS, _TYPE.YOGA)
        }

        assert counts == {_TYPE.RIDE: 2, _TYPE.RUN: 0, _TYPE.TENNIS: 1, _TYPE.YOGA: 0}

    def test_an_activity_without_active_time_is_not_recorded(self):
        history = service._History()
        history.add(_inputs(_TYPE.RIDE, seconds=None, day=_DAY - timedelta(days=1)), 50.0)

        assert history.before(_inputs(_TYPE.RIDE)) == []


class TestEstimate:
    def test_an_unmeasured_activity_without_active_time_has_no_load(self):
        history = service._History()
        for days_before in (1, 2, 3):
            history.add(_inputs(day=_DAY - timedelta(days=days_before)), 80.0)
        inputs = _inputs(seconds=None, distance=10000)

        result = service._with_estimate(inputs, service._load_of(inputs, None, _timeline(), _K, ()), history)

        assert (result.load, result.method) == (None, None)


#: Five activities rated 40 at 50 an hour and five rated 80 at 100 an hour: the line gives 75 at 60, the median is 75.
_LINE = ((40, 1800.0),) * 5 + ((80, 3600.0),) * 5


def _rated_history(
    levels=_LINE, *, last: date = _DAY - timedelta(days=1), timeline=_timeline(*_HR_ROWS)
) -> service._History:
    """Measure one hour-long run a day, ending on ``last``, from a perceived exertion and seconds held at 170 bpm."""
    history = service._History()
    for n, (rpe, seconds_at_threshold) in enumerate(levels):
        inputs = _inputs(day=last - timedelta(days=n), workout_rpe=rpe)
        effort = _effort(hr_min_bpm=170, hr_seconds=(seconds_at_threshold,))
        measured = service._load_of(inputs, effort, timeline, _K, ())
        service._record(history, inputs, measured, service._rated(inputs, effort, timeline, _K))
    return history


def _estimate(history: service._History, inputs: activity_contracts.TrainingLoadInputs) -> contracts.ActivityLoad:
    return service._with_estimate(inputs, service._load_of(inputs, None, _timeline(), _K, ()), history)


class TestCalibrationPoint:
    """What an activity lends to the calibration of the perceived exertion."""

    def test_a_heart_rate_load_from_the_samples_calibrates(self):
        rated = service._rated(_inputs(workout_rpe=50), _HOUR_AT_170, _timeline(*_HR_ROWS), _K)

        assert rated == service._Rated(_DAY, 50, pytest.approx(100.0))

    def test_it_lends_the_heart_rate_load_over_the_recorded_time(self):
        rated = service._rated(_inputs(workout_rpe=50), _HOUR_WITH_A_GAP, _timeline(*_HR_ROWS), _K)

        assert rated == service._Rated(_DAY, 50, pytest.approx(100.0))

    def test_it_lends_the_load_of_a_recorded_time_longer_than_the_active_time_in_full(self):
        inputs = _inputs(seconds=3600.0, workout_rpe=50)

        rated = service._rated(inputs, _NINETY_MINUTES_WITH_A_GAP, _timeline(*_HR_ROWS), _K)

        assert rated == service._Rated(_DAY, 50, pytest.approx(150.0))

    def test_a_histogram_without_a_recorded_time_does_not_calibrate(self):
        inputs = _inputs(average_hr=170, workout_rpe=50)

        assert service._rated(inputs, _WITHOUT_RECORDED_TIME, _timeline(*_HR_ROWS), _K) is None

    def test_a_heart_rate_load_from_the_average_does_not_calibrate(self):
        inputs = _inputs(average_hr=170, workout_rpe=50)

        assert service._load_of(inputs, None, _timeline(*_HR_ROWS), _K, ()).method is _METHOD.HEART_RATE
        assert service._rated(inputs, None, _timeline(*_HR_ROWS), _K) is None

    def test_an_activity_measured_by_pace_calibrates_by_its_heart_rate_load(self):
        timeline = _timeline(_row(_METRIC.THRESHOLD_PACE, 270, _SPORT.RUN), *_HR_ROWS)
        inputs = _inputs(distance=10800, workout_rpe=50)
        effort = _effort(hr_min_bpm=170, hr_seconds=(3600.0,), normalized_graded_speed=3.0)

        measured = service._load_of(inputs, effort, timeline, _K, ())
        rated = service._rated(inputs, effort, timeline, _K)

        assert (measured.method, measured.load) == (_METHOD.PACE, pytest.approx(65.61))
        assert rated == service._Rated(_DAY, 50, pytest.approx(100.0))

    @pytest.mark.parametrize(("rpe", "calibrates"), [(9, False), (10, True), (100, True), (101, False), (None, False)])
    def test_only_a_perceived_exertion_on_the_scale_calibrates(self, rpe, calibrates):
        rated = service._rated(_inputs(workout_rpe=rpe), _HOUR_AT_170, _timeline(*_HR_ROWS), _K)

        assert (rated is not None) is calibrates

    def test_an_activity_without_active_time_does_not_calibrate(self):
        assert service._rated(_inputs(seconds=None, workout_rpe=50), _HOUR_AT_170, _timeline(*_HR_ROWS), _K) is None

    def test_without_the_heart_rate_thresholds_nothing_calibrates(self):
        assert service._rated(_inputs(workout_rpe=50), _HOUR_AT_170, _timeline(), _K) is None

    def test_a_ride_calibrates_against_the_threshold_heart_rate_of_cycling(self):
        timeline = _timeline(*_HR_ROWS, _row(_METRIC.THRESHOLD_HR, 150, _SPORT.BIKE))
        inputs = _inputs(_TYPE.RIDE, workout_rpe=50)

        measured = service._load_of(inputs, _HOUR_AT_170, timeline, _K, ())
        rated = service._rated(inputs, _HOUR_AT_170, timeline, _K)

        assert (measured.threshold_value, measured.load) == (150.0, pytest.approx(157.87, abs=0.01))
        assert rated == service._Rated(_DAY, 50, pytest.approx(measured.load))

    def test_a_heart_rate_load_of_zero_does_not_calibrate(self):
        effort = _effort(hr_min_bpm=50, hr_seconds=(3600.0,))

        assert service._load_of(_inputs(), effort, _timeline(*_HR_ROWS), _K, ()).load == 0.0
        assert service._rated(_inputs(workout_rpe=50), effort, _timeline(*_HR_ROWS), _K) is None


class TestRpeEstimate:
    def test_the_perceived_exertion_comes_before_the_usual_load(self):
        result = _estimate(_rated_history(), _inputs(distance=10000, seconds=5400.0, workout_rpe=80))

        assert (result.method, result.load) == ("rpe", pytest.approx(150.0))
        assert (result.intensity, result.threshold_metric, result.threshold_value, result.threshold_source) == (
            None,
            None,
            None,
            None,
        )
        assert result.missing == (_METRIC.THRESHOLD_PACE,)

    def test_the_line_is_read_at_the_perceived_exertion(self):
        # The line of ``_LINE`` is 1.25 an hour per point of perceived exertion through zero: 87.5 at 70.
        result = _estimate(_rated_history(), _inputs(workout_rpe=70))

        assert (result.method, result.load) == ("rpe", pytest.approx(87.5))

    @pytest.mark.parametrize(
        "levels",
        [
            pytest.param(_LINE[:-1], id="nine activities"),
            pytest.param(((60, 3600.0),) * 10, id="a single level"),
            pytest.param(((40, 3600.0),) * 5 + ((80, 1800.0),) * 5, id="a falling line"),
        ],
    )
    def test_without_a_line_the_usual_load_applies(self, levels):
        result = _estimate(_rated_history(levels), _inputs(workout_rpe=80))

        assert result.method == "usual"

    def test_a_line_not_above_zero_at_the_perceived_exertion_gives_the_usual_load(self):
        # 10 an hour at 40 and 100 at 80: the line crosses zero between 35 and 36.
        history = _rated_history(((40, 360.0),) * 5 + ((80, 3600.0),) * 5)

        results = [_estimate(history, _inputs(workout_rpe=rpe)) for rpe in (20, 60)]

        assert [result.method for result in results] == ["usual", "rpe"]

    @pytest.mark.parametrize(("rpe", "method"), [(9, "usual"), (10, "rpe"), (101, "usual")])
    def test_a_perceived_exertion_off_the_scale_is_none(self, rpe, method):
        assert _estimate(_rated_history(), _inputs(workout_rpe=rpe)).method == method

    def test_a_measured_activity_with_a_perceived_exertion_stays_measured(self):
        inputs = _inputs(average_hr=170, workout_rpe=80)
        measured = service._load_of(inputs, None, _timeline(*_HR_ROWS), _K, ())

        assert service._with_estimate(inputs, measured, _rated_history()) == measured

    @pytest.mark.parametrize(("days_after", "method"), [(-1, "rpe"), (0, "usual"), (1, "usual")])
    def test_the_activities_of_the_same_day_and_later_do_not_calibrate(self, days_after, method):
        history = _rated_history(last=_DAY + timedelta(days=days_after))

        assert _estimate(history, _inputs(workout_rpe=80)).method == method

    @pytest.mark.parametrize(("oldest", "method"), [(constants.USUAL_WINDOW_DAYS, "rpe"), (181, "assumed")])
    def test_only_the_window_calibrates(self, oldest, method):
        # The oldest of the ten rated runs is ``oldest`` days before a session of yoga, which has no usual load.
        history = _rated_history(last=_DAY - timedelta(days=oldest - 9))

        assert _estimate(history, _inputs(_TYPE.YOGA, workout_rpe=80)).method == method

    def test_every_sport_calibrates_one_line(self):
        assert _estimate(_rated_history(), _inputs(_TYPE.STRENGTH_TRAINING, workout_rpe=80)).method == "rpe"


class TestDailyLoads:
    def test_a_day_adds_its_loads_in_the_order_given_measured_or_estimated(self):
        def measured(load: float):
            source = thresholds_constants.ThresholdSource.ENTERED
            return contracts.ActivityLoad(load, 1.0, _METHOD.POWER, _METRIC.FTP, 250.0, source, ())

        estimated = _inputs(seconds=1800.0)
        ordered = [
            (_inputs(_TYPE.RIDE), measured(0.1), None),
            (estimated, service._load_of(estimated, None, _timeline(), _K, ()), None),
            (_inputs(_TYPE.RIDE), measured(0.1), None),
        ]

        daily, _ = service._daily_loads(ordered)

        # 0.1 + 25 + 0.1 and 0.1 + 0.1 + 25 differ in floating point.
        assert 0.0 + 0.1 + 25.0 + 0.1 != 0.0 + 0.1 + 0.1 + 25.0
        assert daily == {_DAY: 0.0 + 0.1 + 25.0 + 0.1}

    def test_each_type_of_a_day_adds_up_its_own_loads_measured_or_estimated(self):
        timeline = _timeline(_row(_METRIC.FTP, 250, _SPORT.BIKE))
        inputs = [
            _inputs(_TYPE.RIDE, normalized_power=250),
            _inputs(_TYPE.RUN, seconds=1800.0),
            _inputs(_TYPE.RIDE, normalized_power=200),
            # Without any power the ride is estimated, like the run.
            _inputs(_TYPE.RIDE),
            _inputs(_TYPE.RUN, day=_DAY + timedelta(days=1)),
        ]
        measured = [(each, service._load_of(each, None, timeline, _K, ()), None) for each in inputs]

        daily, by_type = service._daily_loads(measured)

        assert by_type == {
            _DAY: {_TYPE.RIDE: pytest.approx(100.0 + 64.0 + 50.0), _TYPE.RUN: 25.0},
            _DAY + timedelta(days=1): {_TYPE.RUN: 50.0},
        }
        assert daily == {_DAY: pytest.approx(239.0), _DAY + timedelta(days=1): 50.0}

    def test_an_activity_without_a_load_gives_its_day_no_type(self):
        inputs = _inputs(_TYPE.RIDE, seconds=0.0)

        assert service._daily_loads([(inputs, service._load_of(inputs, None, _timeline(), _K, ()), None)]) == ({}, {})
