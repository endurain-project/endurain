"""Tests for the published activity metric computations.

The stream maths moved out of the activities core, then out of the parser
package once the Strava adapter needed it too — it is a module-level surface now.
"""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from geopy.distance import geodesic

import modules.activities.computation as activities_computation
from modules.activities.computation import (
    best_normalized_power,
    best_window_mean,
    best_windows,
    calculate_pace_from_duration,
    continuous_segments,
    double_step_cadence,
    fastest_windows,
    normalized_power,
    time_weighted_mean,
)


class TestCalculatePaceFromDuration:
    def test_returns_zero_when_distance_zero(self):
        assert calculate_pace_from_duration(distance=0, duration_seconds=600) == 0

    def test_returns_zero_when_duration_non_positive(self):
        assert calculate_pace_from_duration(distance=5000, duration_seconds=0) == 0
        assert calculate_pace_from_duration(distance=5000, duration_seconds=-10) == 0

    def test_calculates_pace_correctly(self):
        result = calculate_pace_from_duration(distance=10000, duration_seconds=3600)
        assert result == 3600.0 / 10000

    def test_calculates_pace_with_fractional_duration(self):
        result = calculate_pace_from_duration(distance=5000, duration_seconds=1500)
        assert result == 1500.0 / 5000


class TestRunningCadenceNormalization:
    def test_double_step_cadence_folds_fractional(self):
        # (85 + 0.328125) * 2 = 170.66 -> 171.
        assert double_step_cadence(85, 0.328125) == 171
        assert double_step_cadence(93, 0.0) == 186
        assert double_step_cadence(90) == 180
        assert double_step_cadence(85, None) == 170
        assert double_step_cadence(None) is None


class TestPauseThresholdSeconds:
    """Test suite for pause_threshold_seconds."""

    def test_dense_track_uses_the_minimum(self):
        """1 s sampling keeps the minimum threshold."""
        t = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
        times = [t + timedelta(seconds=i) for i in range(10)]
        assert (
            activities_computation.pause_threshold_seconds(times)
            == activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS
        )

    def test_sparse_track_scales_with_the_median_interval(self):
        """30 s sampling raises the threshold to three intervals."""
        t = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
        times = [t + timedelta(seconds=30 * i) for i in range(10)]
        assert activities_computation.pause_threshold_seconds(times) == 90.0

    def test_long_pauses_do_not_move_the_median(self):
        """Two 600 s pauses in a 1 s track keep the minimum threshold."""
        t = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
        offsets = [*range(10), 610, 611, 612, 1212, 1213, 1214]
        times = [t + timedelta(seconds=s) for s in offsets]
        assert (
            activities_computation.pause_threshold_seconds(times)
            == activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS
        )

    def test_no_positive_gap_uses_the_minimum(self):
        """Empty, single or duplicate timestamps fall back to the minimum."""
        t = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
        assert (
            activities_computation.pause_threshold_seconds([])
            == activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS
        )
        assert (
            activities_computation.pause_threshold_seconds([t, t])
            == activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS
        )

    def test_too_few_gaps_use_the_minimum(self):
        """A single 300 s gap is a pause, not a sampling interval."""
        t = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
        times = [t, t + timedelta(seconds=300)]
        assert (
            activities_computation.pause_threshold_seconds(times)
            == activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS
        )


class TestHeldSeconds:
    def test_each_sample_holds_the_time_to_the_next_and_the_last_holds_nothing(self):
        assert activities_computation.held_seconds([0.0, 1.0, 3.0, 6.0], 15.0).tolist() == [1.0, 2.0, 3.0, 0.0]

    def test_a_gap_over_the_threshold_is_capped_at_it(self):
        assert activities_computation.held_seconds([0.0, 100.0, 101.0], 15.0).tolist() == [15.0, 1.0, 0.0]

    def test_samples_on_one_instant_share_its_time_equally(self):
        assert activities_computation.held_seconds([0.0, 0.0, 2.0, 2.0], 15.0).tolist() == [1.0, 1.0, 0.0, 0.0]

    def test_a_single_instant_and_no_samples_hold_nothing(self):
        assert activities_computation.held_seconds([5.0, 5.0], 15.0).tolist() == [0.0, 0.0]
        assert activities_computation.held_seconds([], 15.0).tolist() == []


class TestTimeWeightedMean:
    def test_uniform_sampling_equals_the_plain_mean(self):
        times = [float(i) for i in range(11)]
        values = [100.0, 110.0, 120.0, 130.0, 140.0, 150.0, 160.0, 170.0, 180.0, 190.0, 200.0]

        # The last sample weighs nothing: the mean of the first ten.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx(sum(values[:-1]) / 10)

    def test_a_held_value_weighs_the_time_it_was_held(self):
        # Smart recording: ten samples at 1 s of 100, then 200 held for 10 s before the next sample.
        times = [float(i) for i in range(11)] + [20.0]
        values = [100.0] * 10 + [200.0, 0.0]

        # (10 * 1 * 100 + 10 * 200) / 20 = 150, not the sample mean of about 109.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx(150.0)

    def test_a_gap_longer_than_the_threshold_weighs_only_the_threshold(self):
        times = [0.0, 10.0, 1000.0]
        values = [100.0, 200.0, 0.0]

        # 100 weighs 10 s; 200 weighs 15 s (its 990 s gap capped); the last sample weighs nothing.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx((100 * 10 + 200 * 15) / 25)

    def test_none_values_leave_out_their_time(self):
        times = [0.0, 1.0, 2.0, 3.0, 4.0]
        values = [100.0, None, None, 200.0, 300.0]

        # 100 and 200 hold 1 s each; 300 is last.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx(150)

    def test_a_skipped_stretch_adds_to_no_sample(self):
        times = [0.0, 1.0, 100.0, 101.0]
        values = [100.0, None, 200.0, 300.0]

        # 100 and 200 hold 1 s each.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx(150)

    def test_a_single_sample_averages_to_itself(self):
        assert time_weighted_mean([5.0], [140.0], 15.0) == 140.0

    def test_a_single_kept_sample_averages_to_itself(self):
        assert time_weighted_mean([0.0, 1.0, 2.0], [None, 90.0, None], 15.0) == 90.0

    def test_no_values_gives_none(self):
        assert time_weighted_mean([], [], 15.0) is None
        assert time_weighted_mean([0.0, 1.0], [None, None], 15.0) is None

    def test_sub_second_steps_are_weighted_by_their_real_length(self):
        times = [0.0, 0.5, 2.0]
        values = [100.0, 200.0, 0.0]

        # 100 for 0.5 s, 200 for 1.5 s.
        assert time_weighted_mean(times, values, 15.0) == pytest.approx((100 * 0.5 + 200 * 1.5) / 2.0)

    def test_samples_sharing_an_instant_share_its_time_equally(self):
        # Two sensors' worth of samples on whole-second stamps: 0 and 3 at each second, each pair holding 1 s.
        times = [0.0, 0.0, 1.0, 1.0, 2.0]
        values = [0.0, 3.0, 0.0, 3.0, 9.0]

        assert time_weighted_mean(times, values, 15.0) == pytest.approx(1.5)

    def test_samples_all_on_one_instant_average_plainly(self):
        assert time_weighted_mean([5.0, 5.0, 5.0], [100.0, 200.0, 300.0], 15.0) == pytest.approx(200.0)


def _reference_normalized_power(watts: list[float]) -> float:
    """Return Coggan's NP of a 1 Hz power list in plain Python: 30-sample rolling mean, 4th-power mean, 4th root."""
    rolling = [sum(watts[i : i + 30]) / 30 for i in range(len(watts) - 29)]
    return (sum(w**4 for w in rolling) / len(rolling)) ** 0.25


def _on_off(seconds: int, on: float = 400.0, off: float = 100.0, period: int = 30) -> list[float]:
    return [on if (second // period) % 2 == 0 else off for second in range(seconds)]


def _per_second_normalized_power(times: list[float], values: list[float], max_gap: float) -> float | None:
    """Return NP the way it was first computed: an array with one cell per second of the held time axis."""
    instants, group = np.unique(np.array(times, dtype=float), return_inverse=True)
    means = np.bincount(group, weights=np.array(values, dtype=float)) / np.bincount(group)
    steps = np.diff(instants)
    held = np.append(np.where(steps <= max_gap, steps, 1.0), 1.0)
    elapsed = np.concatenate(([0.0], np.cumsum(held)))
    energy = np.concatenate(([0.0], np.cumsum(means * held)))
    whole_seconds = int(np.floor(elapsed[-1]))
    if whole_seconds < 30:
        return None
    seconds = np.diff(np.interp(np.arange(whole_seconds + 1, dtype=float), elapsed, energy))
    rolling = np.convolve(seconds, np.ones(30) / 30, mode="valid")
    return float(np.mean(rolling**4) ** 0.25)


class TestNormalizedPower:
    @pytest.mark.parametrize("seed", range(8))
    def test_irregular_times_give_what_a_per_second_resampling_gives(self, seed):
        rng = np.random.default_rng(seed)
        times = np.cumsum(rng.choice([0.0, 0.25, 1.0, 1.0, 3.0, 20.0, 90.0], size=400)).tolist()
        values = rng.uniform(0.0, 500.0, size=400).tolist()

        assert normalized_power(times, values, 15.0) == pytest.approx(
            _per_second_normalized_power(times, values, 15.0), rel=1e-9
        )

    def test_a_few_samples_far_apart_do_not_allocate_by_the_time_they_span(self):
        import tracemalloc

        times = [0.0, 1.0e7, 2.0e7, 3.0e7]
        tracemalloc.start()
        result = normalized_power(times, [100.0, 300.0, 100.0, 300.0], 1.0e8)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        assert result is not None and 100.0 < result < 300.0
        assert peak < 10_000_000

    def test_thirty_second_on_off_intervals_match_the_reference_and_the_plans_figure(self):
        watts = _on_off(600)

        result = normalized_power([float(i) for i in range(600)], watts, 15.0)

        assert result == pytest.approx(_reference_normalized_power(watts))
        # The plan's note quotes about 287.5 W for this ride.
        assert result == pytest.approx(287.5, abs=1.0)

    def test_steady_power_is_itself(self):
        assert normalized_power([float(i) for i in range(120)], [200.0] * 120, 15.0) == pytest.approx(200.0)

    def test_under_thirty_seconds_of_power_gives_none(self):
        assert normalized_power([float(i) for i in range(29)], [200.0] * 29, 15.0) is None
        assert normalized_power([], [], 15.0) is None
        assert normalized_power([0.0, 1.0], [None, None], 15.0) is None

    def test_exactly_thirty_seconds_give_one_window(self):
        assert normalized_power([float(i) for i in range(30)], [250.0] * 30, 15.0) == pytest.approx(250.0)

    def test_a_pause_leaves_the_result_unchanged(self):
        watts = _on_off(600)
        times = [float(i) for i in range(600)]
        paused_times = times[:300] + [t + 600.0 for t in times[300:]]

        assert normalized_power(paused_times, watts, 15.0) == pytest.approx(normalized_power(times, watts, 15.0))

    def test_smart_recording_equals_the_one_hertz_profile(self):
        watts = _on_off(600, period=30)
        # Samples only where the value changes, plus a 5 s heartbeat: each holds its value until the next.
        times = [float(i) for i in range(0, 600, 5)] + [599.0]
        values = [watts[int(t)] for t in times]

        assert normalized_power(times, values, 15.0) == pytest.approx(_reference_normalized_power(watts))

    def test_missing_power_is_left_out_with_its_time(self):
        # The None second is held by the previous sample, so it is the 1 Hz series with 200 W throughout.
        times = [float(i) for i in range(60)]
        values: list[float | None] = [200.0] * 60
        values[10] = None
        values[11] = None

        assert normalized_power(times, values, 15.0) == pytest.approx(200.0)

    def test_zeros_count(self):
        coasting = [250.0] * 60 + [0.0] * 60 + [250.0] * 60
        steady = [250.0] * 180

        with_zeros = normalized_power([float(i) for i in range(180)], coasting, 15.0)

        assert with_zeros == pytest.approx(_reference_normalized_power(coasting))
        assert with_zeros < normalized_power([float(i) for i in range(180)], steady, 15.0)

    def test_sub_second_samples_hold_the_latest_value_at_each_whole_second(self):
        # Four samples per second; every second holds the latest sample at or before it: 100 W, then 300 W.
        times = [i * 0.25 for i in range(480)]
        values = [100.0 if t < 60.0 else 300.0 for t in times]

        result = normalized_power(times, values, 15.0)

        reference = [100.0] * 60 + [300.0] * 60
        assert result == pytest.approx(_reference_normalized_power(reference))

    def test_sub_second_samples_within_a_second_are_averaged_by_their_time(self):
        # A 4 Hz power meter alternating 100 and 300 W: every second averages 200 W, none is one reading alone.
        times = [i * 0.25 for i in range(480)]
        values = [100.0 if i % 2 == 0 else 300.0 for i in range(480)]

        assert normalized_power(times, values, 15.0) == pytest.approx(200.0)

    def test_samples_on_one_instant_share_it_as_their_mean(self):
        times = [float(i // 2) for i in range(120)]
        values = [100.0, 300.0] * 60

        assert normalized_power(times, values, 15.0) == pytest.approx(200.0)

    def test_a_gap_longer_than_the_threshold_adds_no_seconds(self):
        # 20 s before a 100 s pause and 20 s after: 40 s of power, not 140.
        times = [float(i) for i in range(20)] + [float(i) + 120.0 for i in range(20)]

        assert normalized_power(times, [200.0] * 40, 15.0) == pytest.approx(200.0)
        assert normalized_power(times[:20] + times[20:29], [200.0] * 29, 15.0) is None


class TestContinuousSegments:
    def test_splits_where_the_gap_is_above_max_gap(self):
        times = [0.0, 1.0, 2.0, 20.0, 21.0, 50.0]

        assert continuous_segments(times, 15.0) == [slice(0, 3), slice(3, 5), slice(5, 6)]

    def test_keeps_a_gap_equal_to_max_gap_in_one_segment(self):
        assert continuous_segments([0.0, 15.0, 30.0], 15.0) == [slice(0, 3)]

    def test_returns_no_segment_for_empty_input(self):
        assert continuous_segments([], 15.0) == []

    def test_single_instant_is_one_segment(self):
        assert continuous_segments([5.0], 15.0) == [slice(0, 1)]


class TestBestWindowMean:
    def test_constant_series_is_that_value(self):
        times = [float(i) for i in range(61)]

        assert best_window_mean(times, [150.0] * 61, 20.0) == pytest.approx(150.0)

    def test_step_series_best_window_sits_inside_the_high_step(self):
        assert best_window_mean([0.0, 60.0, 120.0], [100.0, 200.0, 200.0], 30.0) == pytest.approx(200.0)

    def test_step_series_straddling_window_starts_where_the_high_step_fills_most(self):
        # [30, 120] holds 30 s of 100 and 60 s of 200: (3000 + 12000) / 90.
        result = best_window_mean([0.0, 60.0, 120.0], [100.0, 200.0, 200.0], 90.0)

        assert result == pytest.approx(15000.0 / 90.0)

    def test_ramp_best_window_is_the_last_one(self):
        # Each value holds one second, so [6, 10] holds 6, 7, 8 and 9.
        times = [float(i) for i in range(11)]

        assert best_window_mean(times, [float(i) for i in range(11)], 4.0) == pytest.approx(7.5)

    def test_irregular_sub_second_sampling(self):
        # Holds: 10 over [0, 0.5], 30 over [0.5, 2], 20 over [2, 3]. The window [0.5, 2.5] holds
        # 1.5 s of 30 and 0.5 s of 20: 55 / 2; [0, 2] gives 25 and [1, 3] gives 25.
        result = best_window_mean([0.0, 0.5, 2.0, 3.0], [10.0, 30.0, 20.0, 0.0], 2.0)

        assert result == pytest.approx(27.5)

    def test_window_as_long_as_the_segment_is_its_mean(self):
        assert best_window_mean([0.0, 10.0, 20.0], [100.0, 300.0, 0.0], 20.0) == pytest.approx(200.0)

    def test_returns_none_below_the_window(self):
        assert best_window_mean([0.0, 1.0, 2.0, 3.0, 4.0, 5.0], [1.0] * 6, 10.0) is None
        assert best_window_mean([], [], 10.0) is None

    def test_samples_sharing_an_instant_are_averaged(self):
        # The two samples at 0 average 200, held over [0, 10].
        assert best_window_mean([0.0, 0.0, 10.0], [100.0, 300.0, 0.0], 10.0) == pytest.approx(200.0)


class TestBestWindows:
    def test_returns_the_mean_and_where_each_window_starts(self):
        # Holds 10 over [0, 0.5], 30 over [0.5, 2], 20 over [2, 3]; times that do not start at 0 count from the first.
        result = best_windows([7.0, 7.5, 9.0, 10.0], [10.0, 30.0, 20.0, 0.0], [2.0, 3.0, 5.0])

        assert result[0] == pytest.approx((27.5, 0.5))
        assert result[1] == pytest.approx((70.0 / 3, 0.0))
        assert result[2] is None

    def test_the_earliest_of_equal_windows_is_returned(self):
        assert best_windows([0.0, 10.0, 20.0, 30.0], [5.0, 5.0, 5.0, 5.0], [10.0]) == [(5.0, 0.0)]

    def test_no_samples_have_no_window(self):
        assert best_windows([], [], [5.0, 60.0]) == [None, None]


class TestFastestWindows:
    def test_searches_the_windows_that_start_at_a_sample(self):
        [window] = fastest_windows([0.0, 30.0, 60.0], [0.0, 300.0, 450.0], [400.0])

        assert window == pytest.approx((0.0, 50.0))

    def test_searches_the_windows_that_end_at_a_sample(self):
        [window] = fastest_windows([0.0, 30.0, 60.0], [0.0, 150.0, 450.0], [400.0])

        assert window == pytest.approx((10.0, 60.0))

    def test_answers_each_reach_in_the_order_given(self):
        result = fastest_windows([0.0, 10.0], [100.0, 200.0], [101.0, 100.0, 50.0])

        assert result[0] is None
        assert result[1] == pytest.approx((0.0, 10.0))
        assert result[2] == pytest.approx((0.0, 5.0))

    def test_a_distance_that_goes_back_is_held(self):
        [window] = fastest_windows([0.0, 10.0, 20.0, 30.0], [0.0, 100.0, 50.0, 150.0], [150.0])

        assert window == pytest.approx((0.0, 30.0))

    def test_samples_sharing_an_instant_take_its_mean_and_the_ends_their_own_value(self):
        # The curve is (0 s, 0 m), (1 s, 15 m), (2 s, 40 m), so the 30 m ending at 2 s start 10 m into the first second.
        [window] = fastest_windows([0.0, 0.0, 1.0, 1.0, 2.0, 2.0], [0.0, 5.0, 10.0, 20.0, 30.0, 40.0], [30.0])

        assert window == pytest.approx((2 / 3, 2.0))

    def test_no_time_holds_no_window(self):
        assert fastest_windows([], [], [1.0]) == [None]
        assert fastest_windows([3.0, 3.0], [0.0, 500.0], [1.0]) == [None]


class TestBestNormalizedPower:
    def test_constant_power_is_that_power(self):
        times = [float(i) for i in range(301)]

        assert best_normalized_power(times, [220.0] * 301, 120) == pytest.approx(220.0)

    def test_picks_the_harder_hour_of_two(self):
        times = [float(i) for i in range(7201)]
        watts = [150.0] * 3600 + [250.0] * 3601

        assert best_normalized_power(times, watts, 3600) == pytest.approx(250.0)

    def test_picks_the_harder_hour_when_it_comes_first(self):
        times = [float(i) for i in range(7201)]
        watts = [250.0] * 3601 + [150.0] * 3600

        assert best_normalized_power(times, watts, 3600) == pytest.approx(250.0)

    def test_window_as_long_as_the_segment_is_the_normalized_power_of_its_held_seconds(self):
        # 121 instants hold 120 s, the last holding nothing, so the series is the first 120 values.
        watts = _on_off(121)

        result = best_normalized_power([float(i) for i in range(121)], watts, 120)

        assert result == pytest.approx(_reference_normalized_power(watts[:120]))

    def test_returns_none_below_the_window(self):
        assert best_normalized_power([float(i) for i in range(100)], [200.0] * 100, 120) is None
        assert best_normalized_power([], [], 120) is None


def _gain_and_loss(times, values) -> tuple[float, float]:
    """Return the activity gain and loss of a series: the sums of its per-sample counts."""
    smoothed = activities_computation.smooth_elevation(times, values)
    gains, losses = activities_computation.elevation_steps(smoothed)
    return sum(gains), sum(losses)


class TestSmoothElevation:
    """A centred 10 s time-window mean."""

    def test_at_one_hertz_each_sample_averages_every_sample_within_five_seconds(self):
        times = [float(t) for t in range(21)]
        values = [0.0 if t < 10 else 11.0 for t in range(21)]

        smoothed = activities_computation.smooth_elevation(times, values)

        # 5 s to 15 s: five samples of 0 and six of 11.
        assert smoothed[10] == pytest.approx(6.0)
        assert smoothed[0] == pytest.approx(0.0)

    def test_a_sample_six_seconds_away_is_outside_the_window_at_one_hertz(self):
        smoothed = activities_computation.smooth_elevation([float(t) for t in range(7)], [0.0] * 6 + [10.0])

        assert smoothed[0] == pytest.approx(0.0)

    def test_sparse_sampling_widens_the_window_to_ten_samples(self):
        # One sample every 10 s: the window spans 100 s, ten sample gaps, as 10 s does at 1 Hz.
        times = [float(t) for t in range(0, 210, 10)]
        values = [0.0 if t < 100 else 11.0 for t in range(0, 210, 10)]

        smoothed = activities_computation.smooth_elevation(times, values)

        # 50 s to 150 s: five samples of 0 and six of 11.
        assert smoothed[10] == pytest.approx(6.0)

    def test_sub_second_samples_all_count_in_the_window(self):
        times = [i * 0.25 for i in range(81)]
        values = [100.0 + 2.0 * t for t in times]

        smoothed = activities_computation.smooth_elevation(times, values)

        # A line is its own centred mean away from the ends.
        assert smoothed[40] == pytest.approx(values[40])
        assert len(smoothed) == len(values)

    def test_the_result_does_not_depend_on_the_order_of_the_samples(self):
        times = [0.0, 1.0, 2.0, 3.0, 9.0, 10.0]
        values = [1.0, 5.0, 2.0, 8.0, 3.0, 4.0]
        order = [3, 0, 5, 1, 4, 2]

        smoothed = activities_computation.smooth_elevation(times, values)
        shuffled = activities_computation.smooth_elevation([times[i] for i in order], [values[i] for i in order])

        assert shuffled == pytest.approx([smoothed[i] for i in order])

    def test_no_samples_give_no_series(self):
        assert activities_computation.smooth_elevation([], []) == []


class TestElevationSteps:
    """A 3 m hysteresis, counted at the sample where each rise or drop is confirmed."""

    def test_a_series_that_stays_within_three_metres_counts_nothing(self):
        assert activities_computation.elevation_steps([100.0, 102.9, 97.1, 100.0]) == ([0.0] * 4, [0.0] * 4)

    def test_a_rise_of_three_metres_is_counted_and_moves_the_reference(self):
        gains, losses = activities_computation.elevation_steps([100.0, 103.0, 105.0, 106.0, 100.0])

        assert gains == [0.0, 3.0, 0.0, 3.0, 0.0]
        assert losses == [0.0, 0.0, 0.0, 0.0, 6.0]

    def test_no_samples_count_nothing(self):
        assert activities_computation.elevation_steps([]) == ([], [])


class TestElevationFromNoisyStreams:
    """The activity gain and loss follow the terrain, not the sampling rate or the noise."""

    @staticmethod
    def _flat_hour(step: int, noise: float) -> tuple[list[float], list[float]]:
        rng = np.random.default_rng(7)
        times = [float(t) for t in range(0, 3600, step)]
        return times, [100.0 + float(rng.normal(0.0, noise)) for _ in times]

    @pytest.mark.parametrize(("step", "noise"), [(1, 1.5), (5, 1.5), (10, 1.5)])
    def test_a_flat_hour_with_noise_gains_and_loses_nothing(self, step, noise):
        gain, loss = _gain_and_loss(*self._flat_hour(step, noise))

        assert gain < 1.0
        assert loss < 1.0

    def test_a_climb_and_a_descent_count_their_height(self):
        times = [float(t) for t in range(2001)]
        values = [100.0 + min(t, 2000 - t) / 10.0 for t in times]

        gain, loss = _gain_and_loss(times, values)

        assert gain == pytest.approx(100.0, abs=3.0)
        assert loss == pytest.approx(100.0, abs=3.0)

    def test_a_staircase_of_steps_below_the_threshold_is_counted(self):
        times = [float(t) for t in range(0, 600)]
        values = [100.0 + 2.0 * min(t // 50, 10) for t in range(600)]

        gain, loss = _gain_and_loss(times, values)

        assert gain == pytest.approx(20.0, abs=3.0)
        assert loss == 0.0


class TestCalculateStepSpeed:
    """Speed between two positions is the distance over the real time step."""

    _START = datetime(2024, 1, 15, 8, 0, 0)

    def _speed(self, seconds: float, lon: float = 0.000009) -> float:
        distance = activities_computation.step_distance(0.0, 0.0, 0.0, lon)
        return activities_computation.calculate_step_speed(
            self._START, self._START + timedelta(seconds=seconds), distance
        )

    def test_a_subsecond_step_is_not_clamped_to_one_second(self):
        metres = geodesic((0.0, 0.0), (0.0, 0.000009)).meters

        # 1 m in 0.2 s is 5 m/s; clamped to 1 s it would be 1 m/s.
        assert self._speed(0.2) == pytest.approx(metres / 0.2)
        assert self._speed(0.2) == pytest.approx(5.0, rel=0.02)

    def test_a_whole_second_step_is_distance_over_seconds(self):
        metres = geodesic((0.0, 0.0), (0.0, 0.000045)).meters

        assert self._speed(2.0, lon=0.000045) == pytest.approx(metres / 2.0)

    def test_a_step_whose_clock_does_not_advance_has_no_speed(self):
        assert self._speed(0.0) == 0
        assert self._speed(-3.0) == 0

    def test_a_missing_previous_position_has_no_speed(self):
        assert activities_computation.calculate_step_speed(None, self._START, 11.0) == 0


class TestDisplacementSpeeds:
    """The speed over a centred 10 s window, from the straight-line distance it covers."""

    @staticmethod
    def _speeds(times, lons, run_starts=frozenset()):
        return activities_computation.displacement_speeds(
            [float(t) for t in times], [0.0 if lon is not None else None for lon in lons], lons, run_starts
        )

    def test_jitter_around_one_place_is_slow_though_every_step_is_fast(self):
        wobble = 2.5 / 111_319.49
        speeds = self._speeds(range(60), [1.0 + wobble * (i % 2) for i in range(60)])

        assert max(speed for speed in speeds if speed is not None) < 0.5

    def test_steady_walking_keeps_its_speed(self):
        step = 1.2 / 111_319.49
        speeds = self._speeds(range(60), [1.0 + step * i for i in range(60)])

        assert speeds[30] == pytest.approx(1.2, rel=0.01)

    def test_a_sample_without_a_position_has_no_speed(self):
        speeds = self._speeds(range(3), [1.0, None, 1.00001])

        assert speeds[1] is None

    def test_the_window_stays_inside_its_run(self):
        step = 3.0 / 111_319.49
        # A run that ends standing, then a new run 100 m away: the window of the run's last sample ignores the jump.
        lons = [1.0 + step * i for i in range(10)] + [1.0 + step * 9] * 5 + [1.001 + step * i for i in range(10)]
        speeds = self._speeds(range(25), lons, frozenset({15}))

        assert speeds[14] < 3.0
        assert speeds[15] == pytest.approx(3.0, rel=0.05)

    def test_the_window_at_either_end_of_a_run_is_shifted_inward_not_cut_short(self):
        wobble = 4.0 / 111_319.49
        speeds = self._speeds(range(30), [1.0 + wobble * (i % 2) for i in range(30)])

        # A window cut to 5 s at the ends would span an odd number of flips and read 0.8 m/s.
        assert max(speed for speed in speeds if speed is not None) < 0.5

    def test_the_first_and_last_samples_of_a_walk_read_the_walking_speed(self):
        step = 1.2 / 111_319.49
        speeds = self._speeds(range(30), [1.0 + step * i for i in range(30)])

        assert speeds[0] == pytest.approx(1.2, rel=0.01)
        assert speeds[29] == pytest.approx(1.2, rel=0.01)

    def test_a_run_shorter_than_the_window_uses_the_whole_run(self):
        step = 1.2 / 111_319.49
        speeds = self._speeds(range(6), [1.0 + step * i for i in range(6)])

        assert speeds == [pytest.approx(1.2, rel=0.01)] * 6


class TestMovingTime:
    """Moving time counts the steps at 0.5 m/s or more, within the pause threshold."""

    @staticmethod
    def _moving(times, speeds, max_gap=15.0) -> float:
        return activities_computation.moving_time([float(t) for t in times], speeds, max_gap)

    def test_standing_still_with_gps_jitter_is_not_moving(self):
        speeds = [0.3 if i % 2 else 0.1 for i in range(601)]

        # The old gap-only rule counted 600 s.
        assert self._moving(range(601), speeds) == 0.0

    def test_walking_counts_every_step(self):
        assert self._moving(range(601), [1.2] * 601) == pytest.approx(600.0)

    def test_a_stop_at_a_light_is_not_moving(self):
        speeds = [5.0] * 300 + [0.0] * 120 + [5.0] * 181

        assert self._moving(range(601), speeds) == pytest.approx(480.0)

    def test_a_step_across_a_gap_over_the_threshold_is_not_moving(self):
        times = [0, 1, 2, 202, 203, 204]

        assert self._moving(times, [3.0] * 6) == pytest.approx(4.0)

    def test_a_step_exactly_at_the_threshold_is_moving(self):
        assert self._moving([0, 15, 30], [3.0] * 3) == pytest.approx(30.0)

    def test_a_speed_of_exactly_half_a_metre_per_second_is_moving(self):
        assert self._moving([0, 1, 2], [0.5, 0.5, 0.5]) == pytest.approx(2.0)

    def test_the_speed_of_the_sample_ending_a_step_decides_it(self):
        assert self._moving([0, 10, 20], [None, 0.0, 2.0]) == pytest.approx(10.0)

    def test_steps_without_a_speed_count_by_the_gap_rule_alone(self):
        times = [0, 10, 20, 400, 410]

        assert self._moving(times, [None] * 5) == pytest.approx(30.0)

    def test_a_step_with_no_speed_among_known_ones_counts_by_the_gap_rule(self):
        assert self._moving([0, 5, 10, 15], [1.0, None, 0.0, 2.0]) == pytest.approx(10.0)

    def test_duplicate_and_out_of_order_times_add_nothing(self):
        assert self._moving([0, 10, 10, 5, 15], [1.0, 2.0, 2.0, 2.0, 2.0]) == pytest.approx(15.0)

    def test_fewer_than_two_samples_have_no_moving_time(self):
        assert self._moving([], []) == 0.0
        assert self._moving([5], [3.0]) == 0.0

    def test_subsecond_steps_sum_to_their_real_duration(self):
        times = [0.0, 0.2, 0.4, 0.6]

        assert activities_computation.moving_time(times, [2.0] * 4, 15.0) == pytest.approx(0.6)


class TestRollingMaxSpeed:
    """Max speed is the best 5 s time-window mean of the measured speeds."""

    @staticmethod
    def _peak(times, speeds, max_gap=15.0):
        return activities_computation.rolling_max_speed([float(t) for t in times], speeds, max_gap)

    def test_a_one_second_spike_is_averaged_over_five_seconds(self):
        speeds = [5.0] * 61
        speeds[30] = 15.0

        # The window holds the spike and four ordinary seconds: (15 + 4 x 5) / 5.
        assert self._peak(range(61), speeds) == pytest.approx(7.0)

    def test_the_window_is_over_time_not_samples_at_five_second_sampling(self):
        speeds = [5.0, 5.0, 9.0, 5.0, 5.0]

        # One sample spans the whole 5 s window, so it is the window's mean.
        assert self._peak([0, 5, 10, 15, 20], speeds) == pytest.approx(9.0)

    def test_a_faster_recording_averages_more_samples(self):
        times = [i * 0.5 for i in range(121)]
        speeds = [5.0] * 121
        speeds[60] = 15.0

        # Half a second of 15 and 4.5 s of 5.
        assert self._peak(times, speeds) == pytest.approx((15 * 0.5 + 5 * 4.5) / 5)

    def test_a_sustained_burst_is_reported_in_full(self):
        speeds = [3.0] * 20 + [9.0] * 5 + [3.0] * 20

        assert self._peak(range(45), speeds) == pytest.approx(9.0)

    def test_a_placeholder_is_not_a_measurement(self):
        speeds: list[float | None] = [None] + [4.0] * 10

        assert self._peak(range(11), speeds) == pytest.approx(4.0)

    def test_a_placeholder_zero_does_not_pull_a_window_down(self):
        speeds: list[float | None] = [None, 6.0, 6.0, 6.0, 6.0, 6.0, 6.0]

        assert self._peak(range(7), speeds) == pytest.approx(6.0)

    def test_a_step_across_a_gap_over_the_threshold_is_not_a_measurement(self):
        times = [*range(10), 200]
        speeds: list[float | None] = [4.0] * 10 + [40.0]

        assert self._peak(times, speeds) == pytest.approx(4.0)

    def test_a_window_does_not_span_a_gap(self):
        times = list(range(4)) + list(range(100, 104))
        speeds: list[float | None] = [8.0] * 4 + [None] + [2.0] * 3

        # Neither run holds 5 s: the plain maximum of the measured speeds.
        assert self._peak(times, speeds) == pytest.approx(8.0)

    def test_without_five_seconds_of_speed_the_plain_maximum_is_returned(self):
        assert self._peak([0, 1, 2, 3], [None, 4.0, 10.0, 3.0]) == pytest.approx(10.0)

    def test_samples_sharing_an_instant_share_it_as_their_mean(self):
        # A pair 0 and 6 m/s in every second is 3 m/s over time, not 6.
        times = [t for t in range(11) for _ in range(2)]
        speeds = [v for _ in range(11) for v in (0.0, 6.0)]

        assert self._peak(times, speeds) == pytest.approx(3.0)

    def test_a_placeholder_sharing_an_instant_with_a_measurement_is_left_out(self):
        times = [t for t in range(11) for _ in range(2)]
        speeds = [v for _ in range(11) for v in (4.0, None)]

        assert self._peak(times, speeds) == pytest.approx(4.0)

    def test_no_measured_speed_gives_none(self):
        assert self._peak([0, 1, 2], [None, None, None]) is None
        assert self._peak([], []) is None


class TestLapCloses:
    """Laps close at multiples of the lap length over the cumulative distance."""

    def test_the_step_that_reaches_a_multiple_closes_the_lap_and_the_remainder_is_the_last_lap(self):
        steps = [0.0] + [400.0] * 7

        assert activities_computation.lap_closes(steps, 1000.0) == [3, 5, 7]

    def test_a_step_over_several_multiples_closes_one_lap_and_the_next_multiple_follows(self):
        steps = [0.0, 2500.0, 400.0, 700.0]

        assert activities_computation.lap_closes(steps, 1000.0) == [1, 3]

    def test_standing_after_the_last_full_lap_belongs_to_that_lap(self):
        steps = [0.0, 1000.0, 0.0, 0.0]

        assert activities_computation.lap_closes(steps, 1000.0) == [3]

    def test_no_distance_gives_no_lap(self):
        assert activities_computation.lap_closes([0.0, 0.0, 0.0], 1000.0) == []
        assert activities_computation.lap_closes([], 1000.0) == []

    def test_distance_short_of_a_lap_is_one_lap(self):
        assert activities_computation.lap_closes([0.0, 300.0, 200.0], 1000.0) == [2]


class TestMovingSteps:
    """The per-sample moving distances and durations add up to the totals."""

    def test_distances_and_durations_sum_to_the_totals_and_leave_a_pause_out(self):
        times = [0.0, 1.0, 2.0, 300.0, 301.0]
        lats = [0.0] * 5
        lons = [0.0, 0.0001, 0.0002, 0.0003, 0.0004]
        speeds = [None, 11.1, 11.1, 0.0, 11.1]

        lengths = activities_computation.step_distances(lats, lons, {3})
        distances = activities_computation.moving_step_distances(times, lats, lons, lengths, speeds, 15.0, {3})
        durations = activities_computation.moving_durations(times, speeds, 15.0)

        assert distances[3] == 0.0
        assert durations == [0.0, 1.0, 1.0, 0.0, 1.0]
        assert sum(distances) == activities_computation.moving_distance(times, lats, lons, lengths, speeds, 15.0, {3})
        assert sum(durations) == activities_computation.moving_time(times, speeds, 15.0)


class TestSameEffort:
    _START = datetime(2026, 7, 1, 8, 0, tzinfo=UTC)

    def _at(self, start_minutes: float, end_minutes: float) -> tuple[datetime, datetime]:
        return self._START + timedelta(minutes=start_minutes), self._START + timedelta(minutes=end_minutes)

    def test_the_overlap_is_how_long_both_are_running(self):
        assert activities_computation.overlap_seconds(*self._at(0, 60), *self._at(30, 90)) == 30 * 60
        assert activities_computation.overlap_seconds(*self._at(0, 10), *self._at(20, 30)) == 0
        assert activities_computation.overlap_seconds(*self._at(0, 10), *self._at(10, 20)) == 0

    def test_eighty_percent_of_the_shorter_is_one_effort_and_less_is_not(self):
        shorter = self._at(0, 10)

        assert activities_computation.is_same_effort(*shorter, *self._at(2, 60)) is True
        assert activities_computation.is_same_effort(*shorter, *self._at(2.1, 60)) is False

    def test_the_share_is_of_the_shorter_whichever_comes_first(self):
        assert activities_computation.is_same_effort(*self._at(2, 60), *self._at(0, 10)) is True
        assert activities_computation.is_same_effort(*self._at(2.1, 60), *self._at(0, 10)) is False

    def test_a_recording_inside_another_is_one_effort(self):
        assert activities_computation.is_same_effort(*self._at(0, 120), *self._at(30, 40)) is True

    def test_two_recordings_that_only_touch_are_not(self):
        assert activities_computation.is_same_effort(*self._at(0, 10), *self._at(10, 20)) is False

    def test_a_recording_of_no_length_matches_only_the_one_that_starts_in_its_second(self):
        instant = self._START
        assert activities_computation.is_same_effort(instant, instant, instant, instant + timedelta(hours=1)) is True
        assert (
            activities_computation.is_same_effort(instant, instant, instant + timedelta(milliseconds=900), instant)
            is True
        )
        assert activities_computation.is_same_effort(instant, instant, instant + timedelta(seconds=1), instant) is False
        assert (
            activities_computation.is_same_effort(
                instant, instant, instant + timedelta(minutes=5), instant + timedelta(hours=1)
            )
            is False
        )


class TestHeldValues:
    def test_each_sample_holds_the_time_until_the_next(self):
        values, seconds = activities_computation.held_values([0, 1000, 3000], [100, 120, 140], zero_counts=False)

        assert values.tolist() == [100.0, 120.0, 140.0]
        assert seconds.tolist() == [1.0, 2.0, 0.0]

    def test_a_pause_adds_no_more_than_the_threshold(self):
        _, seconds = activities_computation.held_values([0, 1000, 2000, 3000, 500_000], [100] * 5, zero_counts=False)

        assert seconds.tolist() == [1.0, 1.0, 1.0, activities_computation.PAUSE_DETECTION_THRESHOLD_SECONDS, 0.0]

    def test_a_sample_without_a_value_lets_the_one_before_hold_through_it(self):
        values, seconds = activities_computation.held_values([0, 1000, 2000], [100, None, 120], zero_counts=False)

        assert values.tolist() == [100.0, 120.0]
        assert seconds.tolist() == [2.0, 0.0]

    def test_a_dropout_is_left_out_with_its_time(self):
        values, seconds = activities_computation.held_values(
            [0, 1000, 3000, 4000], [100, 0, 110, 110], zero_counts=False
        )

        assert values.tolist() == [100.0, 110.0, 110.0]
        assert seconds.tolist() == [1.0, 1.0, 0.0]

    def test_samples_sharing_an_instant_share_its_time(self):
        _, seconds = activities_computation.held_values([0, 0, 2000], [100, 110, 120], zero_counts=False)

        assert seconds.tolist() == [1.0, 1.0, 0.0]

    def test_no_value_gives_empty_arrays(self):
        values, seconds = activities_computation.held_values([0, 1000], [None, None], zero_counts=False)

        assert values.size == 0
        assert seconds.size == 0

    def test_a_zero_is_kept_when_zeros_count(self):
        values, seconds = activities_computation.held_values([0, 1000, 3000], [200, 0, 150], zero_counts=True)

        assert values.tolist() == [200.0, 0.0, 150.0]
        assert seconds.tolist() == [1.0, 2.0, 0.0]

    def test_a_value_below_zero_is_a_dropout_even_when_zeros_count(self):
        values, seconds = activities_computation.held_values([0, 1000, 2000], [200, -1, 150], zero_counts=True)

        assert values.tolist() == [200.0, 150.0]
        assert seconds.tolist() == [1.0, 0.0]


class TestHeldSamples:
    def test_the_samples_that_hold_time_are_known_by_their_place(self):
        places, heart_rates, seconds = activities_computation.held_samples(
            [0, 1000, 2000, 3000, 4000], [100, 0, None, 110, 110], zero_counts=False
        )

        assert places.tolist() == [0, 3, 4]
        assert heart_rates.tolist() == [100.0, 110.0, 110.0]
        assert seconds.tolist() == [1.0, 1.0, 0.0]

    @pytest.mark.parametrize(
        ("zero_counts", "expected_places", "expected_seconds"),
        [
            (False, [0, 1, 5, 6, 7], [0.5, 0.5, 1.0, 15.0, 0.0]),
            (True, [0, 1, 2, 5, 6, 7], [0.5, 0.5, 2.0, 1.0, 15.0, 0.0]),
        ],
    )
    def test_they_hold_the_same_seconds_as_the_values_read_alone(self, zero_counts, expected_places, expected_seconds):
        # Two samples on one instant, a 0, a sample of another channel, a value below 0, then a pause.
        offsets_ms = [0, 0, 1000, 2000, 3000, 4000, 5000, 500_000]
        series = [100, 110, 0, None, -1, 120, 130, 140]

        places, values, seconds = activities_computation.held_samples(offsets_ms, series, zero_counts=zero_counts)
        values_alone, seconds_alone = activities_computation.held_values(offsets_ms, series, zero_counts=zero_counts)

        assert places.tolist() == expected_places
        assert seconds.tolist() == seconds_alone.tolist() == expected_seconds
        assert values.tolist() == values_alone.tolist() == [series[place] for place in expected_places]
