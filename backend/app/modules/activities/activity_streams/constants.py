"""Constants for activity stream types."""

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
SAMPLE_CHANNELS = ("latitude", "longitude", "elevation", "heart_rate", "power", "cadence", "speed", "temperature")

#: The most samples one activity holds, which is also the most a file's decoder reads.
MAX_SAMPLES_PER_ACTIVITY = 500_000

#: The range of a sample offset in milliseconds: the ``INTEGER`` column ``offsets_ms`` holds.
MIN_OFFSET_MS = -(2**31)
MAX_OFFSET_MS = 2**31 - 1

#: The largest magnitude a channel value may have: what the ``REAL`` channel columns hold (a 32-bit float).
MAX_CHANNEL_VALUE = 3.4028234663852886e38

#: Web Mercator zoom whose 256-pixel tiles give the integer grid heatmap tracks are stored on, about 2.4 m per pixel
#: at the equator.
HEATMAP_BASE_ZOOM = 16

#: Width and height of the world at ``HEATMAP_BASE_ZOOM``, in pixels: ``2 ** (HEATMAP_BASE_ZOOM + 8)``.
HEATMAP_WORLD_PX = 2 ** (HEATMAP_BASE_ZOOM + 8)

#: Distance between the points of a fine heatmap track, in metres.
HEATMAP_FINE_STEP_M = 10.0

#: Distance between the points of a coarse heatmap track, in metres.
HEATMAP_COARSE_STEP_M = 150.0

#: Longest gap between two positioned samples that a heatmap track fills by interpolation, in metres. A longer gap
#: (a GPS jump, a ride in a car with the recording paused) is left empty.
HEATMAP_MAX_INTERPOLATED_SEGMENT_M = 200.0

#: Most points of one fine heatmap track; a longer route is resampled with a longer step.
HEATMAP_MAX_TRACK_POINTS = 100_000

#: Side of one heatmap cell, in screen pixels at the requested zoom.
HEATMAP_CELL_SIZE_PX = 8

#: Cell side, in base-zoom pixels, from which the coarse tracks are aggregated instead of the fine ones.
HEATMAP_COARSE_MIN_CELL_BASE_PX = 256

#: Widest or tallest viewport a heatmap read accepts, in screen pixels at the requested zoom.
HEATMAP_MAX_VIEWPORT_PX = 8192

#: Highest zoom a heatmap read accepts.
HEATMAP_MAX_ZOOM = 19

#: The latitude limit of Web Mercator, in degrees: the map is square between these.
HEATMAP_MAX_LATITUDE = 85.05112878
