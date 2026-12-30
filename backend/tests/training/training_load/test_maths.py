"""Tests for the pure training load maths."""

import itertools
import math
from datetime import date, timedelta

import pytest

from modules.training.training_load import constants, maths

_DAY0 = date(2026, 1, 1)


def _day(n: int) -> date:
    return _DAY0 + timedelta(days=n)


class TestPowerLoad:
    def test_one_hour_at_ftp(self) -> None:
        assert maths.power_load(3600, 250, 250) == pytest.approx((100.0, 1.0))

    def test_two_hours_at_eighty_percent(self) -> None:
        assert maths.power_load(7200, 200, 250) == pytest.approx((128.0, 0.8))

    @pytest.mark.parametrize(("seconds", "power", "ftp"), [(0, 250, 250), (3600, 0, 250), (3600, 250, 0), (-1, 1, 1)])
    def test_none_when_a_precondition_fails(self, seconds: float, power: float, ftp: float) -> None:
        assert maths.power_load(seconds, power, ftp) is None


class TestSwimLoad:
    def test_one_hour_at_css(self) -> None:
        assert maths.swim_load(3600, 3600, 100) == pytest.approx((100.0, 1.0))

    def test_ninety_percent(self) -> None:
        load, intensity = maths.swim_load(3600, 3240, 100) or (0.0, 0.0)
        assert load == pytest.approx(72.9)
        assert intensity == pytest.approx(0.9)

    @pytest.mark.parametrize(("seconds", "distance", "css"), [(0, 100, 100), (3600, 0, 100), (3600, 100, 0)])
    def test_none_when_a_precondition_fails(self, seconds: float, distance: float, css: float) -> None:
        assert maths.swim_load(seconds, distance, css) is None


class TestPaceLoad:
    def test_one_hour_at_threshold(self) -> None:
        assert maths.pace_load(3600, 1000 / 240, 240) == pytest.approx((100.0, 1.0))

    def test_slower_than_threshold(self) -> None:
        load, intensity = maths.pace_load(3600, 0.9 * 1000 / 240, 240) or (0.0, 0.0)
        assert intensity == pytest.approx(0.9)
        assert load == pytest.approx(81.0)

    @pytest.mark.parametrize(("seconds", "speed", "pace"), [(0, 4, 240), (3600, 0, 240), (3600, 4, 0)])
    def test_none_when_a_precondition_fails(self, seconds: float, speed: float, pace: float) -> None:
        assert maths.pace_load(seconds, speed, pace) is None


class TestHrss:
    #: The load of an hour at a max of 190 bpm, with a rest of 50, a threshold of 170 and the men's exponent.
    _HOUR_AT_MAX = 153.485574

    @pytest.mark.parametrize("k", [constants.HRSS_K_MALE, constants.HRSS_K_FEMALE])
    def test_histogram_hour_at_lthr_is_100(self, k: float) -> None:
        result = maths.hrss_from_histogram(170, [3600.0], 3600, 50, 190, 170, k, None, 0.6)
        assert result == pytest.approx((100.0, None))

    @pytest.mark.parametrize("k", [constants.HRSS_K_MALE, constants.HRSS_K_FEMALE])
    def test_average_hour_at_lthr_is_100(self, k: float) -> None:
        assert maths.hrss_from_average(3600, 170, 50, 190, 170, k, None) == pytest.approx((100.0, None))

    def test_histogram_sums_each_bpm(self) -> None:
        k = constants.HRSS_K_MALE
        half = maths.hrss_from_histogram(168, [1800.0, 0.0, 1800.0], 3600, 50, 190, 170, k, None, 0.6)
        assert half is not None
        first = maths.hrss_from_average(1800, 168, 50, 190, 170, k, None)
        second = maths.hrss_from_average(1800, 170, 50, 190, 170, k, None)
        assert first is not None
        assert second is not None
        assert half[0] == pytest.approx(first[0] + second[0])

    def test_below_rest_clamps_to_zero_load(self) -> None:
        assert maths.hrss_from_average(3600, 40, 50, 190, 170, 1.92, None) == pytest.approx((0.0, None))

    def test_above_max_clamps_to_one(self) -> None:
        k = 1.92
        above = maths.hrss_from_average(3600, 220, 50, 190, 170, k, None)
        at_max = maths.hrss_from_average(3600, 190, 50, 190, 170, k, None)
        assert above is not None
        assert above == pytest.approx(at_max)
        expected = 100 * math.exp(k) / (((170 - 50) / 140) * math.exp(k * (170 - 50) / 140))
        assert above[0] == pytest.approx(expected)

    def test_histogram_clamps_each_bin(self) -> None:
        result = maths.hrss_from_histogram(30, [3600.0], 3600, 50, 190, 170, 1.92, None, 0.6)
        assert result == pytest.approx((0.0, None))

    def test_female_k_differs(self) -> None:
        male = maths.hrss_from_average(3600, 150, 50, 190, 170, constants.HRSS_K_MALE, None)
        female = maths.hrss_from_average(3600, 150, 50, 190, 170, constants.HRSS_K_FEMALE, None)
        assert male is not None
        assert female is not None
        assert male[0] != pytest.approx(female[0])

    @pytest.mark.parametrize(("rest", "max_hr", "lthr"), [(60, 60, 55), (60, 50, 55), (50, 190, 50), (50, 190, 40)])
    def test_none_when_thresholds_are_inconsistent(self, rest: float, max_hr: float, lthr: float) -> None:
        assert maths.hrss_from_average(3600, 150, rest, max_hr, lthr, 1.92, None) is None
        assert maths.hrss_from_histogram(150, [3600.0], 3600, rest, max_hr, lthr, 1.92, None, 0.6) is None

    def test_average_none_without_time(self) -> None:
        assert maths.hrss_from_average(0, 150, 50, 190, 170, 1.92, None) is None

    def test_histogram_none_when_empty(self) -> None:
        assert maths.hrss_from_histogram(150, [], 3600, 50, 190, 170, 1.92, None, 0.6) is None

    @pytest.mark.parametrize(
        ("seconds", "recorded"), [([0.0, 0.0], 0.0), ([0.0, 0.0], 3600.0), ([0.0, 3600.0], 3600.0)]
    )
    def test_histogram_none_when_no_second_counts(self, seconds: list[float], recorded: float) -> None:
        assert maths.hrss_from_histogram(198, seconds, recorded, 50, 190, 170, 1.92, 198.0, 0.0) is None

    def test_recorded_time_without_a_heart_rate_counts_at_the_rate_of_the_rest(self) -> None:
        result = maths.hrss_from_histogram(170, [2400.0], 3600, 50, 190, 170, 1.92, None, 0.6)
        assert result == pytest.approx((100.0, None))

    def test_a_recorded_time_shorter_than_the_histogram_lowers_nothing(self) -> None:
        result = maths.hrss_from_histogram(170, [3600.0], 3000, 50, 190, 170, 1.92, None, 0.6)
        assert result == pytest.approx((100.0, None))

    def test_a_recorded_time_shorter_than_the_seconds_under_the_bound_lowers_nothing(self) -> None:
        seconds = [3000.0] + [0.0] * 29 + [600.0]
        result = maths.hrss_from_histogram(170, seconds, 2900, 50, 190, 170, 1.92, 198.0, 0.6)
        assert result == pytest.approx((3000 / 36, None))

    @pytest.mark.parametrize(
        ("highest_hr", "share_of_the_last_bin"),
        [
            pytest.param(170.0, 0.25, id="the last bin is on the bound"),
            pytest.param(169.0, 0.0, id="the last bin is one bpm above the bound"),
            pytest.param(169.5, 0.0, id="the last bin is half a bpm above the bound"),
            pytest.param(None, 0.25, id="no bound"),
        ],
    )
    def test_the_seconds_above_the_bound_count_at_the_rate_of_the_rest(
        self, highest_hr: float | None, share_of_the_last_bin: float
    ) -> None:
        hour_at_169 = maths.hrss_from_average(3600, 169, 50, 190, 170, 1.92, None)
        assert hour_at_169 is not None
        result = maths.hrss_from_histogram(169, [2700.0, 900.0], 3600, 50, 190, 170, 1.92, highest_hr, 0.6)
        expected = (1 - share_of_the_last_bin) * hour_at_169[0] + share_of_the_last_bin * 100
        assert result == pytest.approx((expected, None))

    def test_a_bin_between_the_max_and_the_bound_counts_at_the_max(self) -> None:
        result = maths.hrss_from_histogram(194, [3600.0], 3600, 50, 190, 170, 1.92, 198.0, 0.6)
        assert result == pytest.approx((self._HOUR_AT_MAX, None))

    def test_seconds_far_above_the_bound_do_not_raise_the_rate_of_the_rest(self) -> None:
        seconds = [3000.0] + [0.0] * 29 + [600.0]
        result = maths.hrss_from_histogram(170, seconds, 3600, 50, 190, 170, 1.92, 198.0, 0.6)
        assert result == pytest.approx((100.0, None))

    @pytest.mark.parametrize("seconds", [[2160.0, 1440.0], [2160.0]])
    def test_exactly_the_smallest_share_of_the_recorded_time_gives_the_load_of_all_of_it(
        self, seconds: list[float]
    ) -> None:
        result = maths.hrss_from_histogram(198, seconds, 3600, 50, 190, 170, 1.92, 198.0, 0.6)
        assert result == pytest.approx((self._HOUR_AT_MAX, None))

    @pytest.mark.parametrize("seconds", [[2159.0, 1441.0], [2159.0], [0.0, 3600.0]])
    def test_none_when_less_than_the_smallest_share_counts(self, seconds: list[float]) -> None:
        assert maths.hrss_from_histogram(198, seconds, 3600, 50, 190, 170, 1.92, 198.0, 0.6) is None

    def test_the_share_is_of_the_recorded_time_and_not_of_the_histogram(self) -> None:
        # A heart rate over 70 % of the hour, a fifth of it above the bound: 56 % of the hour counts.
        seconds = [2016.0, 504.0]
        assert maths.hrss_from_histogram(198, seconds, 3600, 50, 190, 170, 1.92, 198.0, 0.6) is None
        assert maths.hrss_from_histogram(198, seconds, 3600, 50, 190, 170, 1.92, 199.0, 0.6) is not None

    def test_the_share_is_of_a_recorded_time_shorter_than_the_histogram(self) -> None:
        # 1900 s count: 63 % of the recorded time, 53 % of the histogram.
        seconds = [1900.0] + [0.0] * 29 + [1700.0]
        result = maths.hrss_from_histogram(170, seconds, 3000, 50, 190, 170, 1.92, 198.0, 0.6)
        assert result == pytest.approx((3000 / 36, None))

    @pytest.mark.parametrize(("average_hr", "highest_hr"), [(199, 198.0), (198, 197.5)])
    def test_none_when_the_average_is_above_the_bound(self, average_hr: float, highest_hr: float) -> None:
        assert maths.hrss_from_average(3600, average_hr, 50, 190, 170, 1.92, highest_hr) is None

    def test_an_average_on_the_bound_counts_at_the_max(self) -> None:
        result = maths.hrss_from_average(3600, 198, 50, 190, 170, 1.92, 198.0)
        assert result == pytest.approx((self._HOUR_AT_MAX, None))


class TestUsualRate:
    def test_the_median(self) -> None:
        assert maths.usual_rate([90.0, 40.0, 60.0, 50.0]) == 55.0

    def test_none_with_too_few_rates(self) -> None:
        assert maths.usual_rate([50.0] * (constants.USUAL_MIN_ACTIVITIES - 1)) is None


class TestRpeRate:
    #: Ten points on the line ``hourly load = 2 * rpe - 20``.
    _RPES = tuple(range(10, 101, 10))
    _LOADS = tuple(2.0 * rpe - 20 for rpe in _RPES)

    def test_the_line_is_read_at_the_perceived_exertion(self) -> None:
        assert maths.rpe_rate(self._RPES, self._LOADS, 55) == pytest.approx(90.0)

    def test_the_least_squares_line_of_scattered_points(self) -> None:
        # Two levels: the line goes through the mean of each, 50 at 40 and 100 at 80.
        rpes = [40] * 5 + [80] * 5
        loads = [40.0, 45.0, 50.0, 55.0, 60.0, 90.0, 95.0, 100.0, 105.0, 110.0]

        assert maths.rpe_rate(rpes, loads, 60) == pytest.approx(75.0)

    def test_none_with_too_few_activities(self) -> None:
        assert maths.rpe_rate(self._RPES[:-1], self._LOADS[:-1], 55) is None
        assert len(self._RPES) == constants.RPE_MIN_ACTIVITIES

    def test_none_with_a_single_level_of_perceived_exertion(self) -> None:
        assert maths.rpe_rate([60] * 10, self._LOADS, 60) is None

    @pytest.mark.parametrize("slope", [0.0, -1.0])
    def test_none_when_the_line_does_not_rise(self, slope: float) -> None:
        loads = [200.0 + slope * rpe for rpe in self._RPES]

        assert maths.rpe_rate(self._RPES, loads, 50) is None

    @pytest.mark.parametrize(("rpe", "positive"), [(9, False), (10, False), (11, True)])
    def test_none_unless_the_load_is_above_zero_at_the_perceived_exertion(self, rpe: int, positive: bool) -> None:
        assert (maths.rpe_rate(self._RPES, self._LOADS, rpe) is not None) is positive


class TestDailySeries:
    def test_constant_load_converges(self) -> None:
        loads = {_day(n): 100.0 for n in range(100)}
        series = maths.daily_series(loads, _DAY0, _DAY0, _day(99))
        assert len(series) == 100
        assert series[41].fitness == pytest.approx(100 * (1 - math.exp(-42 / 42)))
        assert series[41].fitness == pytest.approx(63.212, abs=1e-3)
        assert series[9].fatigue == pytest.approx(100 * (1 - math.exp(-10 / 7)))

    def test_single_activity(self) -> None:
        series = maths.daily_series({_DAY0: 100.0}, _DAY0, _DAY0, _day(1))
        assert series[0].date == _DAY0
        assert series[0].load == 100.0
        assert series[0].fitness == pytest.approx(2.3528, abs=1e-4)
        assert series[0].fatigue == pytest.approx(13.3122, abs=1e-4)
        assert series[0].form == 0.0
        assert series[1].form == pytest.approx(-10.9594, abs=1e-4)
        assert series[1].fitness == pytest.approx(series[0].fitness * math.exp(-1 / 42))
        assert series[1].load == 0.0

    def test_rest_days_decay(self) -> None:
        series = maths.daily_series({_DAY0: 100.0}, _DAY0, _DAY0, _day(30))
        assert all(day.load == 0.0 for day in series[1:])
        assert all(a.fitness > b.fitness for a, b in itertools.pairwise(series))
        assert all(a.fatigue > b.fatigue for a, b in itertools.pairwise(series))

    def test_form_uses_previous_day(self) -> None:
        loads = {_day(0): 50.0, _day(1): 80.0, _day(3): 120.0}
        series = maths.daily_series(loads, _DAY0, _DAY0, _day(5))
        for prev, day in itertools.pairwise(series):
            assert day.form == pytest.approx(prev.fitness - prev.fatigue)

    def test_window_mid_series_matches_full_slice(self) -> None:
        loads = {_day(n): float(10 + (n * 7) % 40) for n in range(0, 120, 2)}
        full = maths.daily_series(loads, _DAY0, _DAY0, _day(119))
        window = maths.daily_series(loads, _DAY0, _day(50), _day(80))
        assert window == full[50:81]

    def test_window_before_first_day_is_zeros(self) -> None:
        first = _day(10)
        series = maths.daily_series({first: 100.0}, first, _day(5), _day(12))
        assert [day.date for day in series] == [_day(n) for n in range(5, 13)]
        for day in series[:5]:
            assert (day.load, day.fitness, day.fatigue, day.form) == (0.0, 0.0, 0.0, 0.0)
        assert series[5].fitness == pytest.approx(2.3528, abs=1e-4)
        assert series[5].form == 0.0
        assert series[6].form == pytest.approx(-10.9594, abs=1e-4)

    def test_start_equals_end(self) -> None:
        loads = {_day(0): 100.0, _day(1): 100.0}
        series = maths.daily_series(loads, _DAY0, _day(1), _day(1))
        full = maths.daily_series(loads, _DAY0, _DAY0, _day(1))
        assert series == [full[1]]

    def test_end_before_start_is_empty(self) -> None:
        assert maths.daily_series({}, _DAY0, _day(5), _day(4)) == []
