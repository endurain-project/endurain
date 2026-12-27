"""The fastest distances and highest mean powers of an activity's samples.

Pure computation over samples: no session, no ORM, no other module.

An effort is measured in elapsed time, so a pause inside it costs its time, unlike the peaks of ``peaks``, which
never span one. The best 20 min power here can therefore differ from ``activity_peaks.power_20m``: for a threshold
test a pause is rest, so the window stays within one stretch of recording; for a best effort it is time the rider took,
so the window may cross it, with no power while it lasts.

The sport is not looked at and no value is judged believable or not: the efforts are what the samples say.
"""

import statistics
from itertools import pairwise

import numpy as np

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.computation as activities_computation

#: A distance curve: the sample times in milliseconds from the activity start, and the distance covered at each.
type _Curve = tuple[list[int], list[float]]

#: The decimals of a second a fastest time is kept to. The distances are floating point and stored as ``REAL``, so a
#: time interpolated on them is off by up to a few milliseconds, and a time shown cut to the second would lose one.
_TIME_DECIMALS = 2


def _recorded_distance(samples: activity_streams_contracts.ParsedSamples) -> _Curve | None:
    """Return the curve of the distance channel.

    Args:
        samples: The activity's samples.

    Returns:
        The samples that hold a distance; ``None`` when fewer than two do, which measures none.
    """
    if samples.distance is None:
        return None
    measured = [
        (offset, distance)
        for offset, distance in zip(samples.offsets_ms, samples.distance, strict=True)
        if distance is not None
    ]
    if len(measured) < 2:
        return None
    return [offset for offset, _ in measured], [distance for _, distance in measured]


def _position_distance(samples: activity_streams_contracts.ParsedSamples) -> _Curve | None:
    """Return the running total of the steps between positions, as the import measures a recording without a distance.

    The straight line across a pause of the recording adds nothing; the one across samples that only lost their
    position does.

    Args:
        samples: The activity's samples.

    Returns:
        The samples that hold a position; ``None`` when fewer than two do.
    """
    if samples.latitude is None or samples.longitude is None:
        return None
    rows = [
        row
        for row, (latitude, longitude) in enumerate(zip(samples.latitude, samples.longitude, strict=True))
        if latitude is not None and longitude is not None
    ]
    if len(rows) < 2:
        return None
    runs = activities_computation.continuous_segments(
        activities_computation.seconds_from_first(samples.offsets_ms),
        activities_computation.offsets_pause_threshold_seconds(samples.offsets_ms),
    )
    steps = activities_computation.step_distances(
        samples.latitude, samples.longitude, run_starts={run.start for run in runs}
    )
    covered = np.cumsum(steps)
    return [samples.offsets_ms[row] for row in rows], covered[rows].tolist()


def _speed_distance(samples: activity_streams_contracts.ParsedSamples) -> _Curve | None:
    """Return the distance the speed adds up to, by trapezoids between samples.

    A sample without a speed belongs to another channel and is left out; 0 m/s is a value. A gap longer than the pause
    threshold of the speed's own samples adds nothing.

    Args:
        samples: The activity's samples.

    Returns:
        The samples that hold a speed; ``None`` when fewer than two do.
    """
    if samples.speed is None:
        return None
    measured = [
        (offset, speed) for offset, speed in zip(samples.offsets_ms, samples.speed, strict=True) if speed is not None
    ]
    if len(measured) < 2:
        return None
    offsets_ms = [offset for offset, _ in measured]
    speeds = np.array([speed for _, speed in measured], dtype=float)
    gaps = np.diff(np.array(offsets_ms, dtype=float)) / 1000
    threshold = activities_computation.offsets_pause_threshold_seconds(offsets_ms)
    steps = np.where(gaps <= threshold, (speeds[:-1] + speeds[1:]) / 2 * gaps, 0.0)
    return offsets_ms, np.concatenate(([0.0], np.cumsum(steps))).tolist()


def _effort(
    kind: activity_streams_constants.EffortKind, value: float, first_offset_ms: int, start: float, end: float
) -> activity_streams_contracts.BestEffort:
    """Build an effort from a window timed in seconds after the first sample of its series.

    Args:
        kind: What is measured.
        value: The effort's value.
        first_offset_ms: The first sample's time, in milliseconds from the activity start.
        start: The window's start in seconds after that sample.
        end: The window's end in seconds after that sample.

    Returns:
        The effort, its end at least a millisecond after its start.
    """
    start_offset_ms = first_offset_ms + round(start * 1000)
    return activity_streams_contracts.BestEffort(
        kind=kind,
        value=value,
        start_offset_ms=start_offset_ms,
        end_offset_ms=max(first_offset_ms + round(end * 1000), start_offset_ms + 1),
    )


def _distance_efforts(
    samples: activity_streams_contracts.ParsedSamples,
) -> list[activity_streams_contracts.BestEffort]:
    """Return the fastest time over each distance the samples cover.

    Samples that end within the tolerance short of a distance cover it with all they have. A distance that jumps, as a
    device's counter can, gives a time no athlete could run; which part of a jump is real is not known, so it is stored
    as it is, for the reader to leave out.

    The distance is the recorded one; without it, the one between positions; without those, the one the speed adds
    up to.

    Args:
        samples: The activity's samples.

    Returns:
        The efforts, from the shortest distance to the longest.
    """
    curve = _recorded_distance(samples) or _position_distance(samples) or _speed_distance(samples)
    if curve is None:
        return []
    offsets_ms, distances = curve
    covered = max(distances) - distances[0]
    windows = activities_computation.fastest_windows(
        activities_computation.seconds_from_first(offsets_ms),
        distances,
        [
            covered if 0 < meters - covered <= activity_streams_constants.DISTANCE_TOLERANCE_METERS else meters
            for meters in activity_streams_constants.EFFORT_DISTANCE_METERS.values()
        ],
    )
    return [
        _effort(kind, round(window[1] - window[0], _TIME_DECIMALS), offsets_ms[0], *window)
        for kind, window in zip(activity_streams_constants.EFFORT_DISTANCE_METERS, windows, strict=True)
        if window is not None
    ]


def _power_efforts(samples: activity_streams_contracts.ParsedSamples) -> list[activity_streams_contracts.BestEffort]:
    """Return the highest mean power over each window the power samples span.

    A sample without a power value belongs to another channel and is left out; 0 W is a value. The last value before a
    pause of the power samples holds for their usual interval, as any other does, and then the power is 0 until they
    resume. A window whose best mean is 0 W is no effort.

    Args:
        samples: The activity's samples.

    Returns:
        The efforts, from the shortest window to the longest.
    """
    if samples.power is None:
        return []
    measured = [
        (offset, power) for offset, power in zip(samples.offsets_ms, samples.power, strict=True) if power is not None
    ]
    gaps = [after - before for (before, _), (after, _) in pairwise(measured) if after > before]
    if not gaps:
        return []
    threshold_ms = activities_computation.offsets_pause_threshold_seconds([offset for offset, _ in measured]) * 1000
    interval_ms = statistics.median_low(gaps)
    filled = measured[:1]
    for (before, _), (offset, power) in pairwise(measured):
        if offset - before > threshold_ms:
            filled.append((before + interval_ms, 0.0))
        filled.append((offset, power))
    offsets_ms = [offset for offset, _ in filled]
    windows = activities_computation.best_windows(
        activities_computation.seconds_from_first(offsets_ms),
        [power for _, power in filled],
        list(activity_streams_constants.EFFORT_POWER_SECONDS.values()),
    )
    return [
        _effort(kind, window[0], offsets_ms[0], window[1], window[1] + seconds)
        for (kind, seconds), window in zip(
            activity_streams_constants.EFFORT_POWER_SECONDS.items(), windows, strict=True
        )
        if window is not None and window[0] > 0
    ]


def best_efforts_of(
    samples: activity_streams_contracts.ParsedSamples,
) -> list[activity_streams_contracts.BestEffort]:
    """Compute the best efforts of an activity's samples.

    Args:
        samples: The activity's samples.

    Returns:
        One effort per distance and power window the samples are long enough for, a power above 0 W.
    """
    return [*_distance_efforts(samples), *_power_efforts(samples)]
