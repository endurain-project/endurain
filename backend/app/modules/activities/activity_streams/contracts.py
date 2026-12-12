"""Package-owned internal data shapes for activity streams.

Separate from ``schema.py`` (the client-facing stream payloads) because these
never reach a client. They carry parser output into generic activity ingestion.
"""

import uuid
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
class TrackOverview:
    """The simplified track of one activity's samples.

    Attributes:
        activity_id: The activity the track belongs to.
        track: The simplified track as an encoded polyline.
    """

    activity_id: uuid.UUID
    track: str


@dataclass(frozen=True)
class SamplesPositions:
    """The positions of an activity's samples whose track overview is still to be computed.

    Attributes:
        activity_id: The activity the samples belong to.
        latitude: Latitude per sample, in degrees; ``None`` when the activity has no GPS.
        longitude: Longitude per sample, in degrees; ``None`` when the activity has no GPS.
    """

    activity_id: uuid.UUID
    latitude: list[float | None] | None
    longitude: list[float | None] | None
