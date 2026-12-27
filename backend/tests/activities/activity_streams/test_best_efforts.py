"""Best efforts of an activity's samples: each effort on a series whose answer can be worked out by hand."""

from typing import ClassVar

import numpy as np
import pytest
from geopy.distance import geodesic

import modules.activities.activity_streams.best_efforts as best_efforts
import modules.activities.activity_streams.constants as stream_constants
import modules.activities.activity_streams.contracts as stream_contracts
from modules.activities.activity_streams.constants import EffortKind

#: One thousandth of a degree of longitude on the equator, in meters.
_EQUATOR_STEP = geodesic((0.0, 0.0), (0.0, 0.001)).meters


def _samples(seconds: list[float], **channels: list[float | None]) -> stream_contracts.ParsedSamples:
    """Samples at the given seconds from the start."""
    return stream_contracts.ParsedSamples(offsets_ms=[round(second * 1000) for second in seconds], **channels)


def _by_kind(samples: stream_contracts.ParsedSamples) -> dict[EffortKind, stream_contracts.BestEffort]:
    """The efforts of the samples keyed by what each measures."""
    efforts = best_efforts.best_efforts_of(samples)
    by_kind = {effort.kind: effort for effort in efforts}
    assert len(by_kind) == len(efforts)
    return by_kind


def _distance_kinds(samples: stream_contracts.ParsedSamples) -> set[EffortKind]:
    """The distances the samples have an effort for."""
    return set(_by_kind(samples)) & set(stream_constants.EFFORT_DISTANCE_METERS)


class TestEffortKinds:
    def test_the_stored_ids_and_targets(self):
        distances = {kind.stored: meters for kind, meters in stream_constants.EFFORT_DISTANCE_METERS.items()}
        powers = {kind.stored: seconds for kind, seconds in stream_constants.EFFORT_POWER_SECONDS.items()}

        assert distances == {
            1: 400,
            2: 1000,
            3: 1609.344,
            4: 5000,
            5: 10000,
            6: 15000,
            7: 16093.44,
            8: 20000,
            9: 21097.5,
            10: 30000,
            11: 40000,
            12: 42195,
            13: 50000,
            14: 100000,
        }
        assert powers == {101: 5, 102: 60, 103: 300, 104: 1200, 105: 3600}
        assert set(stream_constants.EFFORT_DISTANCE_METERS) | set(stream_constants.EFFORT_POWER_SECONDS) == set(
            EffortKind
        )


class TestFastestDistance:
    def test_a_constant_speed_gives_the_time_of_the_distance(self):
        seconds = list(range(3001))

        effort = _by_kind(_samples(seconds, distance=[4.0 * second for second in seconds]))[EffortKind.DISTANCE_10K]

        assert effort.value == 2500.0
        assert effort.end_offset_ms - effort.start_offset_ms == pytest.approx(2_500_000, abs=5)
        assert 0 <= effort.start_offset_ms < effort.end_offset_ms <= 3_000_000

    def test_the_time_is_interpolated_where_the_distance_is_reached_between_samples(self):
        # From the start the 400 m are reached 100 m into the 200 m of the second step, at 150 s. The window that ends
        # at the last sample would have to start 100 m in, and takes 166.67 s.
        effort = _by_kind(_samples([0, 100, 200], distance=[0.0, 300.0, 500.0]))[EffortKind.DISTANCE_400M]

        assert effort.value == 150.0
        assert (effort.start_offset_ms, effort.end_offset_ms) == (0, 150_000)

    def test_a_window_that_ends_at_a_sample_and_starts_between_two_is_found(self):
        # From the start: 250 m of the 300 m step, at 55 s. Ending at the last sample: it starts 50 m into the 150 m of
        # the first step, at 10 s, and takes 50 s.
        effort = _by_kind(_samples([0, 30, 60], distance=[0.0, 150.0, 450.0]))[EffortKind.DISTANCE_400M]

        assert effort.value == 50.0
        assert (effort.start_offset_ms, effort.end_offset_ms) == (10_000, 60_000)

    def test_the_fastest_stretch_wins(self):
        samples = _samples([0, 100, 200, 300], distance=[0.0, 300.0, 800.0, 1100.0])

        effort = _by_kind(samples)[EffortKind.DISTANCE_400M]

        assert effort.value == 80.0
        assert 100_000 <= effort.start_offset_ms < effort.end_offset_ms <= 200_000

    @pytest.mark.parametrize("stored_as", [np.float64, np.float32])
    def test_an_activity_of_exactly_the_distance_has_the_effort(self, stored_as):
        channel = np.cumsum([5000 / 17] * 17)
        assert channel[-1] < 5000
        distance = [0.0, *(float(value) for value in channel.astype(stored_as))]

        efforts = _by_kind(_samples([60 * row for row in range(18)], distance=distance))

        assert efforts[EffortKind.DISTANCE_5K].value == pytest.approx(17 * 60, abs=0.01)

    @pytest.mark.parametrize("stored_as", [np.float64, np.float32])
    @pytest.mark.parametrize("seconds", [1500, 1501, 1507])
    def test_a_time_of_whole_seconds_is_not_stored_below_it(self, stored_as, seconds):
        # The times are shown cut to the second, so 1499.997 s would read a second faster than the activity.
        distance = [float(stored_as(second * 5000 / seconds)) for second in range(seconds + 1)]

        assert _by_kind(_samples(list(range(seconds + 1)), distance=distance))[EffortKind.DISTANCE_5K].value == seconds

    def test_a_real_one_step_short_of_the_distance_has_the_effort(self):
        short = float(np.nextafter(np.float32(5000), np.float32(0)))

        assert EffortKind.DISTANCE_5K in _by_kind(_samples([0, 1000], distance=[0.0, short]))

    def test_an_activity_one_meter_short_has_no_effort(self):
        assert _distance_kinds(_samples([0, 1000], distance=[0.0, 4999.0])) == {
            EffortKind.DISTANCE_400M,
            EffortKind.DISTANCE_1K,
            EffortKind.DISTANCE_1MILE,
        }

    def test_an_activity_shorter_than_the_first_distance_has_none(self):
        assert best_efforts.best_efforts_of(_samples([0, 100], distance=[0.0, 300.0])) == []

    def test_no_samples_have_no_effort(self):
        assert best_efforts.best_efforts_of(stream_contracts.ParsedSamples(offsets_ms=[])) == []

    def test_a_distance_that_does_not_start_at_zero_is_measured_from_its_first_value(self):
        samples = _samples([0, 100], distance=[1000.0, 1400.0])

        assert _distance_kinds(samples) == {EffortKind.DISTANCE_400M}
        assert _by_kind(samples)[EffortKind.DISTANCE_400M].value == 100.0

    def test_a_missing_distance_is_skipped_and_one_that_goes_back_is_held(self):
        # The distance stays at 200 m from 10 s to 20 s; the sample without one is not a distance of 0.
        samples = _samples([0, 10, 20, 30, 40], distance=[0.0, 200.0, 100.0, None, 400.0])

        effort = _by_kind(samples)[EffortKind.DISTANCE_400M]

        assert effort.value == 40.0
        assert (effort.start_offset_ms, effort.end_offset_ms) == (0, 40_000)

    def test_negative_offsets_are_kept(self):
        # The window ending at the last sample starts 50 m into the 100 m of the first step, at -75 s.
        effort = _by_kind(_samples([-100, -50, 0], distance=[0.0, 100.0, 450.0]))[EffortKind.DISTANCE_400M]

        assert (effort.start_offset_ms, effort.end_offset_ms) == (-75_000, 0)

    def test_a_pause_counts_in_the_elapsed_time(self):
        seconds = [*range(61), *range(360, 421)]
        distance = [4.0 * second for second in range(61)] + [240.0 + 4.0 * second for second in range(61)]

        effort = _by_kind(_samples(seconds, distance=distance))[EffortKind.DISTANCE_400M]

        assert effort.value == 400.0


class TestSamplesSharingAnInstant:
    def test_a_recording_stamped_to_the_second_takes_the_mean_of_each_second(self):
        # Four samples a second, 1 m apart. Each second stands for its mean, the first and the last for their ends:
        # (0 s, 0 m), (1 s, 5.5 m), ... (99 s, 397.5 m), (100 s, 403 m).
        seconds = [second for second in range(101) for _ in range(4)]

        effort = _by_kind(_samples(seconds, distance=[float(meter) for meter in range(404)]))[EffortKind.DISTANCE_400M]

        assert effort.value == pytest.approx(99 + (400 - 397.5) / 5.5, abs=0.005)
        assert effort.start_offset_ms < effort.end_offset_ms

    def test_the_whole_distance_is_kept_when_the_ends_share_their_instant(self):
        samples = _samples([0, 0, 100, 100], distance=[0.0, 3.0, 397.0, 400.0])

        assert _by_kind(samples)[EffortKind.DISTANCE_400M].value == 100.0

    def test_a_jump_within_one_instant_is_not_covered_in_no_time(self):
        # The curve is (0 s, 0 m) and (60 s, 1000 m): the 500 m within the first instant are not covered in no time.
        effort = _by_kind(_samples([0, 0, 60], distance=[0.0, 500.0, 1000.0]))[EffortKind.DISTANCE_400M]

        assert effort.value == 24.0

    def test_samples_that_all_share_one_instant_have_no_distance_effort(self):
        assert best_efforts.best_efforts_of(_samples([0, 0], distance=[0.0, 500.0])) == []

    def test_an_effort_shorter_than_a_millisecond_still_ends_after_it_starts(self):
        effort = _by_kind(_samples([0, 0.001], distance=[0.0, 10000.0]))[EffortKind.DISTANCE_400M]

        assert effort.end_offset_ms - effort.start_offset_ms == 1


class TestDistanceSource:
    """The distance channel, else the positions, else the speed."""

    #: Positions 111 m apart every 30 s, which gives 400 m in this many seconds.
    _BY_POSITIONS = pytest.approx(400 / _EQUATOR_STEP * 30, abs=0.01)
    _POSITIONS: ClassVar = {"latitude": [0.0] * 11, "longitude": [0.001 * row for row in range(11)]}
    _SECONDS: ClassVar = [30 * row for row in range(11)]

    def _400m(self, **channels) -> float:
        return _by_kind(_samples(self._SECONDS, **channels))[EffortKind.DISTANCE_400M].value

    def test_the_distance_channel_wins_over_positions_and_speed(self):
        distance = [150.0 * row for row in range(11)]

        value = self._400m(distance=distance, speed=[20.0] * 11, **self._POSITIONS)

        assert value == 80.0

    def test_positions_are_used_without_a_distance_and_win_over_speed(self):
        assert self._400m(speed=[20.0] * 11, **self._POSITIONS) == self._BY_POSITIONS

    @pytest.mark.parametrize("distance", [[None] * 11, [5000.0, *[None] * 10]], ids=["no-value", "one-value"])
    def test_a_distance_channel_with_fewer_than_two_values_is_passed_over(self, distance):
        assert self._400m(distance=distance, **self._POSITIONS) == self._BY_POSITIONS

    @pytest.mark.parametrize(
        "latitude",
        [[None] * 11, [0.0, *[None] * 10]],
        ids=["no-position", "one-position"],
    )
    def test_positions_with_fewer_than_two_of_them_are_passed_over(self, latitude):
        value = self._400m(latitude=latitude, longitude=list(latitude), speed=[4.0] * 11)

        assert value == 100.0

    def test_a_sample_without_a_position_is_skipped(self):
        # Each step runs over the 60 s between two positions, not the 30 s after the sample without one.
        latitude = [0.0 if row % 2 == 0 else None for row in range(11)]
        longitude = [0.001 * row if row % 2 == 0 else None for row in range(11)]

        value = self._400m(latitude=latitude, longitude=longitude)

        assert value == self._BY_POSITIONS

    def test_the_straight_line_across_a_pause_does_not_count_for_positions(self):
        # 222 m, a pause of 300 s in which the position moves 1,113 m, and 222 m more: 445 m covered in 420 s.
        seconds = [0, 30, 60, 360, 390, 420]
        longitude = [0.0, 0.001, 0.002, 0.012, 0.013, 0.014]

        efforts = _by_kind(_samples(seconds, latitude=[0.0] * 6, longitude=longitude))

        assert set(efforts) == {EffortKind.DISTANCE_400M}
        assert efforts[EffortKind.DISTANCE_400M].value == pytest.approx(300 + 400 / _EQUATOR_STEP * 30, abs=0.01)

    def test_the_straight_line_across_lost_positions_counts(self):
        # The recording goes on every second, without a position for 200 s: a tunnel, not a pause.
        longitude = [0.001 * second / 30 if not 50 < second < 250 else None for second in range(301)]
        latitude = [None if value is None else 0.0 for value in longitude]

        efforts = _by_kind(_samples(list(range(301)), latitude=latitude, longitude=longitude))

        assert efforts[EffortKind.DISTANCE_1K].value == pytest.approx(1000 / _EQUATOR_STEP * 30, abs=0.01)

    def test_speed_is_summed_when_it_is_all_there_is(self):
        assert self._400m(speed=[4.0] * 11) == 100.0

    def test_a_sample_without_a_speed_is_left_out(self):
        # Speed on every second sample, as a device writes it beside a faster channel: still a steady 4 m/s.
        speed = [4.0 if second % 2 == 0 else None for second in range(201)]

        efforts = _by_kind(_samples(list(range(201)), speed=speed))

        assert efforts[EffortKind.DISTANCE_400M].value == 100.0

    def test_a_recorded_speed_of_zero_counts_as_standing_still(self):
        # Trapezoids of 40 and 0 m/s: 200 m in each 10 s.
        efforts = _by_kind(_samples([0, 10, 20], speed=[40.0, 0.0, 40.0]))

        assert efforts[EffortKind.DISTANCE_400M].value == 20.0

    def test_a_pause_adds_no_distance_to_speed_and_counts_its_time(self):
        seconds = [*range(61), *range(360, 421)]

        efforts = _by_kind(_samples(seconds, speed=[4.0] * 122))

        assert efforts[EffortKind.DISTANCE_400M].value == 400.0
        assert EffortKind.DISTANCE_1K not in efforts

    @pytest.mark.parametrize(
        "channels",
        [
            {},
            {"heart_rate": [120.0] * 11},
            {"distance": [None] * 11},
            {"distance": [5000.0, *[None] * 10]},
            {"latitude": [None] * 11, "longitude": [None] * 11},
            {"speed": [None] * 11},
        ],
        ids=["offsets-only", "heart-rate", "empty-distance", "one-distance", "empty-positions", "empty-speed"],
    )
    def test_nothing_that_measures_distance_gives_no_effort(self, channels):
        assert best_efforts.best_efforts_of(_samples(self._SECONDS, **channels)) == []

    def test_a_single_speed_sample_gives_no_effort(self):
        assert best_efforts.best_efforts_of(_samples([0], speed=[4.0])) == []


class TestPower:
    def test_a_power_that_never_leaves_zero_gives_no_effort(self):
        assert best_efforts.best_efforts_of(_samples(list(range(61)), power=[0.0] * 61)) == []

    def test_the_best_window_is_the_harder_block(self):
        power = [600.0 if 100 <= second < 130 else 200.0 for second in range(201)]

        efforts = _by_kind(_samples(list(range(201)), power=power))

        five = efforts[EffortKind.POWER_5S]
        assert five.value == pytest.approx(600.0)
        assert 100_000 <= five.start_offset_ms <= 125_000
        assert five.end_offset_ms - five.start_offset_ms == 5_000
        assert efforts[EffortKind.POWER_1MIN].value == pytest.approx((30 * 600 + 30 * 200) / 60)
        assert EffortKind.POWER_5MIN not in efforts

    def test_a_sample_without_power_is_another_channels(self):
        power = [250.0 if second % 2 == 0 else None for second in range(121)]

        efforts = _by_kind(_samples(list(range(121)), power=power))

        assert efforts[EffortKind.POWER_5S].value == pytest.approx(250.0)
        assert efforts[EffortKind.POWER_1MIN].value == pytest.approx(250.0)

    def test_a_recorded_zero_counts(self):
        power = [250.0 if second % 2 == 0 else 0.0 for second in range(121)]

        assert _by_kind(_samples(list(range(121)), power=power))[EffortKind.POWER_1MIN].value == pytest.approx(125.0)

    def test_irregular_sampling_gives_the_exact_mean(self):
        # Holds 100 over [0, 2], 400 over [2, 3], 200 over [3, 7] and 300 over [7, 10]. The best 5 s is [5, 10]:
        # 2 s of 200 and 3 s of 300.
        effort = _by_kind(_samples([0, 2, 3, 7, 10], power=[100.0, 400.0, 200.0, 300.0, 0.0]))[EffortKind.POWER_5S]

        assert effort.value == pytest.approx(260.0)
        assert (effort.start_offset_ms, effort.end_offset_ms) == (5_000, 10_000)

    def test_a_pause_counts_as_no_power(self):
        # The value at 59 s holds for the second between two samples, so 60 of the 300 s have power.
        seconds = [*range(60), *range(360, 420)]

        efforts = _by_kind(_samples(seconds, power=[300.0] * 120))

        assert efforts[EffortKind.POWER_1MIN].value == pytest.approx(300.0)
        five_minutes = efforts[EffortKind.POWER_5MIN]
        assert five_minutes.value == pytest.approx(60 * 300 / 300)
        assert (five_minutes.start_offset_ms, five_minutes.end_offset_ms) == (0, 300_000)

    def test_the_last_value_before_a_pause_holds_as_long_as_any_other(self):
        # One sample of 900 W as the rider stops is one second of it.
        seconds = [*range(301), *range(400, 701)]
        power = [900.0 if second == 300 else 200.0 for second in seconds]

        efforts = _by_kind(_samples(seconds, power=power))

        assert efforts[EffortKind.POWER_5S].value == pytest.approx((900 + 4 * 200) / 5)
        assert efforts[EffortKind.POWER_1MIN].value == pytest.approx((900 + 59 * 200) / 60)

    def test_the_power_channels_own_sampling_sets_the_pause(self):
        # Power every 10 s among heart rate every second: its threshold is 30 s, so its 25 s gap is not a pause.
        seconds = list(range(96))
        power = [200.0 if second in {0, 10, 20, 30, 40, 50, 75, 85, 95} else None for second in seconds]

        efforts = _by_kind(_samples(seconds, power=power, heart_rate=[120.0] * 96))

        assert efforts[EffortKind.POWER_1MIN].value == pytest.approx(200.0)

    def test_samples_sharing_an_instant_are_averaged(self):
        assert _by_kind(_samples([0, 0, 5], power=[100.0, 300.0, 0.0]))[EffortKind.POWER_5S].value == pytest.approx(
            200.0
        )

    @pytest.mark.parametrize(
        ("last", "kinds"),
        [(4, set()), (5, {EffortKind.POWER_5S}), (60, {EffortKind.POWER_5S, EffortKind.POWER_1MIN})],
        ids=["shorter", "as-long", "a-minute"],
    )
    def test_an_effort_needs_power_samples_spanning_its_window(self, last, kinds):
        assert set(_by_kind(_samples(list(range(last + 1)), power=[200.0] * (last + 1)))) == kinds

    def test_a_span_of_exactly_the_window_is_long_enough_at_any_start(self):
        # In seconds from the activity start, 8.008 - 3.008 is just below 5.
        samples = stream_contracts.ParsedSamples(offsets_ms=[3008, 8008], power=[200.0, 200.0])

        effort = _by_kind(samples)[EffortKind.POWER_5S]

        assert (effort.start_offset_ms, effort.end_offset_ms) == (3008, 8008)

    def test_negative_offsets_are_kept(self):
        effort = _by_kind(_samples([-10, -5], power=[200.0, 200.0]))[EffortKind.POWER_5S]

        assert (effort.start_offset_ms, effort.end_offset_ms) == (-10_000, -5_000)

    @pytest.mark.parametrize("power", [[None] * 11, [200.0, *[None] * 10]], ids=["no-value", "one-value"])
    def test_a_power_channel_with_fewer_than_two_values_has_no_effort(self, power):
        assert best_efforts.best_efforts_of(_samples(list(range(11)), power=power)) == []


class TestAgainstBruteForce:
    """Irregular samples with a pause, checked against a search over a fine grid of window starts."""

    @staticmethod
    def _offsets() -> tuple[np.random.Generator, np.ndarray]:
        rng = np.random.default_rng(20)
        gaps = rng.integers(500, 4000, size=300)
        gaps[150] = 200_000
        return rng, np.concatenate(([0], np.cumsum(gaps)))

    def test_the_fastest_distance(self):
        rng, offsets = self._offsets()
        gaps = np.diff(offsets) / 1000
        steps = rng.uniform(2.0, 6.0, size=len(gaps)) * np.where(gaps > 60, 0.0, gaps)
        distance = np.concatenate(([0.0], np.cumsum(steps)))
        step_ms = 10
        grid = np.arange(0, offsets[-1] + step_ms, step_ms)
        on_grid = np.interp(grid, offsets, distance)
        ends = np.searchsorted(on_grid, on_grid + 400, side="left")
        starts = np.flatnonzero(ends < len(grid))
        brute = float((grid[ends[starts]] - grid[starts]).min()) / 1000

        samples = stream_contracts.ParsedSamples(offsets_ms=offsets.tolist(), distance=distance.tolist())
        effort = _by_kind(samples)[EffortKind.DISTANCE_400M]

        # The effort is stored to a hundredth of a second.
        assert brute - 2 * step_ms / 1000 - 0.005 <= effort.value <= brute + 0.005

    def test_the_best_power(self):
        rng, offsets = self._offsets()
        power = rng.uniform(100.0, 400.0, size=len(offsets))
        # One cell per millisecond holds the latest sample's value until the next one, or for the median gap before the
        # pause and then nothing. Every offset is a whole millisecond, so a window over whole cells is exact.
        cells = np.arange(offsets[-1])
        latest = np.searchsorted(offsets, cells, side="right") - 1
        gaps = np.diff(offsets)
        holds = np.where(gaps > 15_000, np.sort(gaps)[(len(gaps) - 1) // 2], gaps)
        held = np.where(cells - offsets[latest] < holds[latest], power[latest], 0.0)
        cumulative = np.concatenate(([0.0], np.cumsum(held)))
        brute = float((cumulative[300_000:] - cumulative[:-300_000]).max()) / 300_000

        samples = stream_contracts.ParsedSamples(offsets_ms=offsets.tolist(), power=power.tolist())
        effort = _by_kind(samples)[EffortKind.POWER_5MIN]

        assert effort.value == pytest.approx(brute, rel=1e-9)
        window = slice(effort.start_offset_ms, effort.end_offset_ms)
        assert held[window].mean() == pytest.approx(brute, rel=1e-6)
