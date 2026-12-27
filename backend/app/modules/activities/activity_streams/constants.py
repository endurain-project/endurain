"""Constants for activity streams."""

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


class EffortKind(StoredStrEnum):
    """What a best effort measures: the fastest time over a distance, or the highest mean power over a window.

    ``stored`` is the integer a stored effort keeps, so it never changes and is never reused for another kind.
    Distances are numbered from 1 and power windows from 101.
    """

    DISTANCE_400M = ("distance_400m", 1)
    DISTANCE_1K = ("distance_1k", 2)
    DISTANCE_1MILE = ("distance_1mile", 3)
    DISTANCE_5K = ("distance_5k", 4)
    DISTANCE_10K = ("distance_10k", 5)
    DISTANCE_15K = ("distance_15k", 6)
    DISTANCE_10MILE = ("distance_10mile", 7)
    DISTANCE_20K = ("distance_20k", 8)
    DISTANCE_HALF_MARATHON = ("distance_half_marathon", 9)
    DISTANCE_30K = ("distance_30k", 10)
    DISTANCE_40K = ("distance_40k", 11)
    DISTANCE_MARATHON = ("distance_marathon", 12)
    DISTANCE_50K = ("distance_50k", 13)
    DISTANCE_100K = ("distance_100k", 14)
    POWER_5S = ("power_5s", 101)
    POWER_1MIN = ("power_1min", 102)
    POWER_5MIN = ("power_5min", 103)
    POWER_20MIN = ("power_20min", 104)
    POWER_60MIN = ("power_60min", 105)


#: The distance in metres of each kind that is a fastest time.
EFFORT_DISTANCE_METERS: dict[EffortKind, float] = {
    EffortKind.DISTANCE_400M: 400,
    EffortKind.DISTANCE_1K: 1000,
    EffortKind.DISTANCE_1MILE: 1609.344,
    EffortKind.DISTANCE_5K: 5000,
    EffortKind.DISTANCE_10K: 10000,
    EffortKind.DISTANCE_15K: 15000,
    EffortKind.DISTANCE_10MILE: 16093.44,
    EffortKind.DISTANCE_20K: 20000,
    EffortKind.DISTANCE_HALF_MARATHON: 21097.5,
    EffortKind.DISTANCE_30K: 30000,
    EffortKind.DISTANCE_40K: 40000,
    EffortKind.DISTANCE_MARATHON: 42195,
    EffortKind.DISTANCE_50K: 50000,
    EffortKind.DISTANCE_100K: 100000,
}

#: The window in seconds of each kind that is a mean power.
EFFORT_POWER_SECONDS: dict[EffortKind, int] = {
    EffortKind.POWER_5S: 5,
    EffortKind.POWER_1MIN: 60,
    EffortKind.POWER_5MIN: 300,
    EffortKind.POWER_20MIN: 1200,
    EffortKind.POWER_60MIN: 3600,
}

#: How far short of its distance, in metres, the samples of a fastest effort may end. A distance channel adds up
#: floating-point steps and is stored as ``REAL``, so an activity of exactly the distance can end a fraction of a
#: millimetre short of it, and a stored value differs from the computed one. It does not round a short activity up:
#: 4,999 m is not 5 km.
DISTANCE_TOLERANCE_METERS = 0.01

STREAM_TYPE_HR: int = ActivityStreamType.HEART_RATE.stored
STREAM_TYPE_POWER: int = ActivityStreamType.POWER.stored
STREAM_TYPE_CADENCE: int = ActivityStreamType.CADENCE.stored
STREAM_TYPE_ELEVATION: int = ActivityStreamType.ELEVATION.stored
STREAM_TYPE_SPEED: int = ActivityStreamType.SPEED.stored
STREAM_TYPE_MAP: int = ActivityStreamType.MAP.stored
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

#: The smallest share of the recorded time that the readings that count have to cover for a heart rate to measure an
#: effort.
MIN_HEART_RATE_COVERAGE = 0.6

#: Length of the heart-rate window of the peak heart rate, in seconds. A mean rather than the highest sample, so a
#: one-sample optical spike does not become a peak heart rate; 5 s is also the window of the max speed.
PEAK_HEART_RATE_SECONDS = 5

#: Length of the window of the threshold heart rate test and of the FTP test, in seconds.
PEAK_20_MIN_SECONDS = 20 * 60

#: Length of the window of the run threshold pace, in seconds.
PEAK_45_MIN_SECONDS = 45 * 60

#: Length of the window of the 60-minute heart rate and of the normalized power the FTP is read from, in seconds.
PEAK_60_MIN_SECONDS = 60 * 60
