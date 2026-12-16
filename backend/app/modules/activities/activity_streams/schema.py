"""Pydantic schemas for activity stream data."""

import uuid
from datetime import date
from typing import Any, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

import core.pagination as core_pagination
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.hr_zones as activity_streams_hr_zones


class ActivityStreamsBase(BaseModel):
    """Schema for a stream stored before the columnar samples.

    Attributes:
        id: Unique stream identifier.
        activity_id: Parent activity identifier.
        stream_type: Stream type code, as stored (1-8).
        stream_waypoints: Waypoint data points, as stored: JSON objects with a ``time`` and the stream's value key(s).
        strava_activity_stream_id: Strava stream ID.
    """

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )

    activity_id: uuid.UUID
    stream_type: StrictInt
    stream_waypoints: list[dict[str, Any]]
    strava_activity_stream_id: StrictInt | None = None


class ActivityStreamsRead(ActivityStreamsBase):
    """A stored stream, as the services handle it.

    Attributes:
        id: Unique stream identifier.
    """

    id: uuid.UUID


class ActivitySamplesRead(BaseModel):
    """An activity's streams: its samples on one timeline, one list per channel, all aligned with ``offsets_ms``.

    A channel is ``null`` when the activity has none or hides it from the viewer, and an element is ``null`` where a
    sample has no value.

    Attributes:
        offsets_ms: Each sample's time in milliseconds from the activity start; empty when the activity has no
            samples.
        latitude: Latitude per sample, in degrees.
        longitude: Longitude per sample, in degrees.
        elevation: Elevation per sample, in meters.
        heart_rate: Heart rate per sample, in beats per minute.
        power: Power per sample, in watts.
        cadence: Cadence per sample, in revolutions per minute (steps per minute on foot).
        speed: Speed per sample, in meters per second.
        pace: Pace per sample, in seconds per meter, derived from the speed; ``null`` where the speed is not above 0.
        temperature: Temperature per sample, in degrees Celsius.
        distance: Distance from the activity start per sample, in meters; ``null`` when the activity covers none or
            hides its speed or pace, which the distance over time gives away.
        heart_rate_zones: The time in each heart-rate zone, computed from the owner's current thresholds and every
            sample, never stored; ``null`` when there is no heart-rate time or the heart rate is hidden.
    """

    model_config = ConfigDict(extra="forbid")

    offsets_ms: list[int] = Field(
        description="Each sample's time in milliseconds from the activity start; empty when there are no samples"
    )
    latitude: list[float | None] | None = Field(description="Latitude per sample in degrees")
    longitude: list[float | None] | None = Field(description="Longitude per sample in degrees")
    elevation: list[float | None] | None = Field(description="Elevation per sample in meters")
    heart_rate: list[float | None] | None = Field(description="Heart rate per sample in beats per minute")
    power: list[float | None] | None = Field(description="Power per sample in watts")
    cadence: list[float | None] | None = Field(
        description="Cadence per sample in revolutions per minute (steps per minute on foot)"
    )
    speed: list[float | None] | None = Field(description="Speed per sample in meters per second")
    pace: list[float | None] | None = Field(
        description="Pace per sample in seconds per meter, derived from the speed; null where the speed is not above 0"
    )
    temperature: list[float | None] | None = Field(description="Temperature per sample in degrees Celsius")
    distance: list[float | None] | None = Field(description="Distance from the activity start per sample in meters")
    heart_rate_zones: activity_streams_hr_zones.HrZoneBreakdown | None = Field(
        description="Time in each heart-rate zone, from the owner's current thresholds; null when there is none"
    )


class ActivitySamplesArchive(BaseModel):
    """An activity's samples as a profile archive carries them.

    Attributes:
        activity_id: The activity the samples belong to, as keyed in the archive.
        offsets_ms: Each sample's time in milliseconds from the activity start time.
        latitude: Latitude per sample, in degrees.
        longitude: Longitude per sample, in degrees.
        elevation: Elevation per sample, in meters.
        heart_rate: Heart rate per sample, in beats per minute.
        power: Power per sample, in watts.
        cadence: Cadence per sample, in revolutions per minute (steps per minute on foot).
        speed: Speed per sample, in meters per second.
        temperature: Temperature per sample, in degrees Celsius.
        distance: Distance from the activity start per sample, in meters.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid", allow_inf_nan=False)

    activity_id: uuid.UUID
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

    @field_validator("offsets_ms")
    @classmethod
    def _holds_a_sample_and_not_too_many(cls, v: list[int]) -> list[int]:
        """Refuse a record with no sample and one with more samples than an activity holds.

        Args:
            v: The timeline.

        Returns:
            The timeline.

        Raises:
            ValueError: There is no sample, or more than ``MAX_SAMPLES_PER_ACTIVITY``.
        """
        if not v:
            raise ValueError("no samples")
        if len(v) > activity_streams_constants.MAX_SAMPLES_PER_ACTIVITY:
            raise ValueError(f"more than {activity_streams_constants.MAX_SAMPLES_PER_ACTIVITY} samples")
        return v

    @field_validator("latitude", "longitude")
    @classmethod
    def _on_the_globe(cls, v: list[float | None] | None, info: ValidationInfo) -> list[float | None] | None:
        """Refuse a position that is not on the globe.

        Args:
            v: The channel.
            info: Which channel it is.

        Returns:
            The channel.

        Raises:
            ValueError: A latitude is beyond 90 degrees or a longitude beyond 180.
        """
        limit = 90 if info.field_name == "latitude" else 180
        if v is not None and any(value is not None and abs(value) > limit for value in v):
            raise ValueError(f"{info.field_name} is beyond {limit} degrees")
        return v

    @model_validator(mode="after")
    def _channels_match_the_timeline(self) -> Self:
        """Check that the timeline is ascending, every channel is aligned with it and holds what a column can.

        Returns:
            The record.

        Raises:
            ValueError: ``ParsedSamples`` refuses the samples.
        """
        self.to_samples()
        return self

    def to_samples(self) -> activity_streams_contracts.ParsedSamples:
        """Return the record's samples without the activity key.

        Returns:
            The samples.
        """
        return activity_streams_contracts.ParsedSamples(**self.model_dump(exclude={"activity_id"}))


class HeatmapCell(BaseModel):
    """One cell of a heatmap grid with at least one activity through it.

    Attributes:
        latitude: Latitude of the cell's centre, in degrees.
        longitude: Longitude of the cell's centre, in degrees.
        count: Number of the caller's activities whose route passes through the cell.
    """

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(description="Latitude of the cell's centre, in degrees")
    longitude: float = Field(description="Longitude of the cell's centre, in degrees")
    count: StrictInt = Field(ge=1, description="Number of the caller's activities that pass through the cell")


class HeatmapBounds(BaseModel):
    """A box in degrees.

    Attributes:
        south: Southern edge, in degrees of latitude.
        west: Western edge, in degrees of longitude.
        north: Northern edge, in degrees of latitude.
        east: Eastern edge, in degrees of longitude.
    """

    model_config = ConfigDict(extra="forbid")

    south: float = Field(description="Southern edge, in degrees of latitude")
    west: float = Field(description="Western edge, in degrees of longitude")
    north: float = Field(description="Northern edge, in degrees of latitude")
    east: float = Field(description="Eastern edge, in degrees of longitude")


class HeatmapRead(BaseModel):
    """The caller's activity routes aggregated into a density grid for one map viewport.

    Attributes:
        zoom: The map zoom asked for.
        cell_size_px: Side of one cell, in screen pixels at ``zoom``: 8 up to zoom 16, twice as many at each zoom above.
        max_count: The largest ``count`` among the cells; 0 when there are none.
        bounds: The box holding every matching activity's route, whatever the viewport; ``None`` when none has one.
        cells: The cells of the viewport with at least one activity through them.
    """

    model_config = ConfigDict(extra="forbid")

    zoom: StrictInt = Field(description="The map zoom asked for")
    cell_size_px: StrictInt = Field(
        description="Side of one cell, in screen pixels at `zoom`: 8 up to zoom 16, twice as many at each zoom above"
    )
    max_count: StrictInt = Field(description="The largest `count` among the cells; 0 when there are none")
    bounds: HeatmapBounds | None = Field(
        description="The box holding every matching activity's route, whatever the viewport; null when none has one"
    )
    cells: list[HeatmapCell] = Field(description="The cells of the viewport with at least one activity through them")


class TrackOverviewLeg(BaseModel):
    """One leg of a multisport activity on the global map: its sport, and its simplified track when it has one.

    Attributes:
        activity_type: The leg's type.
        track: The leg's track simplified to within 10 metres, as an encoded polyline (Google format, five decimals);
            ``None`` for a leg without GPS.
    """

    model_config = ConfigDict(extra="forbid")

    activity_type: activity_schema.StoredActivityType
    track: str | None


class TrackOverviewRead(BaseModel):
    """One of the caller's activities as the global map draws and lists it: its simplified tracks and when it happened.

    Attributes:
        activity_id: The activity.
        activity_type: The activity's type.
        name: The activity's name.
        distance: The activity's distance in metres.
        total_timer_time: The activity's moving time in seconds.
        started_at: When the activity started, in UTC.
        ended_at: When the activity ended, in UTC.
        start_date: The local date the activity started on, in its own timezone.
        end_date: The local date the activity ended on, in its own timezone.
        track: The activity's own track simplified to within 10 metres, as an encoded polyline (Google format, five
            decimals); ``None`` for an activity drawn by its legs alone.
        legs: Every leg of a multisport activity in start order, each with its type and its track when it has one;
            empty for any other activity.
    """

    model_config = ConfigDict(extra="forbid")

    activity_id: uuid.UUID
    activity_type: activity_schema.StoredActivityType
    name: str = Field(max_length=250)
    distance: int = Field(ge=0, description="Distance in meters")
    total_timer_time: float = Field(ge=0, description="Moving time in seconds")
    started_at: AwareDatetime
    ended_at: AwareDatetime
    start_date: date
    end_date: date
    track: str | None
    legs: list[TrackOverviewLeg]


class TrackOverviewPage(core_pagination.CursorPage[TrackOverviewRead]):
    """A keyset slice of the caller's activity tracks, newest first."""
