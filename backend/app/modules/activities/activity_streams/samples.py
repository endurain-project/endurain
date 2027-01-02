"""Pure maths on an activity's columnar samples: route, downsampling and pace.

No session, no ORM and no other module: every function takes values and returns values.
"""

import bisect
from collections.abc import Sequence

import modules.activities.activity_streams.contracts as activity_streams_contracts


def pace_from_speed(speed: Sequence[float | None]) -> list[float | None]:
    """Derive pace from speed.

    Args:
        speed: Speed per sample, in m/s.

    Returns:
        Pace per sample, in s/m; ``None`` where the speed is missing or not above 0.
    """
    return [1 / value if value is not None and value > 0 else None for value in speed]


def route_of(
    latitudes: Sequence[float | None] | None, longitudes: Sequence[float | None] | None
) -> list[tuple[float, float]]:
    """Return the ``(latitude, longitude)`` of the samples that have a position, in order.

    Args:
        latitudes: Latitude per sample, or ``None`` when there is none.
        longitudes: Longitude per sample, or ``None`` when there is none.

    Returns:
        The route points.
    """
    if latitudes is None or longitudes is None:
        return []
    return [(lat, lon) for lat, lon in zip(latitudes, longitudes, strict=True) if lat is not None and lon is not None]


def _mean(values: Sequence[float | None]) -> float | None:
    """Return the mean of the values that exist.

    Args:
        values: Values, ``None`` where a sample has none.

    Returns:
        The mean, or ``None`` when no value exists.
    """
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None


def _mean_longitude(values: Sequence[float | None]) -> float | None:
    """Return the mean of longitudes that lie close together, across the antimeridian too.

    Args:
        values: Longitudes in degrees, ``None`` where a sample has none.

    Returns:
        The mean in -180 to 180, or ``None`` when no value exists.
    """
    present = [value for value in values if value is not None]
    if not present:
        return None
    if max(present) - min(present) <= 180.0:
        return sum(present) / len(present)
    mean = sum(value % 360.0 for value in present) / len(present)
    return mean if mean <= 180.0 else mean - 360.0


def kept_positions(
    offsets: Sequence[int],
    latitudes: Sequence[float | None] | None,
    longitudes: Sequence[float | None] | None,
    window: tuple[int, int] | None,
) -> tuple[list[float], list[float]]:
    """Return the positions of the samples a trim window keeps, in order.

    A caller deriving something from an activity's route reads only its position columns, so it is handed the same
    stretch the activity's reads serve rather than the whole recording.

    Args:
        offsets: Each sample's time in milliseconds from the recording's start, ascending.
        latitudes: Latitude per sample, aligned with ``offsets``, or ``None`` when the activity has no positions.
        longitudes: Longitude per sample, aligned with ``offsets``, or ``None`` when the activity has no positions.
        window: The first and last offset to keep, in milliseconds from the recording's start; ``None`` for an
            activity that keeps the whole recording.

    Returns:
        The kept latitudes and the longitudes that go with them; a sample without a position is in neither.
    """
    if latitudes is None or longitudes is None:
        return [], []
    positioned = [
        (offset, lat, lon)
        for offset, lat, lon in zip(offsets, latitudes, longitudes, strict=True)
        if lat is not None and lon is not None
    ]
    if window is not None:
        keep_from, keep_to = window
        positioned = [item for item in positioned if keep_from <= item[0] <= keep_to]
    return [lat for _, lat, _ in positioned], [lon for _, _, lon in positioned]


def retained_samples(
    samples: activity_streams_contracts.ParsedSamples, *, keep_from_ms: int, keep_to_ms: int
) -> activity_streams_contracts.ParsedSamples | None:
    """Return the samples within a trim window, on the recording's original timeline.

    The bounds need not line up with a sample: every sample at or after ``keep_from_ms`` and at or before ``keep_to_ms``
    is kept, so a window that falls inside a run of samples sharing one offset keeps that run whole. Offsets and the
    distance counter stay recording-relative, which is what analysis and effort measurement need.

    Args:
        samples: The samples, in time order.
        keep_from_ms: The first offset to keep, in milliseconds from the activity's start.
        keep_to_ms: The last offset to keep, in milliseconds from the activity's start.

    Returns:
        The kept samples, or ``None`` when nothing is left.
    """
    offsets = samples.offsets_ms
    if not offsets:
        return None
    first = bisect.bisect_left(offsets, keep_from_ms)
    last = bisect.bisect_right(offsets, keep_to_ms)
    if first >= last:
        return None
    window = slice(first, last)

    def kept(channel: Sequence[float | None] | None) -> list[float | None] | None:
        return None if channel is None else list(channel[window])

    return activity_streams_contracts.ParsedSamples(
        offsets_ms=list(offsets[window]),
        latitude=kept(samples.latitude),
        longitude=kept(samples.longitude),
        elevation=kept(samples.elevation),
        heart_rate=kept(samples.heart_rate),
        power=kept(samples.power),
        cadence=kept(samples.cadence),
        speed=kept(samples.speed),
        temperature=kept(samples.temperature),
        distance=kept(samples.distance),
    )


def retained_window(
    samples: activity_streams_contracts.ParsedSamples, *, keep_from_ms: int, keep_to_ms: int
) -> tuple[int, int] | None:
    """Return the first and last offsets a trim window actually keeps, on the recording's timeline.

    Args:
        samples: The samples, in time order.
        keep_from_ms: The first offset to keep, in milliseconds from the activity's start.
        keep_to_ms: The last offset to keep, in milliseconds from the activity's start.

    Returns:
        The retained endpoints, or ``None`` when the window keeps no sample.
    """
    kept = retained_samples(samples, keep_from_ms=keep_from_ms, keep_to_ms=keep_to_ms)
    if kept is None:
        return None
    return kept.offsets_ms[0], kept.offsets_ms[-1]


def rebase_samples(samples: activity_streams_contracts.ParsedSamples) -> activity_streams_contracts.ParsedSamples:
    """Count a retained stretch's offsets and distance from its first sample, for serving it as one activity.

    Args:
        samples: The retained samples, on the recording's original timeline.

    Returns:
        The same samples with both counters moved to their first sample.
    """
    origin = samples.offsets_ms[0]
    distance = samples.distance
    origin_distance = next((value for value in distance or () if value is not None), 0.0)
    if distance is not None and origin_distance:
        distance = [None if value is None else value - origin_distance for value in distance]
    return activity_streams_contracts.ParsedSamples(
        offsets_ms=[offset - origin for offset in samples.offsets_ms],
        latitude=samples.latitude,
        longitude=samples.longitude,
        elevation=samples.elevation,
        heart_rate=samples.heart_rate,
        power=samples.power,
        cadence=samples.cadence,
        speed=samples.speed,
        temperature=samples.temperature,
        distance=distance,
    )


def trim_samples(
    samples: activity_streams_contracts.ParsedSamples, *, keep_from_ms: int, keep_to_ms: int
) -> activity_streams_contracts.ParsedSamples | None:
    """Return the samples a trim keeps, rebased to start at offset zero for an activity read or export.

    Args:
        samples: The recording's samples, in time order.
        keep_from_ms: The first offset to keep, in milliseconds from the activity's start.
        keep_to_ms: The last offset to keep, in milliseconds from the activity's start.

    Returns:
        The kept and rebased samples, or ``None`` when nothing is left.
    """
    kept = retained_samples(samples, keep_from_ms=keep_from_ms, keep_to_ms=keep_to_ms)
    if kept is None:
        return None
    if kept.offsets_ms[0] == 0 and len(kept.offsets_ms) == len(samples.offsets_ms):
        return samples
    return rebase_samples(kept)


def downsample(
    samples: activity_streams_contracts.ParsedSamples, max_points: int
) -> activity_streams_contracts.ParsedSamples:
    """Reduce samples to at most ``max_points`` by averaging them over equal-time buckets.

    ``[first offset, last offset]`` is split into ``max_points`` buckets of equal duration and each bucket that holds a
    sample becomes one: its offset is the mean of its samples' offsets, rounded to a whole millisecond, and a channel
    is the mean of its samples' values that exist (``None`` when none does); a heart rate of 0 is a dropout and does not
    exist, and the distance from the start stays ascending. Latitude and longitude are averaged together, over the
    samples that have both. A pause leaves empty buckets, which are dropped.

    Args:
        samples: The samples, in time order.
        max_points: The most samples to return, at least 2.

    Returns:
        The samples themselves when there are no more than ``max_points``, else the averaged samples.
    """
    offsets = samples.offsets_ms
    if len(offsets) <= max_points:
        return samples

    first = offsets[0]
    span = offsets[-1] - first
    buckets: dict[int, list[int]] = {}
    for i, offset in enumerate(offsets):
        bucket = min((offset - first) * max_points // span, max_points - 1) if span else 0
        buckets.setdefault(bucket, []).append(i)
    groups = [buckets[bucket] for bucket in sorted(buckets)]

    def means(channel: Sequence[float | None] | None, *, zero_is_missing: bool = False) -> list[float | None] | None:
        if channel is None:
            return None
        return [_mean([channel[i] for i in group if not (zero_is_missing and channel[i] == 0)]) for group in groups]

    latitude: list[float | None] | None = None
    longitude: list[float | None] | None = None
    if samples.latitude is not None and samples.longitude is not None:
        latitude, longitude = [], []
        for group in groups:
            both = [i for i in group if samples.latitude[i] is not None and samples.longitude[i] is not None]
            latitude.append(_mean([samples.latitude[i] for i in both]))
            longitude.append(_mean_longitude([samples.longitude[i] for i in both]))
    return activity_streams_contracts.ParsedSamples(
        offsets_ms=[round(sum(offsets[i] for i in group) / len(group)) for group in groups],
        latitude=latitude,
        longitude=longitude,
        elevation=means(samples.elevation),
        heart_rate=means(samples.heart_rate, zero_is_missing=True),
        power=means(samples.power),
        cadence=means(samples.cadence),
        speed=means(samples.speed),
        temperature=means(samples.temperature),
        distance=means(samples.distance),
    )
