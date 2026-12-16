"""Tests that a session's elevation is smoothed and counted once, and that laps partition its gain and loss."""

import itertools
from datetime import UTC, datetime, timedelta

import pytest

import modules.activities.activity_file_import.assembly as assembly
import modules.activities.activity_file_import.recording as recording

_START = datetime(2025, 1, 1, tzinfo=UTC)


def _times(seconds: list[float]) -> list[datetime]:
    return [_START + timedelta(seconds=s) for s in seconds]


def _elevation(seconds: list[float], altitudes: list[float | None]) -> assembly._Elevation:
    return assembly._elevation_of(recording.Samples(time=tuple(_times(seconds)), altitude=tuple(altitudes)))


class TestLapWindows:
    """A lap sums the per-sample gain and loss of the sample rows it holds, the rows its other statistics read."""

    def test_laps_that_follow_one_another_add_up_to_the_session(self):
        seconds = list(range(0, 600, 10))
        elevation = _elevation(seconds, [100.0 + 10 * (i % 12) for i in range(len(seconds))])
        cuts = [0, 10, 25, 40, len(seconds)]

        parts = [elevation.over(a, b) for a, b in itertools.pairwise(cuts)]

        assert sum(part[0] for part in parts if part) == pytest.approx(sum(elevation.gains))
        assert sum(part[1] for part in parts if part) == pytest.approx(sum(elevation.losses))

    def test_a_row_belongs_to_the_lap_that_holds_it_only(self):
        elevation = _elevation(list(range(0, 400, 20)), [100.0] * 10 + [130.0] * 10)
        rising = next(row for row, gain in zip(elevation.rows, elevation.gains, strict=True) if gain)

        assert elevation.over(rising, rising + 1) == (elevation.gains[rising], elevation.losses[rising])
        assert elevation.over(0, rising) == (0, 0)

    def test_rows_without_an_altitude_have_no_sum(self):
        elevation = _elevation([0, 10, 20, 30], [100.0, None, None, 100.0])

        assert elevation.over(1, 3) is None


class TestSmoothingAndCounts:
    """The stored elevation and the gain read the same smoothed series."""

    def test_smoothing_averages_by_time_over_the_samples_with_an_altitude(self):
        altitudes: list[float | None] = [0.0 if s < 10 else 11.0 for s in range(21)]
        altitudes[3] = None

        elevation = _elevation(list(range(21)), altitudes)

        assert elevation.rows == [i for i in range(21) if i != 3]
        # At 1 Hz, 5 s to 15 s: five samples of 0 and six of 11.
        assert elevation.smoothed[elevation.rows.index(10)] == pytest.approx(6.0)

    def test_sample_times_are_cut_to_the_whole_second(self):
        elevation = _elevation([0.4, 1.9], [100.0, 100.0])

        assert elevation.times == _times([0, 1])

    def test_no_altitude_gives_an_empty_elevation(self):
        elevation = _elevation([0, 1], [None, None])

        assert (elevation.rows, elevation.smoothed, elevation.gains, elevation.losses) == ([], [], [], [])

    def test_a_step_counts_to_within_the_hysteresis_of_its_height(self):
        elevation = _elevation(list(range(0, 400, 20)), [100.0] * 10 + [110.0] * 10)

        assert sum(elevation.gains) == pytest.approx(10.0, abs=3.0)
        assert sum(elevation.losses) == 0.0
