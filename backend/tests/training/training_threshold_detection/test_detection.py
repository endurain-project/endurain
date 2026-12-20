"""The detection rules: which threshold values a user's activities give, without a database."""

import uuid
from datetime import date, timedelta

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
_SOURCE = activity_constants.HeartRateSource

_TODAY = date(2026, 6, 30)

#: The day of the first activity ``_detect`` adds for ``seen``, before every other.
_SEEN_DAY = date(2020, 1, 1)


def _id(number: int) -> uuid.UUID:
    return uuid.UUID(int=number)


def _ref(
    number: int,
    day: date,
    activity_type: activity_constants.ActivityType = _TYPE.RUN,
    source: activity_constants.HeartRateSource | None = None,
):
    return activity_contracts.ActivityDayRef(
        id=_id(number), activity_type=activity_type, local_date=day, heart_rate_source=source
    )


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


def _detect(refs, peaks_by_number, entered=(), today=_TODAY, max_hr_estimate=None, *, seen=(), seen_type=_TYPE.RUN):
    """Detect from activities; ``seen`` are the peaks of earlier ones, which confirm a heart rate of any source.

    Each has an external sensor and a day of its own. Two of them within 3 bpm of each other would set a value.
    """
    peaks = {_id(number): value for number, value in peaks_by_number.items()}
    seen_refs = [
        _ref(90 + index, _SEEN_DAY + timedelta(days=index), seen_type, _SOURCE.EXTERNAL) for index in range(len(seen))
    ]
    peaks.update({ref.id: value for ref, value in zip(seen_refs, seen, strict=True)})
    return detection.detect([*seen_refs, *refs], peaks, entered, today, max_hr_estimate=max_hr_estimate)


def _row(metric, sport, value, day, number):
    return training_thresholds_contracts.DetectedThreshold(
        metric=metric, sport=sport, value=value, effective_from=day, activity_id=_id(number)
    )


def _of(rows, metric, sport=None):
    return [row for row in rows if (row.metric, row.sport) == (metric, sport)]


class TestMaxHr:
    def test_the_best_five_seconds_of_an_activity_is_the_max_heart_rate_for_all_sports(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1))], {1: _peaks(heart_rate_5s=187.0)}, seen=[_peaks(heart_rate_5s=187.0)]
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 187, date(2026, 1, 1), 1)]

    def test_an_activity_with_no_sport_feeds_only_the_max_heart_rate(self):
        ref = _ref(1, date(2026, 1, 1), _TYPE.YOGA)
        assert ref.activity_type.stored not in activity_constants.SPORT_BY_ACTIVITY_TYPE

        rows = _detect(
            [ref],
            {1: _peaks(heart_rate_5s=150.0, heart_rate_60m=140.0, power_20m=200.0, speed_45m=3.0)},
            seen=[_peaks(heart_rate_5s=150.0, heart_rate_60m=140.0)],
        )

        assert [(row.metric, row.sport) for row in rows] == [(_METRIC.MAX_HR, None)]

    def test_a_swim_feeds_only_the_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1), _TYPE.LAP_SWIMMING)],
            {1: _peaks(heart_rate_5s=160.0, heart_rate_60m=150.0, heart_rate_20m=152.0, speed_45m=1.0)},
            seen=[_peaks(heart_rate_5s=160.0, heart_rate_60m=150.0)],
        )

        assert [(row.metric, row.sport) for row in rows] == [(_METRIC.MAX_HR, None)]

    def test_a_transition_feeds_nothing_so_its_spike_is_not_a_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2025, 9, 21), _TYPE.TRANSITION), _ref(2, date(2025, 9, 21))],
            {1: _peaks(heart_rate_5s=200.2), 2: _peaks(heart_rate_5s=176.0)},
            seen=[_peaks(heart_rate_5s=200.0), _peaks(heart_rate_5s=176.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 176, date(2025, 9, 21), 2)]

    def test_a_sport_max_heart_rate_entered_does_not_stop_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=180.0)},
            [_entered(_METRIC.MAX_HR, _SPORT.RUN, date(2025, 1, 1), value=190)],
            seen=[_peaks(heart_rate_5s=180.0)],
        )

        assert len(_of(rows, _METRIC.MAX_HR)) == 1


class TestMaxHrAboveTheEstimate:
    def test_a_confirmed_peak_not_above_the_estimate_is_not_a_max_heart_rate(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=112.0), 2: _peaks(heart_rate_5s=185.0)},
            max_hr_estimate=lambda _day: 185,
            seen=[_peaks(heart_rate_5s=112.0), _peaks(heart_rate_5s=185.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == []

    def test_the_first_peak_above_the_estimate_starts_it_and_a_higher_one_raises_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1))],
            {1: _peaks(heart_rate_5s=112.0), 2: _peaks(heart_rate_5s=188.0), 3: _peaks(heart_rate_5s=191.0)},
            max_hr_estimate=lambda _day: 185,
            seen=[_peaks(heart_rate_5s=112.0), _peaks(heart_rate_5s=188.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [
            _row(_METRIC.MAX_HR, None, 188, date(2026, 2, 1), 2),
            _row(_METRIC.MAX_HR, None, 191, date(2026, 3, 1), 3),
        ]

    def test_the_estimate_is_taken_on_the_day_of_the_activity(self):
        def estimate(day: date) -> int:
            return 189 if day.year == 2026 else 190

        rows = _detect(
            [_ref(1, date(2025, 6, 1)), _ref(2, date(2026, 6, 1))],
            {1: _peaks(heart_rate_5s=190.0), 2: _peaks(heart_rate_5s=190.0)},
            max_hr_estimate=estimate,
            seen=[_peaks(heart_rate_5s=190.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 190, date(2026, 6, 1), 2)]

    def test_the_estimate_does_not_hold_back_the_other_metrics(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=150.0, heart_rate_60m=140.0)},
            max_hr_estimate=lambda _day: 185,
            seen=[_peaks(heart_rate_5s=150.0, heart_rate_60m=140.0)],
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
        rows = _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(**peaks)}, seen=[_peaks(**peaks)])

        assert _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN) == [
            _row(_METRIC.THRESHOLD_HR, _SPORT.RUN, expected, date(2026, 1, 1), 1)
        ]

    def test_is_detected_for_a_ride_under_the_bike_sport(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1), _TYPE.RIDE)],
            {1: _peaks(heart_rate_60m=140.0)},
            seen=[_peaks(heart_rate_60m=140.0)],
            seen_type=_TYPE.RIDE,
        )

        assert [row.sport for row in _of(rows, _METRIC.THRESHOLD_HR, _SPORT.BIKE)] == [_SPORT.BIKE]
        assert not _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN)

    def test_a_walk_does_not_feed_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1), _TYPE.WALK)],
            {1: _peaks(heart_rate_60m=140.0)},
            seen=[_peaks(heart_rate_60m=140.0)],
        )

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
    """Power and pace: a day counts on its own, whatever its age, and only when it is strictly better."""

    @staticmethod
    def _values(efforts):
        """The FTP and threshold pace of runs, each a day with its 60 minutes of power and its 45 minutes of speed."""
        rows = _detect(
            [_ref(number, day) for number, (day, _power, _speed) in efforts.items()],
            {
                number: _peaks(normalized_power_60m=power, speed_45m=speed)
                for number, (_day, power, speed) in efforts.items()
            },
        )
        return [
            [(row.value, row.effective_from) for row in _of(rows, metric, _SPORT.RUN)]
            for metric in (_METRIC.FTP, _METRIC.THRESHOLD_PACE)
        ]

    def test_a_worse_later_day_emits_nothing(self):
        ftp, pace = self._values(
            {1: (date(2026, 1, 1), 200.0, 4.0), 2: (date(2026, 2, 1), 190.0, 3.2), 3: (date(2026, 3, 1), 220.0, 5.0)}
        )

        assert ftp == [(200, date(2026, 1, 1)), (220, date(2026, 3, 1))]
        assert pace == [(250, date(2026, 1, 1)), (200, date(2026, 3, 1))]

    def test_an_equal_day_years_later_emits_nothing(self):
        ftp, pace = self._values({1: (date(2021, 1, 1), 200.0, 4.0), 2: (date(2026, 1, 1), 200.0, 4.0)})

        assert ftp == [(200, date(2021, 1, 1))]
        assert pace == [(250, date(2021, 1, 1))]

    def test_the_days_are_walked_oldest_first_whatever_the_order_given(self):
        ftp, pace = self._values(
            {3: (date(2026, 3, 1), 210.0, 4.5), 1: (date(2026, 1, 1), 200.0, 4.0), 2: (date(2026, 2, 1), 220.0, 5.0)}
        )

        assert ftp == [(200, date(2026, 1, 1)), (220, date(2026, 2, 1))]
        assert pace == [(250, date(2026, 1, 1)), (200, date(2026, 2, 1))]


def _max_hr(refs, heart_rates, entered=(), *, seen=(), max_hr_estimate=None):
    """The max heart rates detected, as values and days, from one heart rate per activity number."""
    rows = _detect(
        refs,
        {number: _peaks(heart_rate_5s=heart_rate) for number, heart_rate in heart_rates.items()},
        entered,
        max_hr_estimate=max_hr_estimate,
        seen=[_peaks(heart_rate_5s=heart_rate) for heart_rate in seen],
    )
    return [(row.value, row.effective_from) for row in _of(rows, _METRIC.MAX_HR)]


class TestAHeartRateIsConfirmedByAnotherActivity:
    def test_an_activity_alone_sets_nothing(self):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(heart_rate_5s=190.0, heart_rate_60m=170.0)}) == []

    @pytest.mark.parametrize("value", [177, 180, 183])
    def test_one_at_most_3_bpm_from_an_earlier_one_counts_and_takes_its_own_day(self, value):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))]
        peaks = {1: _peaks(heart_rate_5s=180.0, heart_rate_60m=180.0)}

        rows = _detect(refs, {**peaks, 2: _peaks(heart_rate_5s=value, heart_rate_60m=value)})

        assert rows == [
            _row(_METRIC.MAX_HR, None, value, date(2026, 2, 1), 2),
            _row(_METRIC.THRESHOLD_HR, _SPORT.RUN, value, date(2026, 2, 1), 2),
        ]

    @pytest.mark.parametrize("value", [176, 184])
    def test_one_4_bpm_from_the_only_earlier_one_does_not_count(self, value):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))]

        assert _max_hr(refs, {1: 180.0, 2: value}) == []

    @pytest.mark.parametrize("source", [_SOURCE.WRIST, _SOURCE.MIXED, None])
    def test_an_external_one_is_not_confirmed_by_another_source(self, source):
        refs = [_ref(1, date(2026, 1, 1), source=source), _ref(2, date(2026, 2, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 180.0, 2: 180.0}) == []

    @pytest.mark.parametrize("source", [_SOURCE.WRIST, _SOURCE.MIXED, None])
    def test_any_source_is_confirmed_by_an_external_one(self, source):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.EXTERNAL), _ref(2, date(2026, 2, 1), source=source)]

        assert _max_hr(refs, {1: 180.0, 2: 180.0}) == [(180, date(2026, 2, 1))]

    @pytest.mark.parametrize(
        ("first", "second"), [(_SOURCE.WRIST, _SOURCE.MIXED), (_SOURCE.MIXED, None), (None, _SOURCE.WRIST)]
    )
    def test_the_wrist_a_mixed_and_an_unknown_source_confirm_each_other(self, first, second):
        refs = [_ref(1, date(2026, 1, 1), source=first), _ref(2, date(2026, 2, 1), source=second)]

        assert _max_hr(refs, {1: 180.0, 2: 180.0}) == [(180, date(2026, 2, 1))]

    def test_two_on_the_same_day_do_not_confirm_each_other(self):
        assert _max_hr([_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))], {1: 180.0, 2: 181.0}) == []

    def test_two_of_different_sources_on_the_same_day_do_not_confirm_each_other(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.EXTERNAL), _ref(2, date(2026, 1, 1), source=_SOURCE.WRIST)]

        assert _max_hr(refs, {1: 180.0, 2: 181.0}) == []

    def test_one_that_set_nothing_on_the_day_of_an_entered_value_confirms_a_later_one(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))]
        entered = [_entered(_METRIC.MAX_HR, None, date(2026, 1, 1), value=170)]

        assert _max_hr(refs, {1: 180.0, 2: 180.0}, entered) == [(180, date(2026, 2, 1))]

    def test_another_sport_does_not_confirm_a_threshold_heart_rate(self):
        refs = [_ref(1, date(2026, 1, 1), _TYPE.RIDE), _ref(2, date(2026, 2, 1))]

        assert _detect(refs, {1: _peaks(heart_rate_60m=150.0), 2: _peaks(heart_rate_60m=150.0)}) == []


class TestOnlyTheBestHeartRateOfADayCounts:
    def test_a_confirmed_one_below_an_unconfirmed_one_of_the_same_day_sets_nothing(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))]

        assert _max_hr(refs, {1: 210.0, 2: 180.0}, seen=[180.0]) == []

    def test_one_below_the_best_of_its_day_does_not_confirm_a_later_one(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1)), _ref(3, date(2026, 2, 1))]

        assert _max_hr(refs, {1: 190.0, 2: 170.0, 3: 170.0}) == []

    def test_one_below_the_best_of_a_day_with_an_entered_value_does_not_confirm_a_later_one(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1)), _ref(3, date(2026, 2, 1))]
        entered = [_entered(_METRIC.MAX_HR, None, date(2026, 1, 1), value=160)]

        assert _max_hr(refs, {1: 190.0, 2: 170.0, 3: 170.0}, entered) == []

    def test_the_best_of_a_day_confirms_a_later_one(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1)), _ref(3, date(2026, 2, 1))]

        assert _max_hr(refs, {1: 190.0, 2: 170.0, 3: 190.0}) == [(190, date(2026, 2, 1))]

    def test_a_ride_below_the_best_of_its_day_does_not_confirm_one_that_would_lower_the_threshold_heart_rate(self):
        refs = [
            _ref(1, date(2026, 1, 1), _TYPE.RIDE, _SOURCE.WRIST),
            _ref(2, date(2026, 2, 1), _TYPE.RIDE, _SOURCE.WRIST),
            _ref(3, date(2026, 3, 1), _TYPE.RIDE, _SOURCE.EXTERNAL),
            _ref(4, date(2026, 3, 1), _TYPE.RIDE, _SOURCE.EXTERNAL),
            _ref(5, date(2026, 4, 1), _TYPE.RIDE, _SOURCE.EXTERNAL),
        ]
        heart_rates = {1: 170.0, 2: 170.0, 3: 168.0, 4: 155.0, 5: 157.0}

        rows = _detect(refs, {number: _peaks(heart_rate_60m=heart_rate) for number, heart_rate in heart_rates.items()})

        assert rows == [_row(_METRIC.THRESHOLD_HR, _SPORT.BIKE, 170, date(2026, 2, 1), 2)]

    @pytest.mark.parametrize(
        ("higher", "lower"), [(_SOURCE.WRIST, _SOURCE.EXTERNAL), (_SOURCE.EXTERNAL, _SOURCE.WRIST)]
    )
    def test_one_of_another_level_does_not_stop_it_from_setting_the_value(self, higher, lower):
        refs = [_ref(1, date(2026, 1, 1), source=higher), _ref(2, date(2026, 1, 1), source=lower)]

        assert _max_hr(refs, {1: 195.0, 2: 180.0}, seen=[180.0]) == [(180, date(2026, 1, 1))]

    @pytest.mark.parametrize(
        ("higher", "lower"), [(_SOURCE.WRIST, _SOURCE.EXTERNAL), (_SOURCE.EXTERNAL, _SOURCE.WRIST)]
    )
    def test_one_of_another_level_does_not_stop_it_from_confirming_a_later_one(self, higher, lower):
        refs = [
            _ref(1, date(2026, 1, 1), source=higher),
            _ref(2, date(2026, 1, 1), source=lower),
            _ref(3, date(2026, 2, 1), source=lower),
        ]

        assert _max_hr(refs, {1: 195.0, 2: 180.0, 3: 180.0}) == [(180, date(2026, 2, 1))]

    def test_an_out_of_bounds_one_does_not_hide_it(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))]

        assert _max_hr(refs, {1: 255.0, 2: 180.0}, seen=[180.0]) == [(180, date(2026, 1, 1))]


class TestAHeartRateOfTheSameLevel:
    @pytest.mark.parametrize("source", [_SOURCE.EXTERNAL, _SOURCE.WRIST, _SOURCE.MIXED, None])
    def test_a_higher_one_replaces_the_value_and_a_lower_one_soon_after_does_not(self, source):
        refs = [
            _ref(3, date(2026, 3, 1), source=source),
            _ref(1, date(2026, 1, 1), source=source),
            _ref(2, date(2026, 2, 1), source=source),
        ]

        assert _max_hr(refs, {1: 180.0, 2: 182.0, 3: 181.0}, seen=[180.0]) == [
            (180, date(2026, 1, 1)),
            (182, date(2026, 2, 1)),
        ]

    def test_a_slightly_lower_one_replaces_the_value_once_it_has_aged_below_it(self):
        # 190 bpm is worth 188.6 after two years and 185.8 after six.
        refs = [_ref(1, date(2020, 6, 1)), _ref(2, date(2022, 6, 1)), _ref(3, date(2026, 6, 1))]

        assert _max_hr(refs, {1: 190.0, 2: 188.0, 3: 187.0}, seen=[190.0]) == [
            (190, date(2020, 6, 1)),
            (187, date(2026, 6, 1)),
        ]

    def test_the_aged_value_is_not_rounded(self):
        # 190 bpm is worth 188.6 after two years: 189 is above it and would not be above 189.
        refs = [_ref(1, date(2020, 6, 1)), _ref(2, date(2022, 6, 1))]

        assert _max_hr(refs, {1: 190.0, 2: 189.0}, seen=[190.0]) == [
            (190, date(2020, 6, 1)),
            (189, date(2022, 6, 1)),
        ]

    def test_an_equal_one_on_a_later_day_takes_over_from_its_day(self):
        refs = [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))]

        assert _max_hr(refs, {1: 180.0, 2: 180.0}, seen=[180.0]) == [(180, date(2026, 1, 1)), (180, date(2026, 2, 1))]


class TestAHeartRateOfAHigherLevel:
    @pytest.mark.parametrize("source", [_SOURCE.WRIST, _SOURCE.MIXED, None])
    def test_at_91_percent_of_a_value_of_another_source_it_replaces_it(self, source):
        refs = [_ref(1, date(2026, 1, 1), source=source), _ref(2, date(2026, 2, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 200.0, 2: 182.0}, seen=[200.0, 182.0]) == [
            (200, date(2026, 1, 1)),
            (182, date(2026, 2, 1)),
        ]

    def test_at_89_percent_it_does_not(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 2, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 200.0, 2: 178.0}, seen=[200.0, 178.0]) == [(200, date(2026, 1, 1))]

    def test_the_share_is_of_the_aged_value(self):
        # 200 bpm is worth 195.6 after six years: 177 is 90% of it, and 88% of 200.
        refs = [_ref(1, date(2020, 6, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 6, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 200.0, 2: 177.0}, seen=[200.0, 177.0]) == [
            (200, date(2020, 6, 1)),
            (177, date(2026, 6, 1)),
        ]

    def test_an_unconfirmed_one_does_not_replace_it(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 2, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 200.0, 2: 190.0}, seen=[200.0]) == [(200, date(2026, 1, 1))]


class TestAHeartRateOfALowerLevel:
    @pytest.mark.parametrize("source", [_SOURCE.WRIST, _SOURCE.MIXED, None])
    def test_a_higher_one_does_not_replace_an_external_one_even_years_later(self, source):
        refs = [
            _ref(1, date(2020, 6, 1), source=_SOURCE.EXTERNAL),
            _ref(2, date(2020, 7, 1), source=source),
            _ref(3, date(2026, 6, 1), source=source),
        ]

        assert _max_hr(refs, {1: 180.0, 2: 195.0, 3: 195.0}, seen=[180.0, 195.0]) == [(180, date(2020, 6, 1))]

    def test_on_a_day_with_both_the_external_one_sets_the_value_alone(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 1, 1), source=_SOURCE.EXTERNAL)]

        assert _max_hr(refs, {1: 195.0, 2: 180.0}, seen=[180.0, 195.0]) == [(180, date(2026, 1, 1))]

    def test_on_a_day_whose_external_one_sets_nothing_it_may_set_the_value(self):
        refs = [
            _ref(1, date(2026, 1, 1), source=_SOURCE.WRIST),
            _ref(2, date(2026, 2, 1), source=_SOURCE.WRIST),
            _ref(3, date(2026, 2, 1), source=_SOURCE.EXTERNAL),
        ]

        assert _max_hr(refs, {1: 190.0, 2: 192.0, 3: 150.0}, seen=[190.0, 150.0]) == [
            (190, date(2026, 1, 1)),
            (192, date(2026, 2, 1)),
        ]


class TestTheThresholdHeartRateIsRankedAndAgedToo:
    @staticmethod
    def _threshold_hr(refs, heart_rates, *, seen):
        """The running threshold heart rates detected, as values and days, from one heart rate per activity number."""
        rows = _detect(
            refs,
            {number: _peaks(heart_rate_60m=heart_rate) for number, heart_rate in heart_rates.items()},
            seen=[_peaks(heart_rate_60m=heart_rate) for heart_rate in seen],
        )
        return [(row.value, row.effective_from) for row in _of(rows, _METRIC.THRESHOLD_HR, _SPORT.RUN)]

    def test_an_external_one_at_91_percent_of_a_wrist_one_replaces_it(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 2, 1), source=_SOURCE.EXTERNAL)]

        assert self._threshold_hr(refs, {1: 170.0, 2: 155.0}, seen=[170.0, 155.0]) == [
            (170, date(2026, 1, 1)),
            (155, date(2026, 2, 1)),
        ]

    def test_a_higher_wrist_one_does_not_replace_an_external_one(self):
        refs = [_ref(1, date(2026, 1, 1), source=_SOURCE.EXTERNAL), _ref(2, date(2026, 2, 1), source=_SOURCE.WRIST)]

        assert self._threshold_hr(refs, {1: 155.0, 2: 170.0}, seen=[155.0, 170.0]) == [(155, date(2026, 1, 1))]

    def test_a_slightly_lower_one_replaces_the_value_once_it_has_aged_below_it(self):
        # 170 bpm is worth 166.2 after six years.
        refs = [_ref(1, date(2020, 6, 1)), _ref(2, date(2026, 6, 1))]

        assert self._threshold_hr(refs, {1: 170.0, 2: 167.0}, seen=[170.0]) == [
            (170, date(2020, 6, 1)),
            (167, date(2026, 6, 1)),
        ]


@pytest.mark.parametrize("source", [_SOURCE.WRIST, _SOURCE.EXTERNAL])
class TestAHeartRateAfterAnEnteredValue:
    @pytest.mark.parametrize("entered_on", [date(2010, 1, 1), date(2025, 12, 1)])
    @pytest.mark.parametrize("value", [178.0, 180.0])
    def test_a_confirmed_one_not_above_it_sets_nothing_however_old_it_is(self, source, entered_on, value):
        entered = [_entered(_METRIC.MAX_HR, None, entered_on, value=180)]

        assert _max_hr([_ref(1, date(2026, 1, 1), source=source)], {1: value}, entered, seen=[value]) == []

    def test_a_confirmed_one_above_it_sets_the_value(self, source):
        entered = [_entered(_METRIC.MAX_HR, None, date(2025, 12, 1), value=180)]

        assert _max_hr([_ref(1, date(2026, 1, 1), source=source)], {1: 181.0}, entered, seen=[181.0]) == [
            (181, date(2026, 1, 1))
        ]

    def test_an_unconfirmed_one_above_it_sets_nothing(self, source):
        entered = [_entered(_METRIC.MAX_HR, None, date(2025, 12, 1), value=180)]

        assert _max_hr([_ref(1, date(2026, 1, 1), source=source)], {1: 190.0}, entered, seen=[180.0]) == []

    def test_it_is_measured_against_it_and_not_against_an_earlier_external_one(self, source):
        refs = [_ref(1, date(2025, 6, 1), source=_SOURCE.EXTERNAL), _ref(2, date(2026, 1, 1), source=source)]
        entered = [_entered(_METRIC.MAX_HR, None, date(2025, 12, 1), value=180)]

        assert _max_hr(refs, {1: 190.0, 2: 183.0}, entered, seen=[190.0, 183.0]) == [
            (190, date(2025, 6, 1)),
            (183, date(2026, 1, 1)),
        ]

    def test_one_below_it_sets_nothing_once_a_detected_value_has_replaced_it(self, source):
        refs = [_ref(1, date(2021, 1, 1), source=_SOURCE.WRIST), _ref(2, date(2026, 1, 1), source=source)]
        entered = [_entered(_METRIC.MAX_HR, None, date(2020, 12, 1), value=180)]

        assert _max_hr(refs, {1: 181.0, 2: 179.0}, entered, seen=[181.0]) == [(181, date(2021, 1, 1))]


class TestTheRunningThresholdHeartRateIsMeasuredOnTheRoad:
    def test_a_trail_run_above_it_does_not_set_it(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1), _TYPE.TRAIL_RUN)],
            {1: _peaks(heart_rate_60m=150.0), 2: _peaks(heart_rate_60m=165.0)},
            seen=[_peaks(heart_rate_60m=150.0), _peaks(heart_rate_60m=165.0)],
        )

        assert rows == [_row(_METRIC.THRESHOLD_HR, _SPORT.RUN, 150, date(2026, 1, 1), 1)]

    def test_a_trail_run_does_not_confirm_the_one_of_a_run(self):
        refs = [_ref(1, date(2026, 1, 1), _TYPE.TRAIL_RUN), _ref(2, date(2026, 2, 1))]

        assert _detect(refs, {1: _peaks(heart_rate_60m=160.0), 2: _peaks(heart_rate_60m=160.0)}) == []

    def test_a_trail_run_sets_and_confirms_a_max_heart_rate(self):
        refs = [_ref(number, date(2026, number, 1), _TYPE.TRAIL_RUN) for number in (1, 2)]

        assert _max_hr([*refs, _ref(3, date(2026, 3, 1))], {1: 180.0, 2: 180.0, 3: 183.0}) == [
            (180, date(2026, 2, 1)),
            (183, date(2026, 3, 1)),
        ]

    def test_a_trail_run_sets_the_power_and_the_pace(self):
        rows = _detect([_ref(1, date(2026, 1, 1), _TYPE.TRAIL_RUN)], {1: _peaks(power_20m=300.0, speed_45m=4.0)})

        assert [(row.metric, row.value) for row in rows] == [(_METRIC.FTP, 285), (_METRIC.THRESHOLD_PACE, 250)]

    def test_a_mountain_bike_ride_sets_the_cycling_one(self):
        refs = [_ref(number, date(2026, number, 1), _TYPE.MTB_RIDE) for number in (1, 2)]

        assert _detect(refs, {1: _peaks(heart_rate_60m=150.0), 2: _peaks(heart_rate_60m=150.0)}) == [
            _row(_METRIC.THRESHOLD_HR, _SPORT.BIKE, 150, date(2026, 2, 1), 2)
        ]


class TestADay:
    def test_takes_the_best_candidate_of_its_activities(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 1, 1))],
            {1: _peaks(heart_rate_5s=170.0), 2: _peaks(heart_rate_5s=180.0)},
            seen=[_peaks(heart_rate_5s=170.0), _peaks(heart_rate_5s=180.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 180, date(2026, 1, 1), 2)]

    def test_a_tie_goes_to_the_smallest_activity_id(self):
        rows = _detect(
            [_ref(7, date(2026, 1, 1)), _ref(3, date(2026, 1, 1)), _ref(9, date(2026, 1, 1))],
            {7: _peaks(heart_rate_5s=180.0), 3: _peaks(heart_rate_5s=180.0), 9: _peaks(heart_rate_5s=180.0)},
            seen=[_peaks(heart_rate_5s=180.0)],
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
            seen=[_peaks(heart_rate_5s=170.0), _peaks(heart_rate_5s=190.0)],
        )

        assert [row.value for row in _of(rows, _METRIC.MAX_HR)] == [170]

    def test_an_activity_without_peaks_is_skipped(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {2: _peaks(heart_rate_5s=170.0)},
            seen=[_peaks(heart_rate_5s=170.0)],
        )

        assert [row.activity_id for row in rows] == [_id(2)]

    def test_an_activity_with_peaks_that_hold_nothing_gives_nothing(self):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks()}) == []


class TestTheValue:
    @pytest.mark.parametrize(("peak", "expected"), [(170.49, 170), (170.5, 171), (170.51, 171)])
    def test_is_rounded_half_up(self, peak, expected):
        peaks = _peaks(heart_rate_5s=peak)

        rows = _detect([_ref(1, date(2026, 1, 1))], {1: peaks}, seen=[peaks])

        assert [row.value for row in rows] == [expected]

    @pytest.mark.parametrize("peak", [29.0, 251.0])
    def test_out_of_bounds_is_dropped(self, peak):
        peaks = _peaks(heart_rate_5s=peak)

        assert _detect([_ref(1, date(2026, 1, 1))], {1: peaks}, seen=[peaks]) == []

    def test_an_out_of_bounds_day_does_not_hide_a_valid_one(self):
        rows = _detect(
            [_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1))],
            {1: _peaks(heart_rate_5s=255.0), 2: _peaks(heart_rate_5s=180.0)},
            seen=[_peaks(heart_rate_5s=180.0)],
        )

        assert [row.value for row in rows] == [180]

    def test_a_pace_below_the_bounds_is_dropped(self):
        assert _detect([_ref(1, date(2026, 1, 1))], {1: _peaks(speed_45m=20.0)}) == []


_RUNS = (_ref(1, date(2026, 1, 1)), _ref(2, date(2026, 2, 1)), _ref(3, date(2026, 3, 1)))
_RUN_PEAKS = {1: _peaks(heart_rate_60m=150.0), 2: _peaks(heart_rate_60m=155.0), 3: _peaks(heart_rate_60m=160.0)}


def _run_values(entered):
    return [
        (row.value, row.effective_from)
        for row in _of(_detect(_RUNS, _RUN_PEAKS, entered, seen=_RUN_PEAKS.values()), _METRIC.THRESHOLD_HR, _SPORT.RUN)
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
            seen=[_peaks(heart_rate_5s=170.0), _peaks(heart_rate_5s=175.0), _peaks(heart_rate_5s=190.0)],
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
            seen=[_peaks(heart_rate_5s=183.0)],
        )

        assert _of(rows, _METRIC.MAX_HR) == [_row(_METRIC.MAX_HR, None, 183, date(2026, 2, 1), 1)]


def test_every_row_is_returned_by_metric_then_sport_then_date():
    refs = [
        _ref(1, date(2026, 1, 1)),
        _ref(2, date(2026, 2, 1), _TYPE.RIDE),
        _ref(3, date(2025, 1, 1)),
        _ref(4, date(2025, 1, 2), _TYPE.RIDE),
    ]
    peaks = {
        3: _peaks(heart_rate_5s=170.0, heart_rate_60m=150.0),
        4: _peaks(heart_rate_5s=180.0, heart_rate_60m=140.0),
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
