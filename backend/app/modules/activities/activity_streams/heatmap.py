"""Pure geometry of the heatmap: an activity's heatmap track, and the cell grid a heatmap read aggregates it into.

A track is the route resampled by distance and projected to integer Web Mercator pixels at ``HEATMAP_BASE_ZOOM``, the
grid of 256-pixel map tiles. A heatmap cell at zoom ``z`` is a square of ``HEATMAP_CELL_SIZE_PX`` screen pixels, which
is ``cell_divisor(z)`` base pixels, so integer division of a track point by the divisor gives its cell, aligned with the
map's own tiles at every zoom.

No session, no ORM and no other module: every function takes values and returns values. A track is built while an
activity is stored, from up to ``MAX_SAMPLES_PER_ACTIVITY`` samples, so the positions are handled as numpy arrays
throughout: distances use the haversine formula rather than the geodesic of ``modules.activities.computation``, as the
spacing of heatmap points needs no better than metre accuracy, and samples without a position are dropped as ``NaN``.
"""

import math
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts

#: The mean Earth radius, in metres.
_EARTH_RADIUS_M = 6_371_008.8

type _Floats = npt.NDArray[np.float64]
type _Ints = npt.NDArray[np.int64]


def _project_arrays(latitudes: _Floats, longitudes: _Floats) -> tuple[_Ints, _Ints]:
    """Project positions to Web Mercator pixels at ``HEATMAP_BASE_ZOOM``.

    Args:
        latitudes: Latitude of each position, in degrees; clamped to the Web Mercator limit.
        longitudes: Longitude of each position, in degrees, from -180 to 180.

    Returns:
        The horizontal and vertical pixel of each position, from 0 to ``HEATMAP_WORLD_PX - 1``; the vertical one grows
        southwards.
    """
    world = activity_streams_constants.HEATMAP_WORLD_PX
    limit = activity_streams_constants.HEATMAP_MAX_LATITUDE
    phi = np.radians(np.clip(latitudes, -limit, limit))
    x = (longitudes + 180.0) / 360.0 * world
    y = (1.0 - np.arcsinh(np.tan(phi)) / math.pi) / 2.0 * world
    return (
        np.clip(np.floor(x), 0, world - 1).astype(np.int64),
        np.clip(np.floor(y), 0, world - 1).astype(np.int64),
    )


def project(latitude: float, longitude: float) -> tuple[int, int]:
    """Project one position to Web Mercator pixels at ``HEATMAP_BASE_ZOOM``.

    Args:
        latitude: Latitude in degrees; clamped to the Web Mercator limit.
        longitude: Longitude in degrees, from -180 to 180.

    Returns:
        The horizontal and vertical pixel; the vertical one grows southwards.
    """
    x, y = _project_arrays(np.array([latitude], dtype=np.float64), np.array([longitude], dtype=np.float64))
    return int(x[0]), int(y[0])


def unproject(x: float, y: float) -> tuple[float, float]:
    """Return the position of a point given in Web Mercator pixels at ``HEATMAP_BASE_ZOOM``.

    Args:
        x: Horizontal pixel, fractional for a point inside a pixel.
        y: Vertical pixel, growing southwards.

    Returns:
        The latitude and longitude, in degrees.
    """
    world = activity_streams_constants.HEATMAP_WORLD_PX
    longitude = x / world * 360.0 - 180.0
    latitude = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / world))))
    return latitude, longitude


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


def _resample(latitudes: _Floats, longitudes: _Floats, segments: _Floats, step_m: float) -> tuple[_Floats, _Floats]:
    """Resample a route to one point every ``step_m`` metres, interpolating along it.

    The route is split where a segment is longer than ``HEATMAP_MAX_INTERPOLATED_SEGMENT_M``: such a gap is not
    filled, and the point after it starts a new run. Each run keeps its first and last point.

    Args:
        latitudes: Latitude of each position, no two consecutive ones equal.
        longitudes: Longitude of each position, aligned with ``latitudes``.
        segments: The length of each segment between consecutive positions, in metres, all above zero.
        step_m: Distance between the resampled points, in metres.

    Returns:
        The latitudes and longitudes of the resampled points, in route order.
    """
    breaks = np.flatnonzero(segments > activity_streams_constants.HEATMAP_MAX_INTERPOLATED_SEGMENT_M) + 1
    starts = np.concatenate(([0], breaks))
    ends = np.concatenate((breaks, [len(latitudes)]))
    resampled_latitudes: list[_Floats] = []
    resampled_longitudes: list[_Floats] = []
    for start, end in zip(starts.tolist(), ends.tolist(), strict=True):
        along = np.concatenate(([0.0], np.cumsum(segments[start : end - 1])))
        stations = np.append(np.arange(0.0, along[-1], step_m), along[-1]) if end - start > 1 else along
        resampled_latitudes.append(np.interp(stations, along, latitudes[start:end]))
        resampled_longitudes.append(np.interp(stations, along, longitudes[start:end]))
    return np.concatenate(resampled_latitudes), np.concatenate(resampled_longitudes)


def _pixels(latitudes: _Floats, longitudes: _Floats) -> tuple[_Ints, _Ints]:
    """Project positions to base-zoom pixels and drop each point equal to the one before it.

    Args:
        latitudes: Latitude of each position, in degrees.
        longitudes: Longitude of each position, in degrees.

    Returns:
        The horizontal and vertical pixels.
    """
    x, y = _project_arrays(latitudes, longitudes)
    keep = np.ones(len(x), dtype=bool)
    keep[1:] = (np.diff(x) != 0) | (np.diff(y) != 0)
    return x[keep], y[keep]


def _capped(x: _Ints, y: _Ints) -> tuple[list[int], list[int]]:
    """Keep at most ``HEATMAP_MAX_TRACK_POINTS`` points, evenly spread along the track.

    The step chosen from the route's length already keeps a continuous route under the cap; a route broken by many
    gaps keeps the ends of every run and can exceed it.

    Args:
        x: Horizontal pixels.
        y: Vertical pixels.

    Returns:
        The kept pixels as lists.
    """
    cap = activity_streams_constants.HEATMAP_MAX_TRACK_POINTS
    if len(x) > cap:
        kept = np.linspace(0, len(x) - 1, cap).round().astype(np.int64)
        x, y = x[kept], y[kept]
    return x.tolist(), y.tolist()


def _empty_track() -> activity_streams_contracts.HeatmapTrack:
    """Return the marker track of samples whose positions give fewer than two usable points.

    Returns:
        A track with no points and no bounding box.
    """
    return activity_streams_contracts.HeatmapTrack(
        fine_x=[], fine_y=[], coarse_x=[], coarse_y=[], min_x=None, max_x=None, min_y=None, max_y=None
    )


def build_track(
    latitudes: Sequence[float | None] | None, longitudes: Sequence[float | None] | None
) -> activity_streams_contracts.HeatmapTrack | None:
    """Build the heatmap track of an activity's samples.

    The positioned samples are resampled by distance, so a point's weight does not depend on the recording rate or the
    speed, then projected to base-zoom pixels. The fine track has a point every ``HEATMAP_FINE_STEP_M`` metres, or a
    longer step when the route would give more than ``HEATMAP_MAX_TRACK_POINTS``; the coarse one every
    ``HEATMAP_COARSE_STEP_M`` metres, or the fine step when that is longer.

    Args:
        latitudes: Latitude per sample, ``None`` where a sample has no position, or ``None`` without GPS.
        longitudes: Longitude per sample, aligned with ``latitudes``.

    Returns:
        The track; an empty track when the samples have positions but fewer than two distinct ones, and ``None`` when
        they have no positions at all.
    """
    if latitudes is None or longitudes is None:
        return None
    lat = np.array(latitudes, dtype=np.float64)
    lon = np.array(longitudes, dtype=np.float64)
    positioned = np.isfinite(lat) & np.isfinite(lon)
    lat, lon = lat[positioned], lon[positioned]
    if len(lat) > 1:
        moved = np.ones(len(lat), dtype=bool)
        moved[1:] = (np.diff(lat) != 0) | (np.diff(lon) != 0)
        lat, lon = lat[moved], lon[moved]
    if len(lat) < 2:
        return _empty_track()

    segments = _segment_lengths(lat, lon)
    # A step across the antimeridian is short on the globe but spans the whole map: it is a gap, never interpolated.
    segments[np.abs(np.diff(lon)) > 180.0] = np.inf
    keep = np.concatenate(([True], segments > 0))
    lat, lon, segments = lat[keep], lon[keep], segments[segments > 0]
    if len(lat) < 2:
        return _empty_track()

    covered = float(segments[segments <= activity_streams_constants.HEATMAP_MAX_INTERPOLATED_SEGMENT_M].sum())
    fine_step = max(
        activity_streams_constants.HEATMAP_FINE_STEP_M, covered / activity_streams_constants.HEATMAP_MAX_TRACK_POINTS
    )
    coarse_step = max(activity_streams_constants.HEATMAP_COARSE_STEP_M, fine_step)
    fine_x, fine_y = _capped(*_pixels(*_resample(lat, lon, segments, fine_step)))
    coarse_x, coarse_y = _capped(*_pixels(*_resample(lat, lon, segments, coarse_step)))
    return activity_streams_contracts.HeatmapTrack(
        fine_x=fine_x,
        fine_y=fine_y,
        coarse_x=coarse_x,
        coarse_y=coarse_y,
        min_x=min(fine_x),
        max_x=max(fine_x),
        min_y=min(fine_y),
        max_y=max(fine_y),
    )


def cell_divisor(zoom: int) -> int:
    """Return the side of a heatmap cell at a zoom, in base-zoom pixels.

    Args:
        zoom: The map zoom, from 0 to ``HEATMAP_MAX_ZOOM``.

    Returns:
        ``HEATMAP_CELL_SIZE_PX`` screen pixels at ``zoom``, expressed in base-zoom pixels.
    """
    return activity_streams_constants.HEATMAP_CELL_SIZE_PX * 2**activity_streams_constants.HEATMAP_BASE_ZOOM // 2**zoom


def screen_px(base_px: int, zoom: int) -> float:
    """Return a length in base-zoom pixels as screen pixels at a zoom.

    Args:
        base_px: The length in base-zoom pixels.
        zoom: The map zoom.

    Returns:
        The length in screen pixels.
    """
    return base_px * 2**zoom / 2**activity_streams_constants.HEATMAP_BASE_ZOOM


def cell_centre(cell_x: int, cell_y: int, divisor: int) -> tuple[float, float]:
    """Return the position of a cell's centre.

    Args:
        cell_x: Column of the cell.
        cell_y: Row of the cell.
        divisor: Side of a cell, in base-zoom pixels.

    Returns:
        The latitude and longitude, in degrees, rounded to six decimals.
    """
    latitude, longitude = unproject((cell_x + 0.5) * divisor, (cell_y + 0.5) * divisor)
    return round(latitude, 6), round(longitude, 6)
