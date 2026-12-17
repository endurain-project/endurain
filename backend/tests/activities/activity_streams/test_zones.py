"""Time-in-zone maths."""

import math

import pytest

import modules.activities.activity_streams.zones as activity_streams_zones
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.edges as training_zones_edges


def _hr_edges(max_heart_rate: int) -> tuple[float, ...]:
    """The default heart-rate edges: 60, 70, 80 and 90 percent of the max heart rate."""
    edges = training_zones_edges.absolute_edges(
        training_zones_constants.ZoneMethod.PERCENT_MAX_HR,
        [60, 70, 80, 90],
        {training_thresholds_constants.ThresholdMetric.MAX_HR: max_heart_rate},
    )
    assert edges is not None
    return edges


def _series(*samples: tuple[float, float | None]) -> tuple[list[int], list[float | None]]:
    """Build ``(offsets_ms, values)`` from ``(seconds from the start, value)`` pairs."""
    return [round(seconds * 1000) for seconds, _ in samples], [value for _, value in samples]


def _zones(series, max_heart_rate=200, *, edges=None, zero_counts=False):
    offsets_ms, values = series
    return activity_streams_zones.compute_zone_breakdown_sync(
        offsets_ms, values, edges if edges is not None else _hr_edges(max_heart_rate), zero_counts=zero_counts
    )


def _seconds(result) -> list[int]:
    return list(result.time_seconds)


def _percents(result) -> list[float]:
    return list(result.percent)


_EVEN = _series((0, 100), (1, 130), (2, 150), (3, 170), (4, 190), (5, 190))


class TestZoneBreakdown:
    def test_samples_one_second_apart_split_the_time_by_the_seconds_each_is_held(self):
        result = _zones(_EVEN)

        assert result is not None
        assert _seconds(result) == [1, 1, 1, 1, 1]
        assert _percents(result) == [20.0, 20.0, 20.0, 20.0, 20.0]

    def test_a_sample_on_a_boundary_belongs_to_the_zone_above_it(self):
        hrs = (119, 120, 139, 140, 159, 160, 179, 180, 199, 199)

        result = _zones(_series(*enumerate(hrs)))

        assert result is not None
        assert _percents(result) == [11.11, 22.22, 22.22, 22.22, 22.22]

    def test_smart_recording_counts_the_time_a_value_is_held_not_the_samples(self):
        # 150 bpm is held 10 s by one sample, then ten 1 Hz samples of 120 bpm: by count zone 3 would be 1/11.
        result = _zones(_series((0, 150), *[(10 + i, 120) for i in range(11)]))

        assert result is not None
        assert _seconds(result) == [0, 10, 10, 0, 0]
        assert _percents(result) == [0.0, 50.0, 50.0, 0.0, 0.0]

    def test_a_heart_rate_of_zero_is_a_dropout_left_out_with_its_time_and_not_zone_1(self):
        # The 150 bpm before the dropout holds its own second, not the two seconds of the dropout.
        result = _zones(_series((0, 150), (1, 0), (2, 0), (3, 150), (4, 150)))

        assert result is not None
        assert _seconds(result) == [0, 0, 2, 0, 0]
        assert _percents(result) == [0.0, 0.0, 100.0, 0.0, 0.0]

    def test_a_pause_adds_at_most_the_pause_threshold_to_the_zone_before_it(self):
        # 1 Hz sampling gives a 15 s threshold: the 300 s gap after t=4 holds 15 s, not 300.
        series = _series(*[(i, 150) for i in range(5)], (304, 120), (305, 120), (306, 120))

        result = _zones(series)

        assert result is not None
        assert _seconds(result) == [0, 2, 19, 0, 0]

    def test_the_pause_threshold_follows_the_heart_rate_samples_not_the_other_channels(self):
        # Heart rate every 10 s gives a 30 s threshold, so the 25 s gap after t=30 is held whole; the 1 Hz samples
        # of the other channels in between (no heart rate) would give 15 s.
        heart_rate = {0: 150, 10: 150, 20: 150, 30: 150, 55: 120, 65: 120}
        series = _series(*[(second, heart_rate.get(second)) for second in range(66)])

        result = _zones(series)

        assert result is not None
        assert _seconds(result) == [0, 10, 55, 0, 0]

    def test_samples_on_one_instant_share_that_instant(self):
        result = _zones(_series((0, 150), (0, 170), (2, 120)))

        assert result is not None
        assert _seconds(result) == [0, 0, 1, 1, 0]
        assert _percents(result) == [0.0, 0.0, 50.0, 50.0, 0.0]

    def test_the_percentages_sum_to_a_hundred_and_the_seconds_to_the_held_time(self):
        result = _zones(_series((0, 100), (1, 130), (2, 150), (3, 150)))

        assert result is not None
        assert sum(_percents(result)) == pytest.approx(100.0, abs=0.02)
        assert sum(_seconds(result)) == 3

    def test_samples_without_a_heart_rate_leave_the_heart_rate_before_them_held(self):
        result = _zones(_series((0, 100), (1, None), (2, None), (3, 190), (4, 190)))

        assert result is not None
        assert _seconds(result) == [3, 0, 0, 0, 1]

    def test_sub_second_offsets_are_held_by_their_milliseconds(self):
        result = _zones(([0, 500, 1000], [150, 120, 120]))

        assert result is not None
        assert _percents(result) == [0.0, 50.0, 50.0, 0.0, 0.0]

    def test_a_series_stamped_in_seconds_from_the_start_is_held_by_those_seconds(self):
        result = _zones(_series((0, 150), (10, 120), (11, 120)))

        assert result is not None
        assert _seconds(result) == [0, 1, 10, 0, 0]

    @pytest.mark.parametrize(
        "series",
        [
            ([], []),
            ([0, 1000], [None, None]),
            ([0], [None]),
            _series((0, 0), (1, 0), (2, 0)),
            _series((0, 150)),
            _series((5, 150), (5, 170)),
        ],
        ids=["empty", "no-hr", "none", "all-zero", "one-sample", "one-instant"],
    )
    def test_a_series_that_holds_no_time_in_a_zone_gives_no_breakdown(self, series):
        assert _zones(series) is None


class TestZeroAndNegativeValues:
    _POWER_EDGES = (140.0, 190.0, 228.0, 265.0, 303.0, 378.0)

    def test_a_zero_counts_in_zone_1_when_zeros_count(self):
        # Coasting is real zero power: the zero holds its two seconds in zone 1.
        series = _series((0, 0), (2, 200), (3, 200))

        result = _zones(series, edges=self._POWER_EDGES, zero_counts=True)

        assert result is not None
        assert _seconds(result) == [2, 0, 1, 0, 0, 0, 0]

    def test_a_zero_is_left_out_with_its_time_when_zeros_do_not_count(self):
        series = _series((0, 0), (2, 200), (3, 200))

        result = _zones(series, edges=self._POWER_EDGES, zero_counts=False)

        assert result is not None
        assert _seconds(result) == [0, 0, 1, 0, 0, 0, 0]

    @pytest.mark.parametrize("zero_counts", [True, False])
    def test_a_negative_value_is_left_out_with_its_time(self, zero_counts):
        series = _series((0, 200), (1, -5), (3, 200), (4, 200))

        result = _zones(series, edges=self._POWER_EDGES, zero_counts=zero_counts)

        assert result is not None
        assert _seconds(result) == [0, 0, 2, 0, 0, 0, 0]
        assert _percents(result) == [0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0]

    def test_a_series_of_zeros_has_a_breakdown_only_when_zeros_count(self):
        series = _series((0, 0), (1, 0), (2, 0))

        assert _zones(series, edges=self._POWER_EDGES, zero_counts=True) is not None
        assert _zones(series, edges=self._POWER_EDGES, zero_counts=False) is None

    def test_the_number_of_zones_is_one_more_than_the_edges(self):
        result = _zones(_EVEN, edges=(120.0, 160.0))

        assert result is not None
        assert _seconds(result) == [1, 2, 2]


class TestZoneBounds:
    @pytest.mark.parametrize(
        ("max_heart_rate", "bounds"),
        [(170, [102, 119, 136, 153]), (180, [108, 126, 144, 162])],
    )
    def test_the_whole_number_bounds_are_the_ceiling_of_the_edges(self, max_heart_rate, bounds):
        assert [math.ceil(edge) for edge in _hr_edges(max_heart_rate)] == bounds

    @pytest.mark.parametrize("max_heart_rate", [170, 175, 180])
    def test_the_zone_a_heart_rate_lands_in_is_the_one_whose_whole_number_bounds_hold_it(self, max_heart_rate):
        edges = _hr_edges(max_heart_rate)
        for hr in range(60, 200):
            result = _zones(_series((0, hr), (1, hr), (2, hr)), max_heart_rate)
            assert result is not None
            (zone,) = [number for number, seconds in enumerate(result.time_seconds, start=1) if seconds]
            low = edges[zone - 2] if zone > 1 else None
            high = edges[zone - 1] if zone <= len(edges) else None
            assert low is None or math.ceil(low) <= hr, (max_heart_rate, hr, zone)
            assert high is None or hr < math.ceil(high), (max_heart_rate, hr, zone)
