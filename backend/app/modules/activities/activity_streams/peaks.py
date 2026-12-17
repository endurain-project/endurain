"""Best efforts of an activity's samples.

Pure computation over samples: no session, no ORM, no other module.
"""

import datetime
import functools
from collections.abc import Callable, Sequence

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.computation as activities_computation

#: One continuous stretch of a channel: the sample times in seconds from its first sample, and the values at them.
type _Segment = tuple[list[float], list[float]]


def _segment(measured: list[tuple[int, float]]) -> _Segment:
    """Return a stretch's sample times in seconds from its first sample, and its values.

    The times come from the whole milliseconds between samples, so a stretch as long as a window measures exactly
    that long. Seconds counted from the activity start would not always add up to it in floating point, and the
    stretch would then be too short for its window.

    Args:
        measured: The stretch's samples as ``(milliseconds from the activity start, value)``, in order.

    Returns:
        The times and the values.
    """
    first = measured[0][0]
    return [(offset - first) / 1000 for offset, _ in measured], [value for _, value in measured]


def _segments_of(offsets_ms: Sequence[int], channel: Sequence[float | None] | None, *, dropout: bool) -> list[_Segment]:
    """Split a channel into its continuous stretches of recording.

    A stretch ends at a gap longer than the pause threshold of the channel's own sampling, not of the other channels'
    samples in between. With ``dropout`` a value of 0 or less is a lost reading: it is left out and ends the stretch.
    The threshold is taken over every sample of the channel, dropouts included, as a dropout keeps its own time.

    Args:
        offsets_ms: Each sample's time, in milliseconds from the activity start.
        channel: The channel's value at each sample, ``None`` where it has none; ``None`` when the activity has no
            such channel.
        dropout: Whether a value of 0 or less is a dropout.

    Returns:
        The stretches in order; empty when the channel is absent or holds no value.
    """
    if channel is None:
        return []
    measured = [(offset, value) for offset, value in zip(offsets_ms, channel, strict=True) if value is not None]
    threshold = activities_computation.pause_threshold_seconds(
        [activity_streams_constants.SAMPLE_EPOCH + datetime.timedelta(milliseconds=offset) for offset, _ in measured]
    )
    times = [offset / 1000 for offset, _ in measured]
    segments: list[_Segment] = []
    for span in activities_computation.continuous_segments(times, threshold):
        current: list[tuple[int, float]] = []
        for offset, value in measured[span]:
            if dropout and value <= 0:
                if current:
                    segments.append(_segment(current))
                current = []
                continue
            current.append((offset, value))
        if current:
            segments.append(_segment(current))
    return segments


def _best(segments: list[_Segment], measure: Callable[[list[float], list[float]], float | None]) -> float | None:
    """Return the highest measure over the stretches of a channel, none spanning two of them.

    Args:
        segments: The continuous stretches of the channel.
        measure: Measures one stretch, ``None`` when it is shorter than the window.

    Returns:
        The highest measure; ``None`` when no stretch gives one.
    """
    measures = [measured for times, values in segments if (measured := measure(times, values)) is not None]
    return max(measures, default=None)


def _mean_over(seconds: int) -> Callable[[list[float], list[float]], float | None]:
    """Return the measure of one stretch that is its best mean over a window.

    Args:
        seconds: The window length in seconds.

    Returns:
        A function of the stretch's times and values.
    """
    return functools.partial(activities_computation.best_window_mean, window_seconds=seconds)


def peaks_of(samples: activity_streams_contracts.ParsedSamples) -> activity_streams_contracts.ActivityPeaks:
    """Compute the best efforts of an activity's samples.

    Each peak is the highest over the channel's continuous stretches of recording, so a window never spans a pause.
    Heart rate of 0 is a dropout that ends a stretch. Power and speed of 0 are real values.

    Args:
        samples: The activity's samples.

    Returns:
        The peaks; a peak is ``None`` when the channel is absent or no stretch is as long as its window.
    """
    heart_rate = _segments_of(samples.offsets_ms, samples.heart_rate, dropout=True)
    power = _segments_of(samples.offsets_ms, samples.power, dropout=False)
    speed = _segments_of(samples.offsets_ms, samples.speed, dropout=False)

    return activity_streams_contracts.ActivityPeaks(
        heart_rate_5s=_best(heart_rate, _mean_over(activity_streams_constants.PEAK_HEART_RATE_SECONDS)),
        heart_rate_20m=_best(heart_rate, _mean_over(activity_streams_constants.PEAK_20_MIN_SECONDS)),
        heart_rate_60m=_best(heart_rate, _mean_over(activity_streams_constants.PEAK_60_MIN_SECONDS)),
        power_20m=_best(power, _mean_over(activity_streams_constants.PEAK_20_MIN_SECONDS)),
        normalized_power_60m=_best(
            power,
            functools.partial(
                activities_computation.best_normalized_power,
                window_seconds=activity_streams_constants.PEAK_60_MIN_SECONDS,
            ),
        ),
        speed_45m=_best(speed, _mean_over(activity_streams_constants.PEAK_45_MIN_SECONDS)),
    )
