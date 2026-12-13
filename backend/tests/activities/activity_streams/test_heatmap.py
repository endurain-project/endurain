"""Pure geometry of the heatmap: the cell grids, and the cells an activity's route passes through."""

import math
from itertools import pairwise

import pytest

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.heatmap as heatmap

_MAX_ZOOM = activity_streams_constants.HEATMAP_MAX_GRID_ZOOM
#: Metres per degree of latitude, near enough for building synthetic routes.
_M_PER_DEGREE = 111_195.0


def _line(length_m: float, spacing_m: float, latitude: float = 0.0) -> tuple[list[float | None], list[float | None]]:
    """A straight route northwards from ``(latitude, 0)``, a sample every ``spacing_m`` metres."""
    count = round(length_m / spacing_m) + 1
    latitudes: list[float | None] = [latitude + i * spacing_m / _M_PER_DEGREE for i in range(count)]
    longitudes: list[float | None] = [0.0] * count
    return latitudes, longitudes


def _cells(track, zoom: int = _MAX_ZOOM) -> list[tuple[int, int]]:
    """The cells of a track's grid at a zoom, as listed."""
    assert track is not None
    [grid] = [grid for grid in track if grid.zoom == zoom]
    return list(zip(grid.cell_x, grid.cell_y, strict=True))


def _walked(latitudes, longitudes, zoom: int) -> set[tuple[int, int]]:
    """The cells met by walking a route in small steps on the map, the slow way to find them."""
    places = [heatmap.project(lat, lon) for lat, lon in zip(latitudes, longitudes, strict=True)]
    size = 2 ** (zoom + 5)
    steps = 5_000
    return {
        (
            int((x0 + (x1 - x0) * step / steps) * size),
            int((y0 + (y1 - y0) * step / steps) * size),
        )
        for (x0, y0), (x1, y1) in pairwise(places)
        for step in range(steps + 1)
    }


class TestGrid:
    def test_the_origin_is_the_centre_of_the_map(self):
        assert heatmap.project(0.0, 0.0) == (0.5, 0.5)

    @pytest.mark.parametrize("zoom", [0, 7, _MAX_ZOOM])
    def test_the_corners_of_the_map_are_its_first_and_last_cells(self, zoom):
        last = 2 ** (zoom + 5) - 1

        assert heatmap.cell_at(89.0, -180.0, zoom) == (0, 0)
        assert heatmap.cell_at(-89.0, 180.0, zoom) == (last, last)

    @pytest.mark.parametrize(("latitude", "longitude"), [(48.8566, 2.3522), (-33.8688, 151.2093), (64.1, -21.9)])
    def test_a_cell_holds_the_position_it_is_found_for(self, latitude, longitude):
        x, y = heatmap.cell_at(latitude, longitude, _MAX_ZOOM)
        north, west = heatmap.cell_corner(x, y, _MAX_ZOOM)
        south, east = heatmap.cell_corner(x + 1, y + 1, _MAX_ZOOM)

        assert south <= latitude <= north
        assert west <= longitude <= east

    def test_a_cell_centre_lies_inside_the_cell(self):
        cell = heatmap.cell_at(48.8566, 2.3522, 12)

        assert heatmap.cell_at(*heatmap.cell_centre(*cell, 12), 12) == cell

    def test_a_zoom_above_the_highest_grid_shows_its_cells_twice_as_large_at_each_zoom(self):
        assert [heatmap.grid_zoom(zoom) for zoom in (0, 15, 16, 17, 19)] == [0, 15, 16, 16, 16]
        assert [heatmap.cell_size_px(zoom) for zoom in (0, 15, 16, 17, 19)] == [8, 8, 8, 16, 64]

    def test_the_map_doubles_at_each_zoom(self):
        assert (heatmap.map_size_px(0), heatmap.map_size_px(16)) == (256, 2**24)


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
        [grid] = track
        assert (grid.zoom, grid.cell_x, grid.cell_y) == (_MAX_ZOOM, [], [])
        assert (grid.min_x, grid.max_x, grid.min_y, grid.max_y) == (None, None, None, None)

    def test_a_track_has_a_grid_for_every_zoom(self):
        track = heatmap.build_track(*_line(1_000, 10, latitude=45.0))

        assert track is not None
        assert sorted(grid.zoom for grid in track) == list(range(_MAX_ZOOM + 1))

    @pytest.mark.parametrize("zoom", [_MAX_ZOOM, 15, 12, 5])
    def test_the_cells_are_every_one_the_route_passes_through(self, zoom):
        # A zigzag in every direction, with segments of up to about 190 m.
        latitudes = [38.7, 38.7011, 38.7005, 38.7019, 38.7019, 38.7003]
        longitudes = [-9.1, -9.0993, -9.0975, -9.0981, -9.0999, -9.0999]

        listed = _cells(heatmap.build_track(latitudes, longitudes), zoom)

        assert _walked(latitudes, longitudes, zoom) <= set(listed)
        # Walking in steps can step over a corner the route cuts, so each other cell must touch one walked through.
        walked = _walked(latitudes, longitudes, zoom)
        assert len(set(listed) - walked) <= 1

    def test_a_cell_is_listed_once_however_often_the_route_passes(self):
        latitudes, longitudes = _line(500, 10, latitude=45.0)
        once = heatmap.build_track(latitudes, longitudes)
        back_and_forth = heatmap.build_track(latitudes + latitudes[::-1] + latitudes, longitudes * 3)

        assert back_and_forth == once
        assert len(_cells(once)) == len(set(_cells(once)))

    def test_the_cells_do_not_depend_on_the_recording_rate(self):
        assert heatmap.build_track(*_line(1_000, 1)) == heatmap.build_track(*_line(1_000, 50))

    def test_samples_without_a_position_are_skipped(self):
        latitudes, longitudes = _line(500, 10)
        latitudes[10] = None
        longitudes[10] = None

        assert heatmap.build_track(latitudes, longitudes) == heatmap.build_track(*_line(500, 10))

    def test_a_long_gap_is_not_filled(self):
        first = _line(100, 10, latitude=0.0)
        # 1 km north of the first run, beyond the longest gap that is crossed.
        second = _line(100, 10, latitude=1_100 / _M_PER_DEGREE)
        track = heatmap.build_track(first[0] + second[0], first[1] + second[1])

        _, gap_start = heatmap.cell_at(100 / _M_PER_DEGREE, 0.0, _MAX_ZOOM)
        _, gap_end = heatmap.cell_at(1_100 / _M_PER_DEGREE, 0.0, _MAX_ZOOM)
        # Rows grow southwards, so the gap is the rows strictly between its end and its start.
        assert not [y for _, y in _cells(track) if gap_end < y < gap_start]
        assert {y for _, y in _cells(track)} >= {gap_start, gap_end}

    def test_the_bounding_box_holds_every_cell(self):
        track = heatmap.build_track([45.0, 45.001, 45.0005], [7.0, 7.001, 7.002])

        assert track is not None
        for grid in track:
            assert (grid.min_x, grid.max_x) == (min(grid.cell_x), max(grid.cell_x))
            assert (grid.min_y, grid.max_y) == (min(grid.cell_y), max(grid.cell_y))

    def test_a_route_that_crosses_too_many_cells_keeps_the_ones_its_samples_are_in(self, monkeypatch):
        latitudes, longitudes = _line(2_000, 100)
        filled = _cells(heatmap.build_track(latitudes, longitudes))
        monkeypatch.setattr(activity_streams_constants, "HEATMAP_MAX_CROSSINGS", 50)

        kept = _cells(heatmap.build_track(latitudes, longitudes))

        assert set(kept) == {heatmap.cell_at(lat, 0.0, _MAX_ZOOM) for lat in latitudes if lat is not None}
        assert len(kept) < len(filled)

    def test_a_route_crossing_the_antimeridian_is_not_drawn_across_the_map(self):
        # Fiji: a few metres either side of 180 degrees.
        track = heatmap.build_track([-17.0, -17.0, -17.0, -17.0], [179.9998, 179.9999, -179.9999, -179.9998])

        last = 2 ** (_MAX_ZOOM + 5) - 1
        assert {x for x, _ in _cells(track)} <= {0, 1, last - 1, last}

    def test_a_route_along_the_eastern_edge_of_the_map_stays_in_its_last_column(self):
        track = heatmap.build_track([0.0, 0.001], [180.0, 180.0])

        assert {x for x, _ in _cells(track)} == {2 ** (_MAX_ZOOM + 5) - 1}

    def test_a_cell_is_about_the_size_of_gps_accuracy_at_the_highest_grid_zoom(self):
        _, west = heatmap.cell_corner(0, 2 ** (_MAX_ZOOM + 4), _MAX_ZOOM)
        _, east = heatmap.cell_corner(1, 2 ** (_MAX_ZOOM + 4), _MAX_ZOOM)

        assert math.isclose((east - west) * _M_PER_DEGREE, 19, abs_tol=0.5)
