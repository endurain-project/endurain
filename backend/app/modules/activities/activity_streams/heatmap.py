"""Pure geometry of the heatmap: the grid of cells at each zoom, and the cells an activity's route passes through.

The grid of a zoom divides the Web Mercator map of that zoom, 256-pixel tiles, into squares of ``HEATMAP_CELL_SIZE_PX``
pixels, so cells are aligned with the map's own tiles and each cell holds exactly four cells of the next zoom. Grids are
built up to ``HEATMAP_MAX_GRID_ZOOM``; a higher map zoom shows the cells of that one, larger on the screen.

No session, no ORM and no other module: every function takes values and returns values. A track is built while an
activity is stored, from up to ``MAX_SAMPLES_PER_ACTIVITY`` samples, so the positions are handled as numpy arrays
throughout: distances use the haversine formula rather than the geodesic of ``modules.activities.computation``, as
deciding what is a gap needs no better than metre accuracy, and samples without a position are dropped as ``NaN``.
"""

import math
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts

#: The mean Earth radius, in metres.
_EARTH_RADIUS_M = 6_371_008.8

#: Side of a map tile, in pixels.
_TILE_PX = 256

#: Bits that hold a row or a column of the grid of any zoom, to pack the two in one integer.
_AXIS_BITS = 32

type _Floats = npt.NDArray[np.float64]
type _Ints = npt.NDArray[np.int64]


def _grid_size(zoom: int) -> int:
    """Return the number of columns, and of rows, of the grid of a zoom.

    Args:
        zoom: The grid zoom, from 0 to ``HEATMAP_MAX_GRID_ZOOM``.

    Returns:
        The number of cells along each side of the map.
    """
    return _TILE_PX // activity_streams_constants.HEATMAP_CELL_SIZE_PX * 2**zoom


def _project(latitudes: _Floats, longitudes: _Floats) -> tuple[_Floats, _Floats]:
    """Project positions to Web Mercator, as fractions of the map.

    Args:
        latitudes: Latitude of each position, in degrees; clamped to the Web Mercator limit.
        longitudes: Longitude of each position, in degrees, from -180 to 180.

    Returns:
        The horizontal and vertical place of each position, from 0 to 1; the vertical one grows southwards.
    """
    limit = activity_streams_constants.HEATMAP_MAX_LATITUDE
    phi = np.radians(np.clip(latitudes, -limit, limit))
    x = (longitudes + 180.0) / 360.0
    y = (1.0 - np.arcsinh(np.tan(phi)) / math.pi) / 2.0
    return np.clip(x, 0.0, 1.0), np.clip(y, 0.0, 1.0)


def project(latitude: float, longitude: float) -> tuple[float, float]:
    """Project one position to Web Mercator, as fractions of the map.

    Args:
        latitude: Latitude in degrees; clamped to the Web Mercator limit.
        longitude: Longitude in degrees, from -180 to 180.

    Returns:
        The horizontal and vertical place, from 0 to 1; the vertical one grows southwards.
    """
    x, y = _project(np.array([latitude], dtype=np.float64), np.array([longitude], dtype=np.float64))
    return float(x[0]), float(y[0])


def _unproject(x: float, y: float) -> tuple[float, float]:
    """Return the position of a place on the Web Mercator map.

    Args:
        x: Horizontal place, from 0 to 1.
        y: Vertical place, from 0 to 1, growing southwards.

    Returns:
        The latitude and longitude, in degrees.
    """
    return math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y)))), x * 360.0 - 180.0


def grid_zoom(zoom: int) -> int:
    """Return the zoom whose grid answers a map zoom.

    Args:
        zoom: The map zoom, from 0 to ``HEATMAP_MAX_ZOOM``.

    Returns:
        The map zoom, or ``HEATMAP_MAX_GRID_ZOOM`` for a higher one.
    """
    return min(zoom, activity_streams_constants.HEATMAP_MAX_GRID_ZOOM)


def cell_size_px(zoom: int) -> int:
    """Return the side of a heatmap cell on the screen at a map zoom.

    Args:
        zoom: The map zoom, from 0 to ``HEATMAP_MAX_ZOOM``.

    Returns:
        The side of a cell of the grid that answers ``zoom``, in screen pixels at ``zoom``.
    """
    return activity_streams_constants.HEATMAP_CELL_SIZE_PX * 2 ** (zoom - grid_zoom(zoom))


def map_size_px(zoom: int) -> int:
    """Return the width, and height, of the whole map at a zoom.

    Args:
        zoom: The map zoom.

    Returns:
        The side of the map, in screen pixels.
    """
    return _TILE_PX * 2**zoom


def cell_at(latitude: float, longitude: float, zoom: int) -> tuple[int, int]:
    """Return the cell that holds a position.

    Args:
        latitude: Latitude in degrees; clamped to the Web Mercator limit.
        longitude: Longitude in degrees, from -180 to 180.
        zoom: The grid zoom, from 0 to ``HEATMAP_MAX_GRID_ZOOM``.

    Returns:
        The column and row of the cell.
    """
    x, y = project(latitude, longitude)
    size = _grid_size(zoom)
    return min(int(x * size), size - 1), min(int(y * size), size - 1)


def cell_corner(cell_x: float, cell_y: float, zoom: int) -> tuple[float, float]:
    """Return the position of a cell's north-western corner.

    Args:
        cell_x: Column of the cell; a fraction moves the position eastwards inside it.
        cell_y: Row of the cell; a fraction moves the position southwards inside it.
        zoom: The grid zoom, from 0 to ``HEATMAP_MAX_GRID_ZOOM``.

    Returns:
        The latitude and longitude, in degrees.
    """
    size = _grid_size(zoom)
    return _unproject(cell_x / size, cell_y / size)


def cell_centre(cell_x: int, cell_y: int, zoom: int) -> tuple[float, float]:
    """Return the position of a cell's centre.

    Args:
        cell_x: Column of the cell.
        cell_y: Row of the cell.
        zoom: The grid zoom, from 0 to ``HEATMAP_MAX_GRID_ZOOM``.

    Returns:
        The latitude and longitude, in degrees, rounded to six decimals.
    """
    latitude, longitude = cell_corner(cell_x + 0.5, cell_y + 0.5, zoom)
    return round(latitude, 6), round(longitude, 6)


def _segment_lengths(latitudes: _Floats, longitudes: _Floats) -> _Floats:
    """Return the haversine distance between each pair of consecutive positions.

    Args:
        latitudes: Latitude of each position, in degrees.
        longitudes: Longitude of each position, in degrees.

    Returns:
        One distance in metres per pair, one fewer than the positions.
    """
    phi = np.radians(latitudes)
    d_phi = np.diff(phi)
    d_lambda = np.diff(np.radians(longitudes))
    a = np.sin(d_phi / 2.0) ** 2 + np.cos(phi[:-1]) * np.cos(phi[1:]) * np.sin(d_lambda / 2.0) ** 2
    return 2.0 * _EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def _crossed_cells(along: _Floats, across: _Floats, drawn: npt.NDArray[np.bool_]) -> tuple[_Ints, _Ints]:
    """Return the cells on both sides of every grid line a route crosses along one axis.

    A segment enters each of its cells by crossing a line, so the cells beside the lines it crosses on both axes, with
    the cells of its ends, are exactly the cells it passes through.

    Args:
        along: Place of each position on the axis whose lines are crossed, in cells.
        across: Place of each position on the other axis, in cells.
        drawn: Whether each segment between consecutive positions is part of the route.

    Returns:
        The cells' indexes on the crossed axis and on the other one.
    """
    start, end = along[:-1][drawn], along[1:][drawn]
    across_start, across_end = across[:-1][drawn], across[1:][drawn]
    first = np.floor(np.minimum(start, end)).astype(np.int64) + 1
    count = np.floor(np.maximum(start, end)).astype(np.int64) + 1 - first
    segment = np.repeat(np.arange(len(count)), count)
    line = first[segment] + np.arange(len(segment)) - np.repeat(np.cumsum(count) - count, count)
    share = (line - start[segment]) / (end[segment] - start[segment])
    other = np.floor(across_start[segment] + share * (across_end[segment] - across_start[segment])).astype(np.int64)
    return np.concatenate((line - 1, line)), np.concatenate((other, other))


def _route_cells(x: _Floats, y: _Floats, drawn: npt.NDArray[np.bool_]) -> tuple[_Ints, _Ints]:
    """Return the cells a route passes through, repeats included.

    Args:
        x: Horizontal place of each position, in cells.
        y: Vertical place of each position, in cells.
        drawn: Whether each segment between consecutive positions is part of the route; a gap is not.

    Returns:
        The column and row of each cell. A route that crosses more than ``HEATMAP_MAX_CROSSINGS`` cell edges gives only
        the cells its positions are in.
    """
    columns, rows = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    crossings = int((np.abs(np.diff(columns)) + np.abs(np.diff(rows)))[drawn].sum())
    if crossings > activity_streams_constants.HEATMAP_MAX_CROSSINGS:
        return columns, rows
    crossed_columns, rows_beside = _crossed_cells(x, y, drawn)
    crossed_rows, columns_beside = _crossed_cells(y, x, drawn)
    return np.concatenate((columns, crossed_columns, columns_beside)), np.concatenate((rows, rows_beside, crossed_rows))


def _grids(columns: _Ints, rows: _Ints) -> list[activity_streams_contracts.HeatmapTrackGrid]:
    """Gather the cells of ``HEATMAP_MAX_GRID_ZOOM`` a route passes through into the grid of every zoom.

    Args:
        columns: Column of each cell; a cell may repeat.
        rows: Row of each cell, aligned with ``columns``.

    Returns:
        The grids, from ``HEATMAP_MAX_GRID_ZOOM`` down to 0.
    """
    grids = []
    for zoom in range(activity_streams_constants.HEATMAP_MAX_GRID_ZOOM, -1, -1):
        packed = np.unique((rows << _AXIS_BITS) | columns)
        rows, columns = packed >> _AXIS_BITS, packed & ((1 << _AXIS_BITS) - 1)
        grids.append(
            activity_streams_contracts.HeatmapTrackGrid(
                zoom=zoom,
                cell_x=columns.tolist(),
                cell_y=rows.tolist(),
                min_x=int(columns.min()),
                max_x=int(columns.max()),
                min_y=int(rows.min()),
                max_y=int(rows.max()),
            )
        )
        # A cell lies whole in one cell of the zoom below, so halving gives that zoom's cells exactly.
        rows, columns = rows >> 1, columns >> 1
    return grids


def _empty_track() -> list[activity_streams_contracts.HeatmapTrackGrid]:
    """Return the marker track of samples whose positions give fewer than two usable points.

    Returns:
        A single grid with no cells and no bounding box.
    """
    return [
        activity_streams_contracts.HeatmapTrackGrid(
            zoom=activity_streams_constants.HEATMAP_MAX_GRID_ZOOM,
            cell_x=[],
            cell_y=[],
            min_x=None,
            max_x=None,
            min_y=None,
            max_y=None,
        )
    ]


def build_track(
    latitudes: Sequence[float | None] | None, longitudes: Sequence[float | None] | None
) -> list[activity_streams_contracts.HeatmapTrackGrid] | None:
    """Build the heatmap track of an activity's samples: the cells its route passes through, at every grid zoom.

    The route is the straight line between consecutive positioned samples, so its cells do not depend on the recording
    rate. A segment longer than ``HEATMAP_MAX_INTERPOLATED_SEGMENT_M`` is a gap: only the cells of its ends count.

    Args:
        latitudes: Latitude per sample, ``None`` where a sample has no position, or ``None`` without GPS.
        longitudes: Longitude per sample, aligned with ``latitudes``.

    Returns:
        One grid per zoom; the marker track when the samples have positions but fewer than two distinct ones, and
        ``None`` when they have no positions at all.
    """
    if latitudes is None or longitudes is None:
        return None
    lat = np.array(latitudes, dtype=np.float64)
    lon = np.array(longitudes, dtype=np.float64)
    positioned = np.isfinite(lat) & np.isfinite(lon)
    lat, lon = lat[positioned], lon[positioned]
    moved = (np.diff(lat) != 0) | (np.diff(lon) != 0)
    if not moved.any():
        return _empty_track()

    # A step across the antimeridian is short on the globe but spans the whole map: it is a gap.
    drawn = (_segment_lengths(lat, lon) <= activity_streams_constants.HEATMAP_MAX_INTERPOLATED_SEGMENT_M) & (
        np.abs(np.diff(lon)) <= 180.0
    )
    size = _grid_size(activity_streams_constants.HEATMAP_MAX_GRID_ZOOM)
    x, y = _project(lat, lon)
    # The eastern and southern edges of the map belong to its last column and row.
    edge = np.nextafter(float(size), 0.0)
    columns, rows = _route_cells(np.minimum(x * size, edge), np.minimum(y * size, edge), drawn)
    return _grids(columns, rows)
