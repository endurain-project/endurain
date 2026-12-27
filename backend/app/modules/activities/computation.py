"""Pure activity metric computations, published by the activities module.

Turn raw waypoint streams into activity metrics (speed, elevation, pace,
averages, normalized power). Side-effect-free: no network, database or
filesystem I/O, and no import of any other module.

Module-level rather than inside a sub-package because two consumers need it:
the file parsers and the Strava adapter, which is outside this module.
"""

import bisect
import statistics
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import numpy as np
from geopy.distance import geodesic, great_circle

#: The version of this analysis. Bump it whenever a change alters the values the analysis computes; the reprocess data
#: migration then recomputes every activity stored below it from its retained file. Ingestion stamps each new activity
#: with the current version, and a profile restore leaves 0 so a restored row is reprocessed from its restored file.
ANALYSIS_VERSION = 2

_NP_WINDOW_SECONDS = 30

# Minimum gap in seconds between two consecutive trackpoints that counts as a
# recording pause. GPS devices record every 1-5 s (smart recording modes
# occasionally stretch further), so 15 s tolerates dropped fixes while real
# pauses (issue #571) are typically well above it. Gaps strictly greater than
# the pause threshold are excluded from timer time and from the distance
# accumulated across the gap.
PAUSE_DETECTION_THRESHOLD_SECONDS: float = 15.0

# Sparse tracks (e.g. 30 s or 60 s battery-saving recording) sample above the
# minimum, so the pause threshold is this many times the track's median
# sampling interval when that is larger. Below the minimum gap count a median
# cannot tell sparse sampling from a pause, so the minimum threshold applies.
PAUSE_DETECTION_SAMPLING_FACTOR: float = 3.0
PAUSE_DETECTION_MIN_GAPS_FOR_MEDIAN: int = 3

#: The slowest speed in m/s at which a step between two samples counts as moving.
MOVING_SPEED_MINIMUM = 0.5

#: The slowest speed in m/s that is still moving on water, where swimmers and paddlers go slower than on land.
MOVING_SPEED_MINIMUM_ON_WATER = 0.3

#: The span in seconds of the window whose straight-line distance decides whether a recording is moving.
MOVING_WINDOW_SECONDS = 10.0

#: The shortest span in seconds a step's speed is measured over when it decides whether a recording is moving.
MOVING_STEP_SECONDS = 1.0

#: The length in seconds of the window whose mean speed is the maximum speed.
MAX_SPEED_WINDOW_SECONDS = 5.0


def step_distance(prev_latitude: float, prev_longitude: float, latitude: float, longitude: float) -> float:
    """Return the geodesic distance in metres between two positions.

    Args:
        prev_latitude: First latitude (decimal degrees).
        prev_longitude: First longitude (decimal degrees).
        latitude: Second latitude (decimal degrees).
        longitude: Second longitude (decimal degrees).

    Returns:
        The geodesic distance.
    """
    return geodesic((prev_latitude, prev_longitude), (latitude, longitude)).meters


def step_distances(
    lats: Sequence[float | None], lons: Sequence[float | None], run_starts: Collection[int]
) -> list[float]:
    """Return the geodesic distance in metres from the previous positioned sample of the run, for every sample.

    Each step is measured once here, for the speed, the moving distance and the automatic laps to share.

    Args:
        lats: Latitude of each sample, ``None`` where it has no position.
        lons: Longitude of each sample, ``None`` where it has no position.
        run_starts: The sample indexes that start a new run of recording, after a pause or a gap.

    Returns:
        One distance per sample: 0 for a sample without a position and for the first positioned sample of a run.
    """
    distances = [0.0] * len(lats)
    previous: tuple[float, float] | None = None
    for row, (lat, lon) in enumerate(zip(lats, lons, strict=True)):
        if row in run_starts:
            previous = None
        if lat is None or lon is None:
            continue
        if previous is not None:
            distances[row] = step_distance(*previous, lat, lon)
        previous = (lat, lon)
    return distances


def calculate_step_speed(prev_time: datetime | None, waypoint_time: datetime, distance: float) -> float:
    """Compute the m/s speed over the real time step between two positions.

    Args:
        prev_time: Previous position timestamp; ``None`` returns 0.
        waypoint_time: Current position timestamp.
        distance: The geodesic distance in metres between the two positions.

    Returns:
        The distance over the elapsed seconds, sub-second steps included; 0 when the clock does not advance or there
        is no previous position.
    """
    if prev_time is None:
        return 0
    seconds = (waypoint_time - prev_time).total_seconds()
    if seconds <= 0:
        return 0
    return distance / seconds


ELEVATION_SMOOTHING_SECONDS = 10.0

#: The fewest sample gaps the elevation smoothing window spans: ten, as 10 s does at 1 Hz.
ELEVATION_SMOOTHING_SAMPLES = 10
ELEVATION_HYSTERESIS = 3.0


def smooth_elevation(times: Sequence[float], values: Sequence[float]) -> list[float]:
    """Smooth an elevation series with a centred time-window mean.

    Each sample becomes the mean of every sample within half the window either side of it, ends included. The window
    is ``ELEVATION_SMOOTHING_SECONDS``, widened to ``ELEVATION_SMOOTHING_SAMPLES`` times the median gap between samples
    when the recording is sparser, so a 5 s or 10 s recording averages as many samples as a 1 Hz one and its noise is
    smoothed alike instead of passing the hysteresis as climbs. The samples may come in any order; the result is in
    the order given. Every value must be a number.

    Args:
        times: Sample times in seconds.
        values: The altitude in metres at each time.

    Returns:
        The smoothed altitudes, one per sample; empty for no samples.
    """
    if not len(times):
        return []
    order = np.argsort(np.asarray(times, dtype=float), kind="stable")
    instants = np.asarray(times, dtype=float)[order]
    cumulative = np.concatenate(([0.0], np.cumsum(np.asarray(values, dtype=float)[order])))
    gaps = np.diff(instants)
    sampling = float(np.median(gaps)) if len(gaps) else 0.0
    half = max(ELEVATION_SMOOTHING_SECONDS, ELEVATION_SMOOTHING_SAMPLES * sampling) / 2
    first = np.searchsorted(instants, instants - half, side="left")
    last = np.searchsorted(instants, instants + half, side="right")
    smoothed = np.empty(len(instants))
    smoothed[order] = (cumulative[last] - cumulative[first]) / (last - first)
    return smoothed.tolist()


def elevation_steps(values: Sequence[float]) -> tuple[list[float], list[float]]:
    """Count the climbing and descending of a smoothed elevation series with a hysteresis.

    A reference level starts at the first value. A value at least ``ELEVATION_HYSTERESIS`` metres above it counts the
    rise as gain, and one at least that far below counts the drop as loss; either moves the reference to that value.
    The gain and loss are returned at the sample that confirms them, so the total of any run of samples is the sum
    of its entries and runs that follow one another add up to the whole series.

    Args:
        values: The smoothed altitudes in metres, in recording order.

    Returns:
        The gain and the loss counted at each sample, in metres; both empty for no samples.
    """
    gains = [0.0] * len(values)
    losses = [0.0] * len(values)
    reference = values[0] if len(values) else 0.0
    for i, value in enumerate(values):
        change = value - reference
        if change >= ELEVATION_HYSTERESIS:
            gains[i] = change
            reference = value
        elif change <= -ELEVATION_HYSTERESIS:
            losses[i] = -change
            reference = value
    return gains, losses


def average_speed_and_pace(distance: float, duration_seconds: float) -> tuple[float | None, float | None]:
    """Derive the average speed and pace of an activity that has only a distance and a duration.

    For an activity entered by hand, which has no samples to measure them from.

    Args:
        distance: Total distance in meters.
        duration_seconds: The time the distance was covered in, in seconds.

    Returns:
        The average speed in m/s and the average pace in s/m; both ``None`` when the distance or the duration is not
        positive.
    """
    if distance <= 0 or duration_seconds <= 0:
        return None, None
    return distance / duration_seconds, duration_seconds / distance


def calculate_pace_from_duration(
    distance: float,
    duration_seconds: float,
) -> float:
    """Compute average pace (seconds per meter) from an active duration.

    Mirrors the FIT importer semantics (pace = timer time / distance) so
    GPX/TCX imports exclude recording pauses from pace (issue #571).

    Args:
        distance: Total distance in meters.
        duration_seconds: Active (timer) time in seconds.

    Returns:
        Pace in s/m, or 0 when ``distance`` is 0 or the duration is not
        positive.
    """
    if distance == 0 or duration_seconds <= 0:
        return 0

    return duration_seconds / distance


#: The instant sample offsets are counted from; only the gaps between samples matter to the pause threshold.
OFFSET_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def seconds_from_first(offsets_ms: Sequence[int]) -> list[float]:
    """Return sample times in seconds counted from the first sample.

    The times come from the whole milliseconds between samples, so a stretch as long as a window measures exactly
    that long. Seconds counted from the activity start would not always add up to it in floating point, and the
    stretch would then be too short for its window.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start, in order.

    Returns:
        One time per sample, the first 0; empty for no samples.
    """
    return [(offset - offsets_ms[0]) / 1000 for offset in offsets_ms]


def pause_threshold_seconds(times: list[datetime]) -> float:
    """Return the gap in seconds above which a trackpoint gap is a pause.

    The threshold is ``PAUSE_DETECTION_SAMPLING_FACTOR`` times the median
    positive gap between consecutive timestamps, but never below
    ``PAUSE_DETECTION_THRESHOLD_SECONDS``. The median is unaffected by the
    few long gaps that real pauses produce. With fewer than
    ``PAUSE_DETECTION_MIN_GAPS_FOR_MEDIAN`` positive gaps the minimum is
    returned.

    Args:
        times: Trackpoint timestamps in recording order, without ``None``
            entries.

    Returns:
        The pause threshold in seconds.
    """
    gaps = [(b - a).total_seconds() for a, b in pairwise(times)]
    positive_gaps = [gap for gap in gaps if gap > 0]
    if len(positive_gaps) < PAUSE_DETECTION_MIN_GAPS_FOR_MEDIAN:
        return PAUSE_DETECTION_THRESHOLD_SECONDS
    return max(
        PAUSE_DETECTION_THRESHOLD_SECONDS,
        PAUSE_DETECTION_SAMPLING_FACTOR * statistics.median(positive_gaps),
    )


def offsets_pause_threshold_seconds(offsets_ms: Sequence[int]) -> float:
    """Return :func:`pause_threshold_seconds` of samples timed in milliseconds from the activity start.

    Args:
        offsets_ms: Each sample's time, in recording order.

    Returns:
        The pause threshold in seconds.
    """
    return pause_threshold_seconds([OFFSET_EPOCH + timedelta(milliseconds=offset) for offset in offsets_ms])


def held_seconds(times: Sequence[float], max_gap: float) -> np.ndarray:
    """Return the time each sample holds until the next one, capped at ``max_gap``.

    Each weight is the gap to the next distinct instant, capped at ``max_gap`` so a pause weighs nothing beyond it.
    The last instant holds nothing, so a series on one instant holds no time at all. Samples sharing an instant share
    its time equally, so a stream stamped to the whole second keeps every sample of a second.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        max_gap: The longest weight in seconds a sample can hold, the pause threshold.

    Returns:
        One weight in seconds per sample, in the order of ``times``.
    """
    instants, group = np.unique(np.array(times, dtype=float), return_inverse=True)
    per_instant = np.append(np.clip(np.diff(instants), 0.0, max_gap), 0.0)
    return per_instant[group] / np.bincount(group)[group]


def held_samples(
    offsets_ms: Sequence[int], values: Sequence[float | None], *, zero_counts: bool
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return which samples of one channel hold time, with their values and the seconds each holds.

    Each sample holds its value until the next sample, capped at the pause threshold of the channel's own samples,
    so a smart recording that stores a value for ten seconds counts ten seconds, and a pause adds no more than the
    threshold. Samples sharing an instant share it. A sample without a value is another channel's: the value before
    it holds through it. A value below 0, or of 0 when zeros do not count, is a dropout: it is left out together with
    its time, so the value before it gains none of it.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        values: Each sample's value in the channel's unit, ``None`` where it has none; aligned with ``offsets_ms``.
        zero_counts: Whether a value of 0 is a measurement (power: coasting) and not a dropout (heart rate, speed).

    Returns:
        The index of each such sample in ``offsets_ms``, its value and the seconds it holds, in recording order; all
        empty when no sample holds a kept value.
    """
    measured = [
        (index, offset, value)
        for index, (offset, value) in enumerate(zip(offsets_ms, values, strict=True))
        if value is not None
    ]
    # The channel's own sampling sets the threshold, not the samples of the other channels in between.
    threshold = offsets_pause_threshold_seconds([offset for _, offset, _ in measured])
    # Held over every sample of the channel, dropouts included, so a dropout keeps its own time and is then left out.
    held_all = held_seconds([offset / 1000 for _, offset, _ in measured], threshold)
    kept = [
        (index, value, seconds)
        for (index, _, value), seconds in zip(measured, held_all, strict=True)
        if value > 0 or (zero_counts and value == 0)
    ]
    return (
        np.array([index for index, _, _ in kept], dtype=int),
        np.array([value for _, value, _ in kept], dtype=float),
        np.array([seconds for _, _, seconds in kept], dtype=float),
    )


def held_values(
    offsets_ms: Sequence[int], values: Sequence[float | None], *, zero_counts: bool
) -> tuple[np.ndarray, np.ndarray]:
    """Return the values of one channel's samples that hold time, with the seconds each holds.

    The time is held as :func:`held_samples` says.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        values: Each sample's value in the channel's unit, ``None`` where it has none; aligned with ``offsets_ms``.
        zero_counts: Whether a value of 0 is a measurement (power: coasting) and not a dropout (heart rate, speed).

    Returns:
        The values and the seconds each holds, in recording order; both empty when no sample holds a kept value.
    """
    _, kept_values, seconds = held_samples(offsets_ms, values, zero_counts=zero_counts)
    return kept_values, seconds


def time_weighted_mean(times: Sequence[float], values: Sequence[float | None], max_gap: float) -> float | None:
    """Return the mean of ``values`` with each sample weighted by the time it holds until the next one.

    A sample that is ``None`` is left out together with its time, so its neighbours gain none of it. Each weight is
    capped at ``max_gap``, so a pause weighs nothing beyond it. The last instant weighs nothing; when the kept samples
    hold no time at all, their plain mean is returned. Samples sharing an instant share its time equally, so a stream
    stamped to the whole second keeps every sample of a second.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        values: The value at each time, ``None`` where the channel has none.
        max_gap: The longest weight in seconds a sample can hold, the pause threshold.

    Returns:
        The time-weighted mean; ``None`` when no sample has a value.
    """
    weighted = zip(held_seconds(times, max_gap), values, strict=True)
    kept = [(weight, value) for weight, value in weighted if value is not None]
    if not kept:
        return None
    weights = np.array([weight for weight, _ in kept], dtype=float)
    kept_values = np.array([value for _, value in kept], dtype=float)
    total = weights.sum()
    if total == 0.0:
        return float(kept_values.mean())
    return float(np.dot(weights, kept_values) / total)


def normalized_power(times: Sequence[float], values: Sequence[float | None], max_gap: float) -> float | None:
    """Return the normalized power (Coggan) of a power series.

    The series is resampled to 1 Hz over the time it was recorded: each sample holds its value until the next one,
    and each second is the average power over that second, so a power meter faster than 1 Hz keeps every reading and
    a smart-recording file its held values. A sample followed by a gap longer than ``max_gap``, and the last sample,
    hold only their own second, so a pause adds no seconds and is not zero-filled. Samples sharing one instant are
    averaged. A sample is left out together with its time when its power is ``None``; a power of 0 counts. The result
    is the 4th root of the mean 4th power of the 30 s rolling mean.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        values: The power at each time, ``None`` where the channel has none.
        max_gap: The longest gap in seconds that a sample still holds its value through, the pause threshold.

    Returns:
        The normalized power in watts; ``None`` when fewer than 30 seconds of power remain.
    """
    kept = [(time, value) for time, value in zip(times, values, strict=True) if value is not None]
    if not kept:
        return None
    instants, group = np.unique(np.array([time for time, _ in kept], dtype=float), return_inverse=True)
    means = np.bincount(group, weights=np.array([value for _, value in kept], dtype=float)) / np.bincount(group)
    steps = np.diff(instants)
    held = np.append(np.where(steps <= max_gap, steps, 1.0), 1.0)
    elapsed = np.concatenate(([0.0], np.cumsum(held)))
    energy = np.concatenate(([0.0], np.cumsum(means * held)))
    whole_seconds = int(np.floor(elapsed[-1]))
    if whole_seconds < _NP_WINDOW_SECONDS:
        return None
    return float(_mean_fourth_power_of_rolling_mean(elapsed, energy, whole_seconds) ** 0.25)


def _sum_of_fourth_powers(first: np.ndarray, slope: np.ndarray, count: np.ndarray) -> np.ndarray:
    """Return, per row, the sum of ``(first + slope * j) ** 4`` for ``j`` from 0 to ``count - 1``.

    Args:
        first: The first term of each arithmetic progression.
        slope: The step of each.
        count: The number of terms of each.

    Returns:
        The sums, from the closed forms of the power sums of ``j``.
    """
    last = count - 1.0
    power_1 = last * count / 2.0
    power_2 = last * count * (2.0 * last + 1.0) / 6.0
    power_3 = power_1**2
    power_4 = last * count * (2.0 * last + 1.0) * (3.0 * last**2 + 3.0 * last - 1.0) / 30.0
    return (
        first**4 * count
        + 4.0 * first**3 * slope * power_1
        + 6.0 * first**2 * slope**2 * power_2
        + 4.0 * first * slope**3 * power_3
        + slope**4 * power_4
    )


def _mean_fourth_power_of_rolling_mean(elapsed: np.ndarray, energy: np.ndarray, whole_seconds: int) -> float:
    """Return the mean 4th power of the 30 s rolling mean of a piecewise-linear cumulative energy, per whole second.

    The rolling mean at second ``t`` is ``(energy(t + 30) - energy(t)) / 30``. It is linear in ``t`` between two
    consecutive knots of the energy curve or of the curve shifted by 30 s, so each stretch is summed in closed form and
    the work follows the number of samples, not the seconds they span.

    Args:
        elapsed: The knots' elapsed seconds, from 0.
        energy: The cumulative energy at each knot.
        whole_seconds: The whole seconds of ``elapsed``, at least the window.

    Returns:
        The mean 4th power of the rolling means at seconds ``0`` to ``whole_seconds - 30``.
    """
    window = float(_NP_WINDOW_SECONDS)
    last_start = float(whole_seconds - _NP_WINDOW_SECONDS)

    def rolling(at: np.ndarray) -> np.ndarray:
        return (np.interp(at + window, elapsed, energy) - np.interp(at, elapsed, energy)) / window

    edges = np.unique(np.clip(np.concatenate((elapsed, elapsed - window, [0.0, last_start])), 0.0, last_start))
    starts = np.ceil(edges[:-1])
    counts = np.maximum(np.ceil(edges[1:]) - starts, 0.0)
    slopes = (rolling(edges[1:]) - rolling(edges[:-1])) / np.diff(edges)
    total = float(np.sum(_sum_of_fourth_powers(rolling(starts), slopes, counts))) + float(
        rolling(np.array([last_start]))[0] ** 4
    )
    return total / (whole_seconds - _NP_WINDOW_SECONDS + 1)


def continuous_segments(times: Sequence[float], max_gap: float) -> list[slice]:
    """Split a series where the gap to the next instant is longer than ``max_gap``.

    Args:
        times: Sample times in seconds, in recording order.
        max_gap: The longest gap in seconds inside one stretch of recording, the pause threshold.

    Returns:
        One slice per stretch of continuous recording, in order, covering every index of ``times``; empty for no times.
    """
    if len(times) == 0:
        return []
    breaks = np.flatnonzero(np.diff(np.array(times, dtype=float)) > max_gap) + 1
    bounds = [0, *(int(index) for index in breaks), len(times)]
    return [slice(start, stop) for start, stop in pairwise(bounds)]


def _energy_curve(times: Sequence[float], values: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    """Return the knots and cumulative integral of a series that holds each instant's mean until the next instant.

    Samples sharing an instant are averaged and the last instant holds nothing. ``normalized_power`` does not share
    this step: it collapses a pause to one second, while the peaks are taken inside one segment that has no pause.

    Args:
        times: Sample times in seconds of one continuous segment, in recording order, at least one.
        values: The value at each time, none missing.

    Returns:
        The elapsed seconds of each distinct instant from the first, and the integral of the held values up to each.
    """
    instants, group = np.unique(np.array(times, dtype=float), return_inverse=True)
    means = np.bincount(group, weights=np.array(values, dtype=float)) / np.bincount(group)
    elapsed = instants - instants[0]
    energy = np.concatenate(([0.0], np.cumsum(means[:-1] * np.diff(elapsed))))
    return elapsed, energy


def best_windows(
    times: Sequence[float], values: Sequence[float], window_lengths: Sequence[float]
) -> list[tuple[float, float] | None]:
    """Return, for each window length, the window of time with the highest mean of ``values``.

    Each instant's mean holds until the next instant and the last instant holds nothing; samples sharing an instant are
    averaged. The mean over ``[s, s + W]`` is ``(energy(s + W) - energy(s)) / W``, linear in ``s`` between two
    consecutive knots of the energy curve or of the curve shifted by ``W``. So its maximum lies at one of those knots,
    the same argument ``_mean_fourth_power_of_rolling_mean`` makes, and only those starts are evaluated. The energy
    curve is built once for all the lengths.

    A value holds across any gap, so the series is one continuous segment, or a gap in it is filled by the caller.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        values: The value at each time, none missing.
        window_lengths: The window lengths in seconds.

    Returns:
        One entry per length, in order: the best mean and the start of its window in seconds after the first instant,
        the earliest of equal windows; ``None`` when the series is shorter than the window.
    """
    if len(times) == 0:
        return [None] * len(window_lengths)
    elapsed, energy = _energy_curve(times, values)

    def best(window: float) -> tuple[float, float] | None:
        if elapsed[-1] < window:
            return None
        starts = np.unique(np.clip(np.concatenate((elapsed, elapsed - window)), 0.0, elapsed[-1] - window))
        means = (np.interp(starts + window, elapsed, energy) - np.interp(starts, elapsed, energy)) / window
        highest = int(np.argmax(means))
        return float(means[highest]), float(starts[highest])

    return [best(window) for window in window_lengths]


def best_window_mean(times: Sequence[float], values: Sequence[float], window_seconds: float) -> float | None:
    """Return the highest mean of ``values`` over a window of time inside one continuous segment.

    The window is the one :func:`best_windows` finds.

    Args:
        times: Sample times in seconds of one continuous segment, in recording order; sub-second values are allowed.
        values: The value at each time, none missing.
        window_seconds: The window length in seconds.

    Returns:
        The best mean; ``None`` when the segment is shorter than the window.
    """
    [best] = best_windows(times, values, [window_seconds])
    return None if best is None else best[0]


def _quickest_from_samples(times: np.ndarray, distances: np.ndarray, reach: float) -> tuple[float, float] | None:
    """Return the shortest window that starts at a sample and covers ``reach``.

    Args:
        times: The instants in seconds, ascending.
        distances: The distance covered at each instant, never decreasing.
        reach: The distance to cover, above 0.

    Returns:
        The start and the end of the window, its end interpolated between the samples around it; ``None`` when no
        sample has that much distance after it.
    """
    targets = distances + reach
    ends = np.searchsorted(distances, targets, side="left")
    starts = np.flatnonzero(ends < len(distances))
    if not starts.size:
        return None
    ends = ends[starts]
    # distances[ends - 1] < targets <= distances[ends], so no divisor is 0.
    before = distances[ends - 1]
    fraction = (targets[starts] - before) / (distances[ends] - before)
    arrivals = times[ends - 1] + fraction * (times[ends] - times[ends - 1])
    best = int(np.argmin(arrivals - times[starts]))
    return float(times[starts[best]]), float(arrivals[best])


def fastest_windows(
    times: Sequence[float], distances: Sequence[float], reaches: Sequence[float]
) -> list[tuple[float, float] | None]:
    """Return, for each distance, the shortest window of time that covers it.

    The distance is linear between samples. The time to cover ``reach`` from a point is then linear between the
    points where the window starts or ends at a sample, so the shortest window does one or the other, and both are
    searched: the windows that end at a sample are those that start at one with time and distance reversed.

    A distance that goes back is held at the highest seen. Samples sharing an instant stand for one point with their
    mean distance, as their values are averaged in :func:`best_windows`, so no distance is covered in no time; the
    first and the last instant keep their first and last distance, so the whole distance stays covered.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        distances: The distance covered at each time, in meters, none missing.
        reaches: The distances to cover, in meters, each above 0.

    Returns:
        One entry per reach, in order: the start and the end of the window in the time base of ``times``; ``None``
        when the whole distance covered is shorter than the reach.
    """
    if len(times) == 0:
        return [None] * len(reaches)
    covered = np.maximum.accumulate(np.array(distances, dtype=float))
    covered -= covered[0]
    instants, group = np.unique(np.array(times, dtype=float), return_inverse=True)
    curve = np.bincount(group, weights=covered) / np.bincount(group)
    curve[0], curve[-1] = covered[0], covered[-1]

    def quickest(reach: float) -> tuple[float, float] | None:
        found: list[tuple[float, float]] = []
        if forward := _quickest_from_samples(instants, curve, reach):
            found.append(forward)
        if backward := _quickest_from_samples(-instants[::-1], -curve[::-1], reach):
            # Reversed, a window reads (-end, -start).
            found.append((-backward[1], -backward[0]))
        return min(found, key=lambda window: window[1] - window[0], default=None)

    return [quickest(reach) for reach in reaches]


def best_normalized_power(times: Sequence[float], values: Sequence[float], window_seconds: int) -> float | None:
    """Return the highest normalized power over a window of time inside one continuous segment.

    The segment is read the way ``best_window_mean`` reads it. The 30 s rolling mean is taken at each whole second from
    the start, as ``normalized_power`` does; the normalized power of a window is the 4th root of the mean 4th power of
    the ``window_seconds - 30 + 1`` rolling means it holds, and the highest of those is returned.

    Args:
        times: Sample times in seconds of one continuous segment, in recording order; sub-second values are allowed.
        values: The power at each time, none missing.
        window_seconds: The window length in whole seconds, at least 30.

    Returns:
        The best normalized power in watts; ``None`` when the segment is shorter than the window.
    """
    if len(times) == 0:
        return None
    elapsed, energy = _energy_curve(times, values)
    whole_seconds = int(np.floor(elapsed[-1]))
    if whole_seconds < window_seconds:
        return None
    starts = np.arange(whole_seconds - _NP_WINDOW_SECONDS + 1, dtype=float)
    ends = starts + _NP_WINDOW_SECONDS
    rolling = (np.interp(ends, elapsed, energy) - np.interp(starts, elapsed, energy)) / _NP_WINDOW_SECONDS
    cumulative = np.concatenate(([0.0], np.cumsum(rolling**4)))
    count = window_seconds - _NP_WINDOW_SECONDS + 1
    return float(np.max((cumulative[count:] - cumulative[:-count]) / count) ** 0.25)


def trailing_speeds(
    times: Sequence[float],
    lats: Sequence[float | None],
    lons: Sequence[float | None],
    run_starts: Collection[int],
) -> list[float | None]:
    """Return each sample's speed over at least the last ``MOVING_STEP_SECONDS`` of its run.

    The speed is the straight-line distance from the latest positioned sample at least that long before (the run's
    first, early in the run) over the time between them. At 1 Hz it is the step's own speed; a sub-second recording
    whose position updates every other sample, steps of 0 and twice the speed, gets its true speed instead.

    Args:
        times: Sample times in seconds, in recording order.
        lats: Latitude of each sample, ``None`` where it has no position.
        lons: Longitude of each sample, ``None`` where it has no position.
        run_starts: The sample indexes that start a new run of recording, after a pause or a gap.

    Returns:
        The speed in m/s of each sample; ``None`` for a sample without a position, the first of its run, or one whose
        span covers no time.
    """
    speeds: list[float | None] = [None] * len(times)
    bounds = [0, *sorted(start for start in run_starts if 0 < start < len(times)), len(times)]
    for first, last in pairwise(bounds):
        rows = [row for row in range(first, last) if lats[row] is not None and lons[row] is not None]
        run_times = [times[row] for row in rows]
        for row in rows[1:]:
            anchor = rows[max(bisect.bisect_right(run_times, times[row] - MOVING_STEP_SECONDS) - 1, 0)]
            span = times[row] - times[anchor]
            if span > 0:
                metres = great_circle((lats[anchor], lons[anchor]), (lats[row], lons[row])).meters
                speeds[row] = metres / span
    return speeds


def displacement_speeds(
    times: Sequence[float],
    lats: Sequence[float | None],
    lons: Sequence[float | None],
    run_starts: Collection[int],
) -> list[float | None]:
    """Return each sample's speed over a ``MOVING_WINDOW_SECONDS`` window inside its run.

    The window is centred on the sample where it fits; near either end of the run it is shifted inward, so it starts at
    the run's first sample or ends at its last, and only a run shorter than the window uses the whole run. The speed
    is the straight-line distance between the first and the last positioned sample of the window over the time
    between them. GPS jitter around a place where the athlete stands makes every step look fast but covers no
    distance over the window, so this, not the step speed, tells standing from moving. The window never crosses into
    another run, so a pause does not stretch it.

    Args:
        times: Sample times in seconds, in recording order.
        lats: Latitude of each sample, ``None`` where it has no position.
        lons: Longitude of each sample, ``None`` where it has no position.
        run_starts: The sample indexes that start a new run of recording, after a pause or a gap.

    Returns:
        The speed in m/s of each sample; ``None`` for a sample without a position or whose window covers no time.
    """
    speeds: list[float | None] = [None] * len(times)
    bounds = [0, *sorted(start for start in run_starts if 0 < start < len(times)), len(times)]
    for first, last in pairwise(bounds):
        rows = [row for row in range(first, last) if lats[row] is not None and lons[row] is not None]
        run_times = [times[row] for row in rows]
        if not rows:
            continue
        half = MOVING_WINDOW_SECONDS / 2
        run_start, run_end = run_times[0], run_times[-1]
        for row, time in zip(rows, run_times, strict=True):
            low = min(max(time - half, run_start), max(run_end - MOVING_WINDOW_SECONDS, run_start))
            high = min(low + MOVING_WINDOW_SECONDS, run_end)
            start = rows[bisect.bisect_left(run_times, low)]
            end = rows[bisect.bisect_right(run_times, high) - 1]
            if start == end and start != rows[0]:
                # Sampled too sparsely for two samples to share a window: the step that ends here is all there is.
                start = rows[bisect.bisect_left(run_times, time) - 1]
            span = times[end] - times[start]
            if span > 0:
                metres = great_circle((lats[start], lons[start]), (lats[end], lons[end])).meters
                speeds[row] = metres / span
    return speeds


def moving_step_distances(
    times: Sequence[float],
    lats: Sequence[float | None],
    lons: Sequence[float | None],
    lengths: Sequence[float],
    speeds: Sequence[float | None],
    max_gap: float,
    run_starts: Collection[int],
    *,
    min_speed: float = MOVING_SPEED_MINIMUM,
) -> list[float]:
    """Return the geodesic distance in metres each sample adds as the end of a moving step, from the step lengths.

    A step runs between consecutive positioned samples of one run of recording; it counts when it is at most
    ``max_gap`` long and the speed of the sample that ends it is at least ``min_speed`` (or unknown), so the GPS
    jitter of an athlete standing still adds no distance, as it adds no moving time.

    Args:
        times: Sample times in seconds, in recording order.
        lats: Latitude of each sample, ``None`` where it has no position.
        lons: Longitude of each sample, ``None`` where it has no position.
        lengths: The geodesic distance each sample is from the previous positioned sample, from :func:`step_distances`.
        speeds: The speed in m/s that decides whether the step ending at each sample is moving, ``None`` if unknown.
        max_gap: The longest step in seconds that is still moving, the pause threshold.
        run_starts: The sample indexes that start a new run of recording, after a pause or a gap.
        min_speed: The slowest speed in m/s that is moving.

    Returns:
        One distance per sample: 0 for a sample that ends no moving step.
    """
    distances = [0.0] * len(times)
    previous: int | None = None
    for row, (lat, lon) in enumerate(zip(lats, lons, strict=True)):
        if row in run_starts:
            previous = None
        if lat is None or lon is None:
            continue
        if previous is not None:
            step = times[row] - times[previous]
            speed = speeds[row]
            if 0 < step <= max_gap and (speed is None or speed >= min_speed):
                distances[row] = lengths[row]
        previous = row
    return distances


def moving_distance(
    times: Sequence[float],
    lats: Sequence[float | None],
    lons: Sequence[float | None],
    lengths: Sequence[float],
    speeds: Sequence[float | None],
    max_gap: float,
    run_starts: Collection[int],
    *,
    min_speed: float = MOVING_SPEED_MINIMUM,
) -> float:
    """Return the geodesic distance in metres of the steps :func:`moving_time` counts as moving.

    Args:
        times: Sample times in seconds, in recording order.
        lats: Latitude of each sample, ``None`` where it has no position.
        lons: Longitude of each sample, ``None`` where it has no position.
        lengths: The geodesic distance each sample is from the previous positioned sample, from :func:`step_distances`.
        speeds: The speed in m/s that decides whether the step ending at each sample is moving, ``None`` if unknown.
        max_gap: The longest step in seconds that is still moving, the pause threshold.
        run_starts: The sample indexes that start a new run of recording, after a pause or a gap.
        min_speed: The slowest speed in m/s that is moving.

    Returns:
        The sum of :func:`moving_step_distances`; 0 with fewer than two positioned samples.
    """
    return sum(moving_step_distances(times, lats, lons, lengths, speeds, max_gap, run_starts, min_speed=min_speed))


def lap_closes(step_distances: Sequence[float], lap_length: float) -> list[int]:
    """Return the samples that close a lap when a lap holds ``lap_length`` metres of the cumulative distance.

    A lap closes at the first sample where the cumulative distance reaches the next multiple of ``lap_length``, and the
    whole step ending there belongs to the lap it closes, so the laps add up to the total exactly. A step that crosses
    several multiples closes one lap. The distance left after the last full lap is the last lap and closes at the
    final sample; standing that follows the last full lap, with no distance, belongs to that lap.

    Args:
        step_distances: The distance each sample adds, from :func:`moving_step_distances`.
        lap_length: The cumulative distance in metres that makes a lap.

    Returns:
        The closing sample of each lap in order, the last being the final sample; empty without any distance.
    """
    closes: list[int] = []
    total = 0.0
    boundary = lap_length
    for row, step in enumerate(step_distances):
        total += step
        if total >= boundary:
            closes.append(row)
            boundary = (total // lap_length + 1) * lap_length
    if not total:
        return []
    last = len(step_distances) - 1
    if closes and closes[-1] != last and not sum(step_distances[closes[-1] + 1 :]):
        closes[-1] = last
    elif not closes or closes[-1] != last:
        closes.append(last)
    return closes


def moving_durations(
    times: Sequence[float],
    speeds: Sequence[float | None],
    max_gap: float,
    *,
    min_speed: float = MOVING_SPEED_MINIMUM,
) -> list[float]:
    """Return the seconds of moving each sample adds as the end of a step: the steps at ``min_speed`` or more.

    A step runs from the latest earlier time to the next later one; its speed is that of the sample that ends it. A
    step counts when its time is at most ``max_gap`` (a longer one is a pause) and its speed is at least
    ``min_speed``. A step whose sample has no speed counts by the gap rule alone, so a series with no
    speeds at all gives the gap-only moving time. Duplicate and out-of-order times add nothing and do not become the
    baseline.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        speeds: The speed in m/s at each time, ``None`` where there is none.
        max_gap: The longest step in seconds that is still moving, the pause threshold.
        min_speed: The slowest speed in m/s that is moving.

    Returns:
        One duration per sample: 0 for a sample that ends no moving step.
    """
    durations = [0.0] * len(times)
    baseline = None
    for row, (time, speed) in enumerate(zip(times, speeds, strict=True)):
        if baseline is None:
            baseline = time
            continue
        step = time - baseline
        if step <= 0:
            continue
        if step <= max_gap and (speed is None or speed >= min_speed):
            durations[row] = step
        baseline = time
    return durations


def moving_time(
    times: Sequence[float],
    speeds: Sequence[float | None],
    max_gap: float,
    *,
    min_speed: float = MOVING_SPEED_MINIMUM,
) -> float:
    """Return the seconds spent moving: the steps at ``min_speed`` or more within ``max_gap``.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        speeds: The speed in m/s at each time, ``None`` where there is none.
        max_gap: The longest step in seconds that is still moving, the pause threshold.
        min_speed: The slowest speed in m/s that is moving.

    Returns:
        The sum of :func:`moving_durations`; 0 with fewer than two samples.
    """
    return sum(moving_durations(times, speeds, max_gap, min_speed=min_speed))


def rolling_max_speed(times: Sequence[float], speeds: Sequence[float | None], max_gap: float) -> float | None:
    """Return the highest mean speed over a ``MAX_SPEED_WINDOW_SECONDS`` window of time.

    Each measured speed holds over the step that ends at its sample, from the previous instant. Samples sharing an
    instant share it as their mean. A placeholder (``None``) is not a measurement but still marks where the next step
    starts, and a step longer than ``max_gap`` is a pause and is left out. The window ends at each step's end and is
    the time-weighted mean of the steps it covers, so a single spike is averaged with the seconds around it whatever
    the sampling rate. Only windows covered in full count, so a window never spans a pause; with no full window (under
    5 s of contiguous speed) the plain maximum of the measured speeds is returned.

    Args:
        times: Sample times in seconds, in recording order; sub-second values are allowed.
        speeds: The speed in m/s at each time, ``None`` for a placeholder.
        max_gap: The longest step in seconds that is a measurement, the pause threshold.

    Returns:
        The maximum speed in m/s; ``None`` when there is no measured speed.
    """
    measured = [speed for speed in speeds if speed is not None]
    if not measured:
        return None
    instants, group = np.unique(np.array(times, dtype=float), return_inverse=True)
    present = np.array([speed is not None for speed in speeds], dtype=float)
    sums = np.bincount(group, weights=np.array([0.0 if speed is None else speed for speed in speeds], dtype=float))
    counts = np.bincount(group, weights=present)
    gaps = np.diff(instants)
    kept = (counts[1:] > 0) & (gaps <= max_gap)
    if not kept.any():
        return max(measured)
    starts, ends = instants[:-1][kept], instants[1:][kept]
    steps = (sums[1:] / np.maximum(counts[1:], 1.0))[kept]
    edges = np.column_stack((starts, ends)).ravel()
    lengths = ends - starts
    length_total = np.concatenate(([0.0], np.cumsum(lengths)))[1:]
    value_total = np.cumsum(lengths * steps)
    covered = np.column_stack((length_total - lengths, length_total)).ravel()
    integral = np.column_stack((value_total - lengths * steps, value_total)).ravel()
    window_starts = ends - MAX_SPEED_WINDOW_SECONDS
    held = np.interp(ends, edges, covered) - np.interp(window_starts, edges, covered, left=0.0)
    area = np.interp(ends, edges, integral) - np.interp(window_starts, edges, integral, left=0.0)
    full = held >= MAX_SPEED_WINDOW_SECONDS - 1e-3
    if not full.any():
        return max(measured)
    return float(np.max(area[full] / held[full]))


def double_step_cadence(cadence: float | None, fractional: float | None = 0.0) -> int | None:
    """Convert one leg's cadence (rpm) to steps per minute (spm).

    Importers call this for the activity types on foot (running, walking, hiking, snowshoeing), whose sources
    report one leg's rate (FIT, Strava, TCX, GPX).

    Args:
        cadence: Single-leg cadence, or ``None``.
        fractional: FIT ``fractional_cadence`` to fold in before doubling.

    Returns:
        ``round((cadence + fractional) * 2)``, or ``None`` when ``cadence`` is ``None``.
    """
    if cadence is None:
        return None
    return round((float(cadence) + float(fractional or 0.0)) * 2)


#: The share of the shorter of two recordings that must overlap for them to be one effort.
SAME_EFFORT_OVERLAP = 0.8


def overlap_seconds(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> float:
    """Return how long two recordings run at the same time.

    Args:
        start_a: Start of the first recording.
        end_a: End of the first recording.
        start_b: Start of the second recording.
        end_b: End of the second recording.

    Returns:
        The seconds both are running, ``0`` when they do not overlap.
    """
    return max(0.0, (min(end_a, end_b) - max(start_a, start_b)).total_seconds())


def is_same_effort(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    """Return whether two recordings are of one effort: they overlap by at least 80 % of the shorter.

    A recording of no length matches only one that starts in the same second, as there is nothing to overlap.

    Args:
        start_a: Start of the first recording.
        end_a: End of the first recording.
        start_b: Start of the second recording.
        end_b: End of the second recording.

    Returns:
        ``True`` when they are one effort.
    """
    shorter = min((end_a - start_a).total_seconds(), (end_b - start_b).total_seconds())
    if shorter <= 0:
        return start_a.replace(microsecond=0) == start_b.replace(microsecond=0)
    return overlap_seconds(start_a, end_a, start_b, end_b) >= SAME_EFFORT_OVERLAP * shorter
