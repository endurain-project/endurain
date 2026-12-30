"""Pydantic schemas for activity stream data."""

import uuid
from datetime import date
from typing import Self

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
import modules.training.training_zones.constants as training_zones_constants


class ZoneTime(BaseModel):
    """The time an activity spent in one zone.

    Attributes:
        zone: The zone's position, counting from 1 for the easiest zone.
        low: The zone's lower bound, in the channel's unit; ``null`` for zone 1, and in every zone for a viewer other
            than the owner.
        high: The zone's upper bound, in the channel's unit; ``null`` for the last zone, and in every zone for a viewer
            other than the owner.
        time_seconds: The time in the zone, in seconds.
        percent: The share of the counted time spent in the zone, 0-100.
    """

    model_config = ConfigDict(extra="forbid")

    zone: StrictInt = Field(
        description="The zone's position, counting from 1 for the easiest zone; a position, not a measurement"
    )
    low: float | None = Field(
        description=(
            "The zone's lower bound, inclusive: bpm for heart-rate zones, watts for power zones, metres per second "
            "for pace zones; null for zone 1, and in every zone for a viewer other than the owner"
        )
    )
    high: float | None = Field(
        description=(
            "The zone's upper bound, exclusive: bpm for heart-rate zones, watts for power zones, metres per second "
            "for pace zones; null for the last zone, and in every zone for a viewer other than the owner"
        )
    )
    time_seconds: StrictInt = Field(
        description="Time spent in the zone in seconds, each sample counting the time it holds until the next"
    )
    percent: float = Field(
        ge=0, le=100, description="Share of the counted time spent in the zone, as a percentage (0-100)"
    )


class ZoneBreakdown(BaseModel):
    """An activity's time in each zone of one channel.

    Attributes:
        method: How the zone edges were read: as a percentage of which threshold.
        zones: The zones, from the easiest to the hardest.
    """

    model_config = ConfigDict(extra="forbid")

    method: training_zones_constants.ZoneMethod = Field(
        description="How the zone edges were read, such as percent_max_hr or percent_ftp"
    )
    zones: list[ZoneTime] = Field(
        max_length=training_zones_constants.MAX_EDGES + 1,
        description="The time in each zone, from the easiest zone to the hardest",
    )


class ActivitySamplesRead(BaseModel):
    """An activity's streams: its samples on one timeline, one list per channel, all aligned with ``offsets_ms``.

    A channel is ``null`` when the activity has none or hides it from the viewer, and an element is ``null`` where a
    sample has no value.

    Attributes:
        detail_locked: Whether the activity is older than the days its owner's account sees in detail; every other
            field is then as for an activity without samples.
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
        heart_rate_zones: The time in each heart-rate zone, computed from the owner's zones and thresholds in force on
            the activity's day and every sample, never stored; ``null`` when there is no heart-rate time, no zones can
            be worked out or the heart rate is hidden.
        power_zones: The time in each power zone, computed the same way; ``null`` when there is no power time, no
            zones can be worked out or the power is hidden.
        pace_zones: The time in each pace zone, computed from the speed the same way, its bounds in meters per
            second; ``null`` when there is no speed time, no zones can be worked out or the speed or pace is hidden.
        decoupling_percent: The share of its output per heartbeat a long, steady effort lost from its first half to its
            second, computed from every sample, never stored; ``null`` when the activity is too short or uneven, has
            no such output or heart rate, or hides a channel it is made from.
    """

    model_config = ConfigDict(extra="forbid")

    detail_locked: bool = Field(
        description="Whether the activity is older than the days its owner's account sees in detail; it is then "
        "served as one without samples"
    )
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
    heart_rate_zones: ZoneBreakdown | None = Field(
        description="Time in each heart-rate zone, from the owner's zones in force; null when there is none"
    )
    power_zones: ZoneBreakdown | None = Field(
        description="Time in each power zone, from the owner's zones in force; null when there is none"
    )
    pace_zones: ZoneBreakdown | None = Field(
        description="Time in each pace zone, bounded in metres per second, from the owner's zones in force; null when "
        "there is none"
    )
    decoupling_percent: float | None = Field(
        description="Aerobic decoupling: the share of its power, or of a run's grade-adjusted speed, per heartbeat "
        "that a long, steady effort lost from its first half to its second, in percent; negative when it gained; "
        "null when there is none"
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
        count: Number of activities whose route passes through the cell.
    """

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(description="Latitude of the cell's centre, in degrees")
    longitude: float = Field(description="Longitude of the cell's centre, in degrees")
    count: StrictInt = Field(ge=1, description="Number of activities that pass through the cell")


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
    """Activity routes aggregated into a density grid for one map viewport.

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
            ``None`` for a leg without GPS, and for every leg when the detail is locked.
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
            decimals); ``None`` for an activity drawn by its legs alone, and when the detail is locked.
        detail_locked: Whether the activity is older than the days the account sees in detail, so no track is sent.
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
    detail_locked: bool = Field(
        description="Whether the activity is older than the days your account sees in activity detail, so its track "
        "and those of its legs are not served"
    )
    legs: list[TrackOverviewLeg]


class TrackOverviewPage(core_pagination.CursorPage[TrackOverviewRead]):
    """A keyset slice of the caller's activity tracks, newest first.

    Attributes:
        detail_days: How many days back the account sees detail; ``None`` without a limit.
    """

    detail_days: int | None = Field(
        description="How many days back your account sees activity detail; null without a limit"
    )
