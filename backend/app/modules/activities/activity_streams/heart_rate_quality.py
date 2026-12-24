"""Cleaning of a recorded heart rate, before a training effort is counted from it.

Pure computation over sample channels: no session, no ORM, no other module. The checks run on a clock of one value per
second of heart-rate time, pauses and dropouts taken out, so they hold whatever the sampling rate of the recording.
"""

import datetime
from collections.abc import Sequence

import numpy as np

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.computation as activities_computation

#: The longest time, in seconds, between two usable readings whose samples in between are interpolated.
_MAX_FILLED_GAP_SECONDS = 30

#: A reading this far, in bpm, from the median of the window around it is a jump; the seconds next to it go with it.
_JUMP_BPM = 22
_JUMP_WINDOW_SECONDS = 31
_JUMP_MARGIN_SECONDS = 3

#: A dry strap reads too high from within the first ``_DRY_ONSET_SECONDS``, by more than ``_DRY_EXCESS_BPM`` over the
#: ``_DRY_WINDOW_SECONDS`` that follow the first ones, while the speed is at most ``_DRY_SPEED_RATIO`` of theirs.
_DRY_WINDOW_SECONDS = 600
_DRY_ONSET_SECONDS = 180
_DRY_EXCESS_BPM = 15
_DRY_SPEED_RATIO = 1.1
_DRY_MIN_SECONDS = 20
_DRY_MARGIN_SECONDS = 5
#: The least time, in seconds, that has to follow the first window and to be moving in it for the two to compare.
_DRY_MIN_LATER_SECONDS = 120
_DRY_MIN_MOVING_SECONDS = 200

#: Windows whose median is taken at a time, which bounds the memory a long recording takes.
_MEDIAN_BATCH = 20_000


def _runs(mask: np.ndarray, minimum: int) -> list[tuple[int, int]]:
    """Return the start and the end (exclusive) of each stretch of ``True`` of at least ``minimum`` values."""
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    stretches = zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist(), strict=True)
    return [(start, end) for start, end in stretches if end - start >= minimum]


def _mark(size: int, stretches: list[tuple[int, int]], margin: int) -> np.ndarray:
    """Return a mask of ``size`` values that is ``True`` over the stretches and ``margin`` values around each."""
    mask = np.zeros(size, dtype=bool)
    for start, end in stretches:
        mask[max(start - margin, 0) : end + margin] = True
    return mask


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    """Return the mean of the window centred on each value, cut at both ends."""
    index = np.arange(len(values))
    low = np.maximum(index - window // 2, 0)
    high = np.minimum(index - window // 2 + window, len(values))
    total = np.concatenate(([0.0], np.cumsum(values)))
    return (total[high] - total[low]) / (high - low)


def _rolling_median(values: np.ndarray, window: int) -> np.ndarray:
    """Return the median of the window centred on each value, moved inside the series at both ends."""
    window = min(window, len(values))
    windows = np.lib.stride_tricks.sliding_window_view(values, window)
    medians = np.concatenate(
        [np.median(windows[at : at + _MEDIAN_BATCH], axis=1) for at in range(0, len(windows), _MEDIAN_BATCH)]
    )
    return medians[np.clip(np.arange(len(values)) - window // 2, 0, len(medians) - 1)]


def _cut_rolling_median(values: np.ndarray, window: int) -> np.ndarray:
    """Return the median of the window centred on each value, cut at both ends."""
    padding = np.full(window // 2, np.nan)
    padded = np.concatenate((padding, values, np.full(window - 1 - window // 2, np.nan)))
    windows = np.lib.stride_tricks.sliding_window_view(padded, window)
    return np.concatenate(
        [np.nanmedian(windows[at : at + _MEDIAN_BATCH], axis=1) for at in range(0, len(windows), _MEDIAN_BATCH)]
    )


def _jumps(heart_rate: np.ndarray) -> np.ndarray:
    """Return the seconds around a reading far from the median of its surroundings.

    The window is cut at the ends rather than moved inside: a moved window compares the first seconds of a rise at
    the start of an effort with the rate reached after it, and drops them.
    """
    far = np.abs(heart_rate - _cut_rolling_median(heart_rate, _JUMP_WINDOW_SECONDS)) > _JUMP_BPM
    return _mark(len(heart_rate), _runs(far, 1), _JUMP_MARGIN_SECONDS)


def _dry_strap(heart_rate: np.ndarray, speed: np.ndarray) -> np.ndarray:
    """Return the seconds at the start where a dry strap reads far above what the same speed gives later."""
    nothing = np.zeros(len(heart_rate), dtype=bool)
    first, later = slice(_DRY_WINDOW_SECONDS), slice(_DRY_WINDOW_SECONDS, 2 * _DRY_WINDOW_SECONDS)
    moving = np.count_nonzero(speed[first] >= activities_computation.MOVING_SPEED_MINIMUM)
    if len(heart_rate[later]) < _DRY_MIN_LATER_SECONDS or moving < _DRY_MIN_MOVING_SECONDS:
        return nothing
    high = _rolling_median(heart_rate[first], 15) > np.median(heart_rate[later]) + _DRY_EXCESS_BPM
    faster = _rolling_mean(speed[first], 30) > _DRY_SPEED_RATIO * np.median(speed[later])
    stretches = _runs(high & ~faster, _DRY_MIN_SECONDS)
    if not stretches or stretches[0][0] >= _DRY_ONSET_SECONDS:
        return nothing
    return _mark(len(heart_rate), stretches, _DRY_MARGIN_SECONDS)


def _values_at(
    offsets_ms: np.ndarray, channel: Sequence[float | None] | None, wanted_ms: np.ndarray
) -> np.ndarray | None:
    """Return a channel at the wanted times, interpolated; ``None`` when the channel has no value."""
    if channel is None:
        return None
    values = np.array([np.nan if value is None else value for value in channel], dtype=float)
    present = ~np.isnan(values)
    return np.interp(wanted_ms, offsets_ms[present], values[present]) if present.any() else None


def _doubtful(heart_rate: np.ndarray, held: np.ndarray, speed: np.ndarray | None, on_foot: bool) -> np.ndarray:
    """Return which readings are not the athlete's heart rate.

    Args:
        heart_rate: The readings above 0, in bpm.
        held: The seconds each reading holds.
        speed: The speed at each reading, in m/s.
        on_foot: Whether the athlete runs or walks, so the speed tells the effort.

    Returns:
        ``True`` for each doubtful reading.
    """
    starts = np.round(np.cumsum(held) - held, 3)
    seconds = int(np.ceil(np.round(held.sum(), 3)))
    if seconds == 0:
        return np.zeros(len(heart_rate), dtype=bool)
    at_second = np.searchsorted(starts, np.arange(seconds), side="right") - 1
    clock = heart_rate[at_second]
    doubtful = _jumps(clock)
    if on_foot and speed is not None:
        doubtful |= _dry_strap(clock, speed[at_second])
    return doubtful[np.minimum(starts.astype(int), seconds - 1)]


def _fill_short_gaps(offsets_ms: np.ndarray, heart_rate: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """Return which samples without a usable reading are between two that are close enough, filling them in place.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        heart_rate: Each sample's heart rate; the filled samples get the value on the line between their neighbours.
        usable: The indexes of the samples with a usable reading, in order.

    Returns:
        ``True`` for each filled sample.
    """
    after = np.searchsorted(usable, np.arange(len(heart_rate)))
    inside = (after > 0) & (after < len(usable))
    inside[usable] = False
    samples = np.flatnonzero(inside)
    gaps = offsets_ms[usable[after[samples]]] - offsets_ms[usable[after[samples] - 1]]
    filled = samples[gaps <= _MAX_FILLED_GAP_SECONDS * 1000]
    heart_rate[filled] = np.interp(offsets_ms[filled], offsets_ms[usable], heart_rate[usable])
    inside[:] = False
    inside[filled] = True
    return inside


def recorded_seconds(offsets_ms: Sequence[int]) -> float:
    """Return the time a recording's samples hold, whatever their channels, each pause capped at its threshold.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.

    Returns:
        The time in seconds.
    """
    threshold = activities_computation.pause_threshold_seconds(
        [activities_computation.OFFSET_EPOCH + datetime.timedelta(milliseconds=offset) for offset in offsets_ms]
    )
    return float(activities_computation.held_seconds([offset / 1000 for offset in offsets_ms], threshold).sum())


def usable_heart_rate(
    offsets_ms: Sequence[int],
    heart_rate: Sequence[float | None],
    *,
    speed: Sequence[float | None] | None,
    on_foot: bool,
) -> list[float | None] | None:
    """Return a heart rate without the readings that are not the athlete's.

    Left out are jumps and, on foot, a strap that is still dry at the start. The samples without a usable reading are
    interpolated where the usable ones around them are at most ``_MAX_FILLED_GAP_SECONDS`` apart; elsewhere a reading
    left out is 0, a dropout.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        heart_rate: Each sample's heart rate in bpm, ``None`` where it has none and 0 for a dropout.
        speed: Each sample's speed in m/s, best adjusted for the grade, so a climb at the start is not taken for a
            dry strap; ``None`` without a speed channel.
        on_foot: Whether the athlete runs or walks, so the speed tells the effort.

    Returns:
        The heart rate of each sample, aligned with ``offsets_ms``, unchanged when it has no reading above 0; ``None``
        when it has one and the usable readings hold less than ``MIN_HEART_RATE_COVERAGE`` of the recorded time, so
        ``None`` always means a heart rate refused, never an absent one.
    """
    readings, held = activities_computation.held_values(offsets_ms, heart_rate, zero_counts=False)
    if not readings.size:
        return list(heart_rate)
    offsets = np.asarray(offsets_ms)
    read = np.array([index for index, value in enumerate(heart_rate) if value is not None and value > 0])
    doubtful = _doubtful(readings, held, _values_at(offsets, speed, offsets[read]), on_foot)
    cleaned: list[float | None] = list(heart_rate)
    for index in read[doubtful].tolist():
        cleaned[index] = 0.0
    usable = read[~doubtful]
    values = np.zeros(len(cleaned))
    values[usable] = readings[~doubtful]
    for index in np.flatnonzero(_fill_short_gaps(offsets, values, usable)).tolist():
        cleaned[index] = float(values[index])
    _, kept = activities_computation.held_values(offsets_ms, cleaned, zero_counts=False)
    least = activity_streams_constants.MIN_HEART_RATE_COVERAGE * recorded_seconds(offsets_ms)
    return cleaned if kept.sum() >= least else None
