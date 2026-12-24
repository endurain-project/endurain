"""Pure maths on an activity's columnar samples: route, downsampling and pace.

No session, no ORM and no other module: every function takes values and returns values.
"""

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
