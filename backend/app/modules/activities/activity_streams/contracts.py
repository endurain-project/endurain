"""Package-owned internal data shapes for activity streams.

Separate from ``schema.py`` (the client-facing stream payloads) because these
never reach a client. They carry parser output into generic activity ingestion.
"""

from dataclasses import dataclass

import numpy as np

import modules.activities.activity_streams.constants as activity_streams_constants


@dataclass(frozen=True)
class ParsedSamples:
    """The columnar time series of an activity, before its parent activity identifier is assigned.

    Every channel is aligned with ``offsets_ms``; a channel is ``None`` when the activity has none, and an element is
    ``None`` where a sample has no value. Latitude and longitude are both present or both absent.

    Attributes:
        offsets_ms: Each sample's time in milliseconds from the activity's start time; may be negative.
        latitude: Latitude per sample, in degrees.
        longitude: Longitude per sample, in degrees.
        elevation: Elevation per sample, in meters.
        heart_rate: Heart rate per sample, in bpm.
        power: Power per sample, in watts.
        cadence: Cadence per sample, in rpm (spm for running).
        speed: Speed per sample, in m/s.
        temperature: Temperature per sample, in degrees Celsius.
    """

    offsets_ms: list[int]
    latitude: list[float | None] | None = None
    longitude: list[float | None] | None = None
    elevation: list[float | None] | None = None
    heart_rate: list[float | None] | None = None
    power: list[float | None] | None = None
    cadence: list[float | None] | None = None
    speed: list[float | None] | None = None
    temperature: list[float | None] | None = None

    def __post_init__(self) -> None:
        """Check that the samples are in time order and that the columns can hold them.

        Samples may share an offset, as a recording faster than 1 Hz stamped to the second does.

        Raises:
            ValueError: ``offsets_ms`` is not ascending or leaves the ``INTEGER`` range, a channel's length differs
                from ``offsets_ms``, a channel value is not finite or beyond a ``REAL``, or only one of latitude and
                longitude is set.
        """
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must both be present or both be absent")
        if self.offsets_ms and (
            min(self.offsets_ms) < activity_streams_constants.MIN_OFFSET_MS
            or max(self.offsets_ms) > activity_streams_constants.MAX_OFFSET_MS
        ):
            raise ValueError("offsets_ms leaves the range of 32-bit milliseconds")
        if (np.diff(np.asarray(self.offsets_ms, dtype=np.int64)) < 0).any():
            raise ValueError("offsets_ms is not in ascending order")
        for name in activity_streams_constants.SAMPLE_CHANNELS:
            channel = getattr(self, name)
            if channel is None:
                continue
            if len(channel) != len(self.offsets_ms):
                raise ValueError(f"{name} has {len(channel)} samples, offsets_ms has {len(self.offsets_ms)}")
            present = np.asarray([value for value in channel if value is not None], dtype=np.float64)
            if not (np.abs(present) <= activity_streams_constants.MAX_CHANNEL_VALUE).all():
                raise ValueError(f"{name} holds a value that is not finite or is beyond what a column holds")


@dataclass(frozen=True)
class HeatmapTrack:
    """The points an activity adds to its owner's heatmap, as Web Mercator pixels at ``HEATMAP_BASE_ZOOM``.

    An empty track (every list empty, no bounding box) marks samples whose positions give fewer than two usable
    points, so they are known to have been looked at.

    Attributes:
        fine_x: Horizontal pixel of each point, one every ``HEATMAP_FINE_STEP_M`` metres or more.
        fine_y: Vertical pixel of each point, aligned with ``fine_x``.
        coarse_x: Horizontal pixel of each point, one every ``HEATMAP_COARSE_STEP_M`` metres or more.
        coarse_y: Vertical pixel of each point, aligned with ``coarse_x``.
        min_x: Smallest ``fine_x``, or ``None`` for an empty track.
        max_x: Largest ``fine_x``, or ``None`` for an empty track.
        min_y: Smallest ``fine_y``, or ``None`` for an empty track.
        max_y: Largest ``fine_y``, or ``None`` for an empty track.
    """

    fine_x: list[int]
    fine_y: list[int]
    coarse_x: list[int]
    coarse_y: list[int]
    min_x: int | None
    max_x: int | None
    min_y: int | None
    max_y: int | None


@dataclass(frozen=True)
class HeatmapCellCount:
    """One cell of a heatmap grid and how many activities pass through it.

    Attributes:
        cell_x: Column of the cell: its left edge in base-zoom pixels divided by the cell side.
        cell_y: Row of the cell: its top edge in base-zoom pixels divided by the cell side.
        count: Number of distinct activities with a point in the cell.
    """

    cell_x: int
    cell_y: int
    count: int


@dataclass(frozen=True)
class HeatmapViewport:
    """The map viewport a heatmap read covers.

    Attributes:
        zoom: The map zoom.
        west: Western edge, in degrees of longitude.
        south: Southern edge, in degrees of latitude.
        east: Eastern edge, in degrees of longitude.
        north: Northern edge, in degrees of latitude.
    """

    zoom: int
    west: float
    south: float
    east: float
    north: float
