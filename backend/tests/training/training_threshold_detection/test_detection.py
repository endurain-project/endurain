"""The detection rules: which threshold values a user's activities give, without a database."""

import uuid
from datetime import date

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_threshold_detection.constants as detection_constants
import modules.training.training_threshold_detection.detection as detection
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.schema as training_thresholds_schema

_METRIC = training_thresholds_constants.ThresholdMetric
_SPORT = training_thresholds_constants.TrainingSport
_TYPE = activity_constants.ActivityType

_TODAY = date(2026, 6, 30)


def _id(number: int) -> uuid.UUID:
    return uuid.UUID(int=number)


def _ref(number: int, day: date, activity_type: activity_constants.ActivityType = _TYPE.RUN):
    return activity_contracts.ActivityDayRef(id=_id(number), activity_type=activity_type, local_date=day)


def _peaks(**peaks: float | None) -> activity_streams_contracts.ActivityPeaks:
    values: dict[str, float | None] = dict.fromkeys(
        ("heart_rate_5s", "heart_rate_20m", "heart_rate_60m", "power_20m", "normalized_power_60m", "speed_45m")
    )
    values.update(peaks)
    return activity_streams_contracts.ActivityPeaks(**values)


def _entered(metric: _METRIC, sport: _SPORT | None, day: date, value: int = 150):
    return training_thresholds_schema.TrainingThresholdRead(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        metric=metric,
        sport=sport,
        value=value,
        effective_from=day,
        source=training_thresholds_constants.ThresholdSource.ENTERED,
        activity_id=None,
        version=1,
    )


def _detect(refs, peaks_by_number, entered=(), today=_TODAY, max_hr_estimate=None):
    peaks = {_id(number): value for number, value in peaks_by_number.items()}
    return detection.detect(refs, peaks, entered, today, max_hr_estimate=max_hr_estimate)


def _row(metric, sport, value, day, number):
    return training_thresholds_contracts.DetectedThreshold(
        metric=metric, sport=sport, value=value, effective_from=day, activity_id=_id(number)
    )


def _of(rows, metric, sport=None):
    return [row for row in rows if (row.metric, row.sport) == (metric, sport)]


class TestMaxHr:
    def test_the_best_five_seconds_of_an_activity_is_the_max_heart_rate_for_all_sports(self):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(heart_rate_5s=187.0)})

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 187, date(2026, 1, 1), 1)]

    def test_an_activity_with_no_sport_feeds_only_the_max_heart_rate(self):
        ref = _ref(1, date(2026, 1, 1), _TYPE.YOGA)
        assert ref.activity_type.stored not in activity_constants.SPORT_BY_ACTIVITY_TYPE

        rows = _detect([ref], {1: _peaks(heart_rate_5s=150.0, heart_rate_60m=140.0, power_20m=200.0, speed_45m=3.0)})

        assert [(row.metric, row.sport) for row in rows] == [(_METRIC.MAX_HR, None)]

    def test_a_swim_feeds_only_the_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1), _TYPE.LAP_SWIMMING)],
            {1: _peaks(heart_rate_5s=160.0, heart_rate_60m=150.0, heart_rate_20m=152.0, speed_45m=1.0)},
        )

        assert [(row.metric, row.sport) for row in rows] == [(_METRIC.MAX_HR, None)]

    def test_a_transition_feeds_nothing_so_its_spike_is_not_a_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2025, 9, 21), _TYPE.TRANSITION), _ref(2, date(2025, 9, 21))],
            {1: _peaks(heart_rate_5s=200.2), 2: _peaks(heart_rate_5s=176.0)},
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 176, date(2025, 9, 21), 2)]

    def test_a_sport_max_heart_rate_entered_does_not_stop_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=180.0)},
            [_entered(_METRIC.MAX_HR, _SPORT.RUN, date(2025, 1, 1))],
        )

        assert len(_of(rows, _METRIC.MAX_HR)) == 1


class TestMaxHrAboveTheEstimate:
    def test_a_peak_not_above_the_estimate_is_not_a_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=112.0), 2: _peaks(heart_rate_5s=185.0)},
            max_hr_estimate=lambda _day: 185,
        )

        assert _of(rows, _METRIC.MAX_HR) == []

    def test_the_first_peak_above_the_estimate_starts_it_and_a_higher_one_raises_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1))],
            {1: _peaks(heart_rate_5s=112.0), 2: _peaks(heart_rate_5s=188.0), 3: _peaks(heart_rate_5s=191.0)},
            max_hr_estimate=lambda _day: 185,
        )

        assert _of(rows, _METRIC.MAX_HR) == [
            _row(_METRIC.MAX_HR, None, 188, date(2026, 2, 1), 2),
            _row(_METRIC.MAX_HR, None, 191, date(2026, 3, 1), 3),
        ]

    def test_the_estimate_is_taken_on_the_day_of_the_activity(self):
        def estimate(day: date) -> int:
            return 190 if day.year == 2025 else 189

        rows = _detect(
            [_ref(1, date(2025, 6, 1)), _ref(2, date(2026, 6, 1))],
            {1: _peaks(heart_rate_5s=190.0), 2: _peaks(heart_rate_5s=190.0)},
            max_hr_estimate=estimate,
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 190, date(2026, 6, 1), 2)]

    def test_the_estimate_does_not_hold_back_the_other_metrics(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=150.0, heart_rate_60m=140.0)},
            max_hr_estimate=lambda _day: 185,
        )

        assert _of(rows, _METRIC.MAX_HR) == []
        assert _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN) == [
            _row(_METRIC.THRESHOLD_HR, _SPORT.RUN, 140, date(2026, 1, 1), 1)
        ]


class TestThresholdHeartRate:
    @pytest.mark.parametrize(
        ("peaks", "expected"),
        [
            pytest.param({"heart_rate_60m": 160.0, "heart_rate_20m": 165.0}, 160, id="the 60 minutes wins"),
            pytest.param({"heart_rate_60m": 150.0, "heart_rate_20m": 175.0}, 166, id="95% of the 20 minutes wins"),
            pytest.param({"heart_rate_20m": 175.0}, 166, id="only the 20 minutes"),
            pytest.param({"heart_rate_60m": 150.0}, 150, id="only the 60 minutes"),
        ],
    )
    def test_is_the_higher_of_the_60_minutes_and_95_percent_of_the_20_minutes(self, peaks, expected):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(**peaks)})

        assert _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN) == [
            _row(_METRIC.THRESHOLD_HR, _SPORT.RUN, expected, date(2026, 1, 1), 1)
        ]

    def test_is_detected_for_a_ride_under_the_bike_sport(self):
        rows = _detect([_ref(1, date(2026, 1, 1), _TYPE.RIDE)], {1: _peaks(heart_rate_60m=140.0)})

        assert [row.sport for row in _of(rows, _METRIC.THRESHOLD_HR, _SPORT.BIKE)] == [_SPORT.BIKE]
        assert not _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN)

    def test_a_walk_does_not_feed_it(self):
        rows = _detect([_ref(1, date(2026, 1, 1), _TYPE.WALK)], {1: _peaks(heart_rate_60m=140.0)})

        assert rows == []


class TestFtp:
    @pytest.mark.parametrize(
        ("peaks", "expected"),
        [
            pytest.param({"normalized_power_60m": 250.0, "power_20m": 255.0}, 250, id="the 60 minutes wins"),
            pytest.param({"normalized_power_60m": 200.0, "power_20m": 300.0}, 285, id="95% of the 20 minutes wins"),
            pytest.param({"power_20m": 300.0}, 285, id="only the 20 minutes"),
            pytest.param({"normalized_power_60m": 210.0}, 210, id="only the 60 minutes"),
        ],
    )
    def test_is_the_higher_of_the_60_minutes_normalized_power_and_95_percent_of_the_20_minutes(self, peaks, expected):
        rows = _detect([_ref(1, date(2026, 1, 1), _TYPE.RIDE)], {1: _peaks(**peaks)})

        assert _of(rows, _METRIC.FTP, _SPORT.BIKE) == [_row(_METRIC.FTP, _SPORT.BIKE, expected, date(2026, 1, 1), 1)]

    def test_is_detected_for_a_run_with_a_power_meter(self):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(power_20m=300.0)})

        assert [row.value for row in _of(rows, _METRIC.FTP, _SPORT.RUN)] == [285]


class TestThresholdPace:
    def test_is_the_pace_of_the_best_45_minutes_in_seconds_per_kilometre(self):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(speed_45m=4.0)})

        assert _of(rows, _METRIC.THRESHOLD_PACE, _SPORT.RUN) == [
            _row(_METRIC.THRESHOLD_PACE, _SPORT.RUN, 250, date(2026, 1, 1), 1)
        ]

    def test_a_faster_day_gives_a_lower_value(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1))],
            {1: _peaks(speed_45m=3.0), 2: _peaks(speed_45m=2.5), 3: _peaks(speed_45m=4.0)},
        )

        assert [(row.value, row.activity_id) for row in _of(rows, _METRIC.THRESHOLD_PACE, _SPORT.RUN)] == [
            (333, _id(1)),
            (250, _id(3)),
        ]

    @pytest.mark.parametrize("speed", [0.0, None])
    def test_no_speed_gives_no_pace(self, speed):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(speed_45m=speed)})

        assert not _of(rows, _METRIC.THRESHOLD_PACE, _SPORT.RUN)

    def test_a_ride_does_not_feed_it(self):
        rows = _detect([_ref(1, date(2026, 1, 1), _TYPE.RIDE)], {1: _peaks(speed_45m=8.0)})

        assert not [row for row in rows if row.metric == _METRIC.THRESHOLD_PACE]


class TestIncreaseOnly:
    def test_a_lower_later_day_emits_nothing(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1))],
            {1: _peaks(heart_rate_5s=180.0), 2: _peaks(heart_rate_5s=170.0), 3: _peaks(heart_rate_5s=185.0)},
        )

        assert [(row.value, row.effective_from) for row in _of(rows, _METRIC.MAX_HR)] == [
            (180, date(2026, 1, 1)),
            (185, date(2026, 3, 1)),
        ]

    def test_an_equal_later_day_emits_nothing(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=180.0), 2: _peaks(heart_rate_5s=180.0)},
        )

        assert len(_of(rows, _METRIC.MAX_HR)) == 1

    def test_the_days_are_walked_oldest_first_whatever_the_order_given(self):
        rows = _detect(
            [_ref(3, date(2026, 3, 1)), _ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=170.0), 2: _peaks(heart_rate_5s=180.0), 3: _peaks(heart_rate_5s=175.0)},
        )

        assert [(row.value, row.effective_from) for row in _of(rows, _METRIC.MAX_HR)] == [
            (170, date(2026, 1, 1)),
            (180, date(2026, 2, 1)),
        ]


class TestADay:
    def test_takes_the_best_candidate_of_its_activities(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=170.0), 2: _peaks(heart_rate_5s=180.0)},
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 180, date(2026, 1, 1), 2)]

    def test_a_tie_goes_to_the_smallest_activity_id(self):
        rows = _detect(
            [_ref(7, date(2026, 1, 1)), _ref(3, date(2026, 1, 1)), _ref(9, date(2026, 1, 1))],
            {7: _peaks(heart_rate_5s=180.0), 3: _peaks(heart_rate_5s=180.0), 9: _peaks(heart_rate_5s=180.0)},
        )

        assert [row.activity_id for row in _of(rows, _METRIC.MAX_HR)] == [_id(3)]

    def test_a_tie_in_pace_goes_to_the_smallest_activity_id(self):
        rows = _detect(
            [_ref(7, date(2026, 1, 1)), _ref(3, date(2026, 1, 1))],
            {7: _peaks(speed_45m=4.0), 3: _peaks(speed_45m=4.0)},
        )

        assert [row.activity_id for row in _of(rows, _METRIC.THRESHOLD_PACE, _SPORT.RUN)] == [_id(3)]

    def test_the_best_pace_of_a_day_is_the_lowest(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))],
            {1: _peaks(speed_45m=3.0), 2: _peaks(speed_45m=4.0)},
        )

        assert [(row.value, row.activity_id) for row in _of(rows, _METRIC.THRESHOLD_PACE, _SPORT.RUN)] == [
            (250, _id(2))
        ]

    def test_after_today_is_skipped(self):
        rows = _detect(
            [_ref(1, date(2026, 6, 30)), _ref(2, date(2026, 7, 1))],
            {1: _peaks(heart_rate_5s=170.0), 2: _peaks(heart_rate_5s=190.0)},
        )

        assert [row.value for row in _of(rows, _METRIC.MAX_HR)] == [170]

    def test_an_activity_without_peaks_is_skipped(self):
        rows = _detect([_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))], {2: _peaks(heart_rate_5s=170.0)})

        assert [row.activity_id for row in rows] == [_id(2)]

    def test_an_activity_with_peaks_that_hold_nothing_gives_nothing(self):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks()}) == []


class TestTheValue:
    @pytest.mark.parametrize(("peak", "expected"), [(170.49, 170), (170.5, 171), (170.51, 171)])
    def test_is_rounded_half_up(self, peak, expected):
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(heart_rate_5s=peak)})

        assert [row.value for row in rows] == [expected]

    @pytest.mark.parametrize("peak", [29.0, 251.0])
    def test_out_of_bounds_is_dropped(self, peak):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(heart_rate_5s=peak)}) == []

    def test_an_out_of_bounds_day_does_not_hide_a_valid_one(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=255.0), 2: _peaks(heart_rate_5s=180.0)},
        )

        assert [row.value for row in rows] == [180]

    def test_a_pace_below_the_bounds_is_dropped(self):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(speed_45m=20.0)}) == []


_RUNS = (_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1)))
_RUN_PEAKS = {1: _peaks(heart_rate_60m=150.0), 2: _peaks(heart_rate_60m=155.0), 3: _peaks(heart_rate_60m=160.0)}


def _run_values(entered):
    return [
        (row.value, row.effective_from)
        for row in _of(_detect(_RUNS, _RUN_PEAKS, entered), _METRIC.THRESHOLD_HR, _SPORT.RUN)
    ]


class TestAnEnteredValueResetsTheBaseline:
    def test_a_lower_value_entered_lets_the_next_better_activity_raise_it_again(self):
        rides = [
            _ref(1, date(2025, 1, 10), _TYPE.RIDE),
            _ref(2, date(2026, 12, 18), _TYPE.RIDE),
            _ref(3, date(2026, 12, 20), _TYPE.RIDE),
        ]
        peaks = {
            1: _peaks(normalized_power_60m=203.0),
            2: _peaks(normalized_power_60m=151.0),
            3: _peaks(normalized_power_60m=149.0),
        }

        rows = _detect(
            rides, peaks, [_entered(_METRIC.FTP, _SPORT.BIKE, date(2026, 12, 17), value=150)], today=date(2026, 12, 20)
        )

        assert _of(rows, _METRIC.FTP, _SPORT.BIKE) == [
            _row(_METRIC.FTP, _SPORT.BIKE, 203, date(2025, 1, 10), 1),
            _row(_METRIC.FTP, _SPORT.BIKE, 151, date(2026, 12, 18), 2),
        ]

    def test_an_activity_after_it_counts_only_when_it_beats_it(self):
        assert _run_values([_entered(_METRIC.THRESHOLD_HR, _SPORT.RUN, date(2026, 2, 15), value=158)]) == [
            (150, date(2026, 1, 1)),
            (155, date(2026, 2, 1)),
            (160, date(2026, 3, 1)),
        ]
        assert _run_values([_entered(_METRIC.THRESHOLD_HR, _SPORT.RUN, date(2026, 2, 15), value=165)]) == [
            (150, date(2026, 1, 1)),
            (155, date(2026, 2, 1)),
        ]

    def test_it_takes_the_day_it_is_entered_on_from_an_activity_that_day(self):
        assert _run_values([_entered(_METRIC.THRESHOLD_HR, _SPORT.RUN, date(2026, 1, 1), value=140)]) == [
            (155, date(2026, 2, 1)),
            (160, date(2026, 3, 1)),
        ]

    def test_an_all_sports_value_is_the_baseline_of_a_sport_without_a_value_of_its_own(self):
        assert _run_values([_entered(_METRIC.THRESHOLD_HR, None, date(2025, 12, 1), value=152)]) == [
            (155, date(2026, 2, 1)),
            (160, date(2026, 3, 1)),
        ]

    def test_a_sports_own_value_stays_its_baseline_over_a_later_all_sports_one(self):
        # A value for the sport is in force over one for all sports, so the bar is the sport's own last value.
        assert _run_values([_entered(_METRIC.THRESHOLD_HR, None, date(2026, 1, 15), value=170)]) == [
            (150, date(2026, 1, 1)),
            (155, date(2026, 2, 1)),
            (160, date(2026, 3, 1)),
        ]

    def test_a_value_entered_for_another_sport_or_metric_changes_nothing(self):
        assert len(_run_values([_entered(_METRIC.THRESHOLD_HR, _SPORT.BIKE, date(2026, 1, 1), value=200)])) == 3
        assert len(_run_values([_entered(_METRIC.FTP, _SPORT.RUN, date(2026, 1, 1), value=200)])) == 3

    def test_a_max_heart_rate_entered_for_all_sports_is_its_baseline(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1))],
            {1: _peaks(heart_rate_5s=170.0), 2: _peaks(heart_rate_5s=175.0), 3: _peaks(heart_rate_5s=190.0)},
            [_entered(_METRIC.MAX_HR, None, date(2026, 2, 1), value=180)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [
            _row(_METRIC.MAX_HR, None, 170, date(2026, 1, 1), 1),
            _row(_METRIC.MAX_HR, None, 190, date(2026, 3, 1), 3),
        ]

    def test_a_max_heart_rate_entered_below_the_estimate_is_the_bar_instead_of_it(self):
        rows = _detect(
            [_ref(1, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=183.0)},
            [_entered(_METRIC.MAX_HR, None, date(2026, 1, 1), value=180)],
            max_hr_estimate=lambda _day: 185,
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 183, date(2026, 2, 1), 1)]


def test_every_row_is_returned_by_metric_then_sport_then_date():
    refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1), _TYPE.RIDE)]
    peaks = {
        1: _peaks(heart_rate_5s=170.0, heart_rate_60m=150.0, power_20m=200.0, speed_45m=3.0),
        2: _peaks(heart_rate_5s=180.0, heart_rate_60m=140.0, power_20m=250.0),
    }

    rows = _detect(refs, peaks)

    assert rows == _detect(list(reversed(refs)), peaks)
    assert [(row.metric, row.sport, row.value) for row in rows] == [
        (_METRIC.FTP, _SPORT.BIKE, 238),
        (_METRIC.FTP, _SPORT.RUN, 190),
        (_METRIC.MAX_HR, None, 170),
        (_METRIC.MAX_HR, None, 180),
        (_METRIC.THRESHOLD_HR, _SPORT.BIKE, 140),
        (_METRIC.THRESHOLD_HR, _SPORT.RUN, 150),
        (_METRIC.THRESHOLD_PACE, _SPORT.RUN, 333),
    ]


def test_the_share_of_the_20_minutes_is_95_percent():
    assert detection_constants.SHARE_OF_PEAK_20_MIN == 0.95


@pytest.mark.parametrize("metric", sorted(detection_constants.DETECTED_SPORTS))
def test_the_detected_sports_are_sports_the_metric_can_be_recorded_for(metric):
    assert detection_constants.DETECTED_SPORTS[metric] <= training_thresholds_constants.ALLOWED_SPORTS[metric]


def test_the_metrics_detected_are_max_hr_threshold_hr_ftp_and_threshold_pace():
    assert set(detection_constants.DETECTED_SPORTS) == {
        _METRIC.MAX_HR,
        _METRIC.THRESHOLD_HR,
        _METRIC.FTP,
        _METRIC.THRESHOLD_PACE,
    }
