"""Constants for activity streams."""

import datetime

from core.stored_enum import StoredStrEnum


class ActivityStreamType(StoredStrEnum):
    """The kind of data a stream holds, which fixes the shape of the stream's waypoints.

    ``stored`` is the integer in ``activity_streams.stream_type``.

    Attributes:
        HEART_RATE: Heart rate; waypoints carry ``hr``.
        POWER: Power; waypoints carry ``power``.
        CADENCE: Cadence; waypoints carry ``cad``.
        ELEVATION: Elevation; waypoints carry ``ele``.
        SPEED: Speed; waypoints carry ``vel``.
        PACE: Pace; waypoints carry ``pace``.
        MAP: GPS position; waypoints carry ``lat`` and ``lon``.
        TEMPERATURE: Temperature; waypoints carry ``temp``.
    """

    HEART_RATE = ("heart_rate", 1)
    POWER = ("power", 2)
    CADENCE = ("cadence", 3)
    ELEVATION = ("elevation", 4)
    SPEED = ("speed", 5)
    PACE = ("pace", 6)
    MAP = ("map", 7)
    TEMPERATURE = ("temperature", 8)


STREAM_TYPE_HR: int = ActivityStreamType.HEART_RATE.stored
STREAM_TYPE_POWER: int = ActivityStreamType.POWER.stored
STREAM_TYPE_CADENCE: int = ActivityStreamType.CADENCE.stored
STREAM_TYPE_ELEVATION: int = ActivityStreamType.ELEVATION.stored
STREAM_TYPE_SPEED: int = ActivityStreamType.SPEED.stored
STREAM_TYPE_MAP: int = ActivityStreamType.MAP.stored
STREAM_TYPE_TEMPERATURE: int = ActivityStreamType.TEMPERATURE.stored


#: The channel columns of ``activity_samples``, each an array aligned with ``offsets_ms``, in column order.
SAMPLE_CHANNELS = (
    "latitude",
    "longitude",
    "elevation",
    "heart_rate",
    "power",
    "cadence",
    "speed",
    "temperature",
    "distance",
)

#: The most samples one activity holds, which is also the most a file's decoder reads.
MAX_SAMPLES_PER_ACTIVITY = 500_000

#: The range of a sample offset in milliseconds: the ``INTEGER`` column ``offsets_ms`` holds.
MIN_OFFSET_MS = -(2**31)
MAX_OFFSET_MS = 2**31 - 1

#: The largest magnitude a channel value may have: what the ``REAL`` channel columns hold (a 32-bit float).
MAX_CHANNEL_VALUE = 3.4028234663852886e38

#: Side of one heatmap cell, in pixels of the zoom its grid is built for. A power of two, so each cell of a zoom holds
#: exactly four cells of the next. Stored tracks are built for it: changing it needs every track built again.
HEATMAP_CELL_SIZE_PX = 8

#: Highest zoom a heatmap grid is built for, where a cell is about 19 m wide at the equator and 10 m at 60 degrees of
#: latitude. A smaller cell would be finer than GPS positions are, so activities along one street would not meet in it;
#: a higher map zoom is answered with the cells of this one.
HEATMAP_MAX_GRID_ZOOM = 16

#: Longest gap between two positioned samples that a heatmap track crosses in a straight line, in metres. A longer gap
#: (a GPS jump, a ride in a car with the recording paused) is left empty.
HEATMAP_MAX_INTERPOLATED_SEGMENT_M = 200.0

#: Most cell edges a route may cross between its samples for the cells between them to be stored, which bounds the
#: memory a track takes to build: several thousand kilometres. A longer route keeps only the cells its samples are in.
HEATMAP_MAX_CROSSINGS = 500_000

#: Widest or tallest viewport a heatmap read accepts, in screen pixels at the requested zoom.
HEATMAP_MAX_VIEWPORT_PX = 8192

#: Highest zoom a heatmap read accepts.
HEATMAP_MAX_ZOOM = 19

#: The latitude limit of Web Mercator, in degrees: the map is square between these.
HEATMAP_MAX_LATITUDE = 85.05112878

#: The instant the sample offsets are counted from when read as datetimes; only the gaps between samples matter.
SAMPLE_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)

#: Length of the heart-rate window of the peak heart rate, in seconds. A mean rather than the highest sample, so a
#: one-sample optical spike does not become a peak heart rate; 5 s is also the window of the max speed.
PEAK_HEART_RATE_SECONDS = 5

#: Length of the window of the threshold heart rate test and of the FTP test, in seconds.
PEAK_20_MIN_SECONDS = 20 * 60

#: Length of the window of the run threshold pace, in seconds.
PEAK_45_MIN_SECONDS = 45 * 60

#: Length of the window of the 60-minute heart rate and of the normalized power the FTP is read from, in seconds.
PEAK_60_MIN_SECONDS = 60 * 60
