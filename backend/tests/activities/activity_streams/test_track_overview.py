"""Tests for the simplified track overview of an activity's sample positions."""

import itertools

import modules.activities.activity_streams.track_overview as track_overview


def _decode(encoded: str) -> list[tuple[float, float]]:
    """Decode a Google encoded polyline (five decimals), as a map client does."""
    points: list[tuple[float, float]] = []
    index = lat = lon = 0
    while index < len(encoded):
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append((lat / 1e5, lon / 1e5))
    return points


def _overview(points: list[tuple[float | None, float | None]]) -> str:
    """Return the overview of ``(lat, lon)`` points, handed over as the two channels the samples store."""
    return track_overview.overview_of([lat for lat, _ in points], [lon for _, lon in points])


class TestOverviewOf:
    def test_encodes_the_reference_polyline(self):
        # The worked example of the encoded polyline format.
        points = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]

        assert _overview(points) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"

    def test_drops_points_within_the_tolerance_of_a_straight_line(self):
        # Points every ~11 m along a meridian, each nudged ~1 m sideways: the line is straight within tolerance.
        points = [(45.0 + i * 0.0001, 6.0 + (0.00001 if i % 2 else 0.0)) for i in range(101)]

        assert _decode(_overview(points)) == [(45.0, 6.0), (45.01, 6.0)]

    def test_keeps_a_corner_further_than_the_tolerance(self):
        # An L shape: 1 km north, then 1 km east. The corner is ~700 m off the start-end line.
        north = [(45.0 + i * 0.0009, 6.0) for i in range(11)]
        east = [(45.009, 6.0 + i * 0.00127) for i in range(1, 11)]

        assert _decode(_overview(north + east)) == [(45.0, 6.0), (45.009, 6.0), (45.009, 6.0127)]

    def test_keeps_the_corners_of_a_loop_that_ends_on_its_exact_start(self):
        # A square of ~1 km sides: the first and last points are the same, so the first span has no length.
        corners = [(45.0, 6.0), (45.009, 6.0), (45.009, 6.0127), (45.0, 6.0127), (45.0, 6.0)]
        points: list[tuple[float | None, float | None]] = [
            (start[0] + (end[0] - start[0]) * i / 10, start[1] + (end[1] - start[1]) * i / 10)
            for start, end in itertools.pairwise(corners)
            for i in range(10)
        ] + [(45.0, 6.0)]

        assert _decode(_overview(points)) == corners

    def test_skips_samples_without_a_position(self):
        assert _decode(_overview([(45.0, 6.0), (None, None), (45.1, 6.1)])) == [(45.0, 6.0), (45.1, 6.1)]

    def test_a_track_of_fewer_than_two_points_has_an_empty_overview(self):
        assert _overview([]) == ""
        assert _overview([(45.0, 6.0)]) == ""
        assert _overview([(45.0, 6.0), (None, None)]) == ""

    def test_an_activity_without_gps_has_an_empty_overview(self):
        assert track_overview.overview_of(None, None) == ""
