"""Pure geometry of the heatmap: projection, an activity's heatmap track and the cell grid."""

import math
from itertools import pairwise

import pytest

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.heatmap as heatmap

_WORLD = activity_streams_constants.HEATMAP_WORLD_PX
#: Metres per degree of latitude, near enough for building synthetic routes.
_M_PER_DEGREE = 111_195.0


def _line(length_m: float, spacing_m: float, latitude: float = 0.0) -> tuple[list[float | None], list[float | None]]:
    """A straight route northwards from ``(latitude, 0)``, a sample every ``spacing_m`` metres."""
    count = round(length_m / spacing_m) + 1
    latitudes: list[float | None] = [latitude + i * spacing_m / _M_PER_DEGREE for i in range(count)]
    longitudes: list[float | None] = [0.0] * count
    return latitudes, longitudes


class TestProjection:
    def test_the_origin_is_the_centre_of_the_world(self):
        assert heatmap.project(0.0, 0.0) == (_WORLD // 2, _WORLD // 2)

    def test_the_corners_stay_inside_the_world(self):
        assert heatmap.project(89.0, -180.0) == (0, 0)
        assert heatmap.project(-89.0, 180.0) == (_WORLD - 1, _WORLD - 1)

    @pytest.mark.parametrize(("latitude", "longitude"), [(48.8566, 2.3522), (-33.8688, 151.2093), (64.1, -21.9)])
    def test_unproject_returns_the_position_within_a_pixel(self, latitude, longitude):
        x, y = heatmap.project(latitude, longitude)
        back_latitude, back_longitude = heatmap.unproject(x + 0.5, y + 0.5)
        # One base pixel is at most about 2.4 m, well under 0.0001 degrees.
        assert back_latitude == pytest.approx(latitude, abs=1e-4)
        assert back_longitude == pytest.approx(longitude, abs=1e-4)


class TestBuildTrack:
    def test_samples_without_positions_have_no_track(self):
        assert heatmap.build_track(None, None) is None

    @pytest.mark.parametrize(
        ("latitudes", "longitudes"),
        [
            ([None, None], [None, None]),
            ([45.0, None], [7.0, None]),
            ([45.0, 45.0, 45.0], [7.0, 7.0, 7.0]),
        ],
    )
    def test_fewer_than_two_distinct_positions_give_an_empty_track(self, latitudes, longitudes):
        track = heatmap.build_track(latitudes, longitudes)

        assert track is not None
        assert track.fine_x == track.fine_y == track.coarse_x == track.coarse_y == []
        assert (track.min_x, track.max_x, track.min_y, track.max_y) == (None, None, None, None)

    def test_a_route_is_resampled_every_fine_step_whatever_the_recording_rate(self):
        dense = heatmap.build_track(*_line(1_000, 1))
        sparse = heatmap.build_track(*_line(1_000, 50))

        assert dense is not None and sparse is not None
        # 1 km at one point every 10 m is about 101 points, however often the device recorded.
        assert 95 <= len(dense.fine_y) <= 102
        assert abs(len(dense.fine_y) - len(sparse.fine_y)) <= 2

    def test_the_coarse_track_has_a_point_every_coarse_step(self):
        track = heatmap.build_track(*_line(3_000, 5))

        assert track is not None
        assert 19 <= len(track.coarse_y) <= 22

    def test_samples_without_a_position_are_skipped(self):
        latitudes, longitudes = _line(500, 10)
        latitudes[10] = None
        longitudes[10] = None

        assert heatmap.build_track(latitudes, longitudes) == heatmap.build_track(*_line(500, 10))

    def test_a_long_gap_is_not_filled(self):
        first = _line(100, 10, latitude=0.0)
        # 1 km north of the first run, beyond the longest gap that is interpolated.
        second = _line(100, 10, latitude=1_100 / _M_PER_DEGREE)
        track = heatmap.build_track(first[0] + second[0], first[1] + second[1])

        assert track is not None
        _, gap_start = heatmap.project(100 / _M_PER_DEGREE, 0.0)
        _, gap_end = heatmap.project(1_100 / _M_PER_DEGREE, 0.0)
        # y grows southwards, so the gap is the pixels strictly between its end and its start.
        assert not [y for y in track.fine_y if gap_end < y < gap_start]

    def test_consecutive_points_in_the_same_pixel_are_dropped(self):
        track = heatmap.build_track(*_line(1_000, 1))

        assert track is not None
        pairs = list(zip(track.fine_x, track.fine_y, strict=True))
        assert all(a != b for a, b in pairwise(pairs))

    def test_the_bounding_box_holds_every_fine_point(self):
        track = heatmap.build_track(*_line(2_000, 5, latitude=45.0))

        assert track is not None
        assert track.min_x == min(track.fine_x) and track.max_x == max(track.fine_x)
        assert track.min_y == min(track.fine_y) and track.max_y == max(track.fine_y)

    def test_a_very_long_route_is_capped(self):
        # 2,000 km at a sample every 20 m: 100,001 samples, which at 10 m would give 200,000 points.
        latitudes, longitudes = _line(2_000_000, 20, latitude=-9.0)
        track = heatmap.build_track(latitudes, longitudes)

        assert track is not None
        assert len(track.fine_x) <= activity_streams_constants.HEATMAP_MAX_TRACK_POINTS
        assert len(track.coarse_x) < len(track.fine_x)

    def test_a_route_of_isolated_jumps_is_capped(self):
        count = activity_streams_constants.HEATMAP_MAX_TRACK_POINTS + 10
        # Every sample 1 km from the one before: no segment is interpolated and every run is a single point.
        latitudes: list[float | None] = [i * 1_000 / _M_PER_DEGREE / 100 for i in range(count)]
        longitudes: list[float | None] = [(i % 2) * 0.01 for i in range(count)]

        track = heatmap.build_track(latitudes, longitudes)

        assert track is not None
        assert len(track.fine_x) == activity_streams_constants.HEATMAP_MAX_TRACK_POINTS


class TestCellGrid:
    @pytest.mark.parametrize("zoom", range(activity_streams_constants.HEATMAP_MAX_ZOOM + 1))
    def test_a_cell_is_a_whole_number_of_base_pixels_at_every_zoom(self, zoom):
        divisor = heatmap.cell_divisor(zoom)

        assert isinstance(divisor, int)
        assert divisor * 2**zoom == activity_streams_constants.HEATMAP_CELL_SIZE_PX * 2**16

    def test_a_cell_is_one_base_pixel_at_the_highest_zoom(self):
        assert heatmap.cell_divisor(activity_streams_constants.HEATMAP_MAX_ZOOM) == 1

    def test_a_cell_centre_lies_inside_the_cell(self):
        divisor = heatmap.cell_divisor(12)
        x, y = heatmap.project(48.8566, 2.3522)
        latitude, longitude = heatmap.cell_centre(x // divisor, y // divisor, divisor)

        centre_x, centre_y = heatmap.project(latitude, longitude)
        assert centre_x // divisor == x // divisor
        assert centre_y // divisor == y // divisor

    def test_screen_px_scales_base_pixels_to_the_zoom(self):
        assert heatmap.screen_px(2**16, 0) == 1
        assert math.isclose(heatmap.screen_px(1_024, 16), 1_024)


class TestAntimeridian:
    def test_a_route_crossing_the_antimeridian_is_not_drawn_across_the_world(self):
        # Fiji: a few metres either side of 180 degrees.
        track = heatmap.build_track([-17.0, -17.0, -17.0, -17.0], [179.9998, 179.9999, -179.9999, -179.9998])

        assert track is not None
        far_west, _ = heatmap.project(-17.0, -179.0)
        far_east, _ = heatmap.project(-17.0, 179.0)
        assert all(x <= far_west or x >= far_east for x in track.fine_x), "no point between the two sides"
