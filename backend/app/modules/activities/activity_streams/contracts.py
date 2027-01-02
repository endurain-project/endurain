"""Package-owned internal data shapes for activity streams.

Separate from ``schema.py`` (the client-facing stream payloads) because these
never reach a client. They carry parser output into generic activity ingestion.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import Select

import modules.activities.activity.constants as activity_constants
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
        cadence: Cadence per sample, in rpm (spm on foot).
        speed: Speed per sample, in m/s.
        temperature: Temperature per sample, in degrees Celsius.
        distance: Distance from the activity start per sample, in meters.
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
    distance: list[float | None] | None = None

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
class ActivityPeaks:
    """The best efforts of an activity's samples, each the highest over its continuous stretches of recording.

    A window never spans a pause, and a heart rate of 0 is a dropout that ends one. A peak is ``None`` when the channel
    is absent or no stretch is as long as its window.

    Attributes:
        heart_rate_5s: Best mean heart rate over 5 seconds, in bpm.
        heart_rate_20m: Best mean heart rate over 20 minutes, in bpm.
        heart_rate_60m: Best mean heart rate over 60 minutes, in bpm.
        power_20m: Best mean power over 20 minutes, in watts.
        normalized_power_60m: Best normalized power over 60 minutes, in watts.
        speed_45m: Best mean speed over 45 minutes, in m/s.
    """

    heart_rate_5s: float | None
    heart_rate_20m: float | None
    heart_rate_60m: float | None
    power_20m: float | None
    normalized_power_60m: float | None
    speed_45m: float | None


@dataclass(frozen=True)
class BestEffort:
    """The best an activity's samples hold of one distance or power window.

    Attributes:
        kind: What is measured.
        value: The elapsed seconds of the distance, or the mean watts over the power window.
        start_offset_ms: Where the effort starts, in milliseconds from the activity start; may be negative.
        end_offset_ms: Where it ends, after ``start_offset_ms``.
    """

    kind: activity_streams_constants.EffortKind
    value: float
    start_offset_ms: int
    end_offset_ms: int


@dataclass(frozen=True)
class BestEffortSelection:
    """The best efforts that count for some records: those of some activities that are believable.

    Attributes:
        activities: A query for the activities that count, with ``activity_id``, ``start_time``, ``visible_start`` (the
            start as the viewer may learn it, which orders equal values) and ``timezone``.
        believable: For each kind read, the best value that is believed: the fewest seconds of a distance, the most
            watts of a power window.
    """

    activities: Select[*tuple[Any, ...]]
    believable: Mapping[activity_streams_constants.EffortKind, float]


@dataclass(frozen=True)
class ActivityBestEffort:
    """A stored best effort with the activity that holds it.

    Attributes:
        kind: What is measured.
        value: The elapsed seconds of the distance, or the mean watts over the power window.
        activity_id: The activity.
        start_time: Its stored start.
        visible_start: The start as the viewer may learn it, or ``None``.
        timezone: The zone it was recorded in, or ``None`` when unknown or withheld from the viewer.
    """

    kind: activity_streams_constants.EffortKind
    value: float
    activity_id: uuid.UUID
    start_time: datetime
    visible_start: datetime | None
    timezone: str | None


@dataclass(frozen=True)
class BestEffortPlace:
    """The place a stored best effort took when it was set.

    Attributes:
        kind: What is measured.
        value: The elapsed seconds of the distance, or the mean watts over the power window.
        activity_id: The activity that holds it.
        place: Its place among the efforts of the activities that started before.
        start_offset_ms: Where the effort starts, in milliseconds from the activity start; may be negative.
        end_offset_ms: Where it ends, after ``start_offset_ms``.
    """

    kind: activity_streams_constants.EffortKind
    value: float
    activity_id: uuid.UUID
    place: int
    start_offset_ms: int
    end_offset_ms: int


@dataclass(frozen=True)
class HeatmapTrackGrid:
    """The cells an activity's route passes through in the heatmap grid of one zoom, each listed once.

    An activity's heatmap track is one of these for every zoom from 0 to ``HEATMAP_MAX_GRID_ZOOM``. Samples whose
    positions give fewer than two usable points have a single empty one (no cells, no bounding box) at
    ``HEATMAP_MAX_GRID_ZOOM``, so they are known to have been looked at.

    Attributes:
        zoom: The zoom the grid is built for.
        cell_x: Column of each cell, counted from the western edge of the map.
        cell_y: Row of each cell, aligned with ``cell_x``, counted from the northern edge of the map.
        min_x: Smallest ``cell_x``, or ``None`` without cells.
        max_x: Largest ``cell_x``, or ``None`` without cells.
        min_y: Smallest ``cell_y``, or ``None`` without cells.
        max_y: Largest ``cell_y``, or ``None`` without cells.
    """

    zoom: int
    cell_x: list[int]
    cell_y: list[int]
    min_x: int | None
    max_x: int | None
    min_y: int | None
    max_y: int | None


@dataclass(frozen=True)
class HeatmapCellCount:
    """One cell of a heatmap grid and how many activities pass through it.

    Attributes:
        cell_x: Column of the cell, counted from the western edge of the map.
        cell_y: Row of the cell, counted from the northern edge of the map.
        count: Number of activities with a route through the cell.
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


@dataclass(frozen=True)
class TrackOverview:
    """The simplified track of one activity's samples.

    Attributes:
        activity_id: The activity the track belongs to.
        track: The simplified track as an encoded polyline.
    """

    activity_id: uuid.UUID
    track: str


@dataclass(frozen=True)
class RouteLine:
    """One line of an activity's route, in the sport it was recorded in.

    Attributes:
        activity_type: The sport of the activity or leg the line is from.
        points: The ``(latitude, longitude)`` of its samples that have a position, in order.
    """

    activity_type: activity_constants.ActivityType
    points: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class RouteOutline:
    """How far an activity's route reaches, and one point of it.

    Attributes:
        lines: The lines of the route, in order, each reduced to its first point, two corners of the box around it and
            its last point, or to its only point. A map drawn of them has the view and the ends of the route's own.
        point: The ``(latitude, longitude)`` of the point.
    """

    lines: tuple[RouteLine, ...]
    point: tuple[float, float]


@dataclass(frozen=True)
class TrainingEffort:
    """What an activity's samples say about how hard it was, independent of any threshold.

    An effort whose fields are all ``None`` is an activity whose samples hold no heart-rate time or moving speed.

    Attributes:
        hr_min_bpm: The lowest heart rate of ``hr_seconds``, in bpm; ``None`` without heart-rate time.
        hr_seconds: The seconds held at each whole bpm from ``hr_min_bpm`` up; ``None`` without heart-rate time.
        normalized_graded_speed: The normalized grade-adjusted moving speed in m/s, which weighs the hard stretches
            as normalized power does; ``None`` with less moving time than its rolling window.
        moving_seconds: The moving time ``normalized_graded_speed`` covers, each pause capped at its threshold;
            ``None`` together with it.
        hr_graded_meters: The grade-adjusted meters covered at each bpm of ``hr_seconds``; ``None`` off foot or when no
            moving time has a heart rate.
        hr_moving_seconds: The seconds ``hr_graded_meters`` were covered in, ``None`` together with it. The speed at a
            bpm is its meters over these, never over ``hr_seconds``, which also counts the samples left out here: those
            below the moving speed minimum or without a speed.
        recorded_seconds: The time the samples hold whatever their channels, each pause capped at its threshold: the
            time the cleaning measures the share of usable heart rate over. ``None`` without ``hr_seconds``, and for an
            effort stored by a version that did not keep it.
        hr_rejected: Whether the samples hold heart-rate readings that the cleaning refused as too little usable time;
            such an effort has no ``hr_seconds``, and its heart rate counts as absent.
        samples_stored_at: When the samples it was computed from were stored; ``None`` for samples converted from
            old streams, which have no stored row.
        trim_window: The first and last requested sample offsets the effort read, in milliseconds from the recording's
            start; ``None`` when it read the whole recording.
    """

    hr_min_bpm: int | None
    hr_seconds: tuple[float, ...] | None
    normalized_graded_speed: float | None
    moving_seconds: float | None = None
    hr_graded_meters: tuple[float, ...] | None = None
    hr_moving_seconds: tuple[float, ...] | None = None
    recorded_seconds: float | None = None
    hr_rejected: bool = False
    samples_stored_at: datetime | None = None
    trim_window: tuple[int, int] | None = None
