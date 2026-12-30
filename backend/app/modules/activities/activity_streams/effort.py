"""Training-effort maths for activity streams.

Pure computation over parsed samples: no session, no ORM, no other module. It reduces the samples of an activity to
what a training load needs of them, whatever the athlete's thresholds are: the time held at each heart rate, the
normalized moving speed adjusted for the grade and, on foot, the adjusted meters covered at each heart rate.
"""

from collections.abc import Sequence
from dataclasses import replace

import numpy as np

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.heart_rate_quality as activity_streams_heart_rate_quality
import modules.activities.computation as activities_computation

#: The distance over which the grade at a sample is measured, centred on it.
_GRADE_WINDOW_METERS = 50
#: The shortest stretch of the grade window, in meters, that gives a usable grade; a shorter one counts as flat.
_GRADE_MIN_SPAN_METERS = 10
#: The steepest grade, as a fraction, the energy cost model is defined for (Minetti et al. 2002).
_GRADE_LIMIT = 0.45
#: Coefficients of the metabolic cost of running per kilogram and meter, J/(kg*m), highest power first.
_MINETTI_COEFFICIENTS = (155.4, -30.4, -43.3, 46.3, 19.5, 3.6)
#: The rolling window, in seconds, of the normalized speed: the one of normalized power.
_NORMALIZED_WINDOW_SECONDS = 30


def _minetti_cost(grade: np.ndarray | float) -> np.ndarray | float:
    """Return the energy cost of running a meter at a grade, in J/(kg*m).

    Args:
        grade: The slope as a fraction (0.1 is 10 %); clamped to the range the model holds for.

    Returns:
        The cost at each grade.
    """
    return np.polyval(_MINETTI_COEFFICIENTS, np.clip(grade, -_GRADE_LIMIT, _GRADE_LIMIT))


def minetti_ratio(grade: np.ndarray | float) -> np.ndarray | float:
    """Return how much more energy a meter costs at a grade than on the flat.

    Args:
        grade: The slope as a fraction (0.1 is 10 %); clamped to ±0.45.

    Returns:
        The cost at each grade divided by the cost on the flat: 1 on the flat, above 1 uphill.
    """
    return _minetti_cost(grade) / _minetti_cost(0.0)


def _held_bpm(
    samples: activity_streams_contracts.ParsedSamples,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Return which samples hold a heart rate, at which whole bpm and for how long.

    Args:
        samples: The activity's samples.

    Returns:
        The index of each such sample, its heart rate rounded to a whole bpm and the seconds it holds; ``None`` when no
        heart-rate time is held.
    """
    if samples.heart_rate is None:
        return None
    index, heart_rates, held = activities_computation.held_samples(
        samples.offsets_ms, samples.heart_rate, zero_counts=False
    )
    if not held.size or float(held.sum()) == 0.0:
        return None
    return index, np.rint(heart_rates).astype(int), held


def heart_rate_histogram(samples: activity_streams_contracts.ParsedSamples) -> tuple[int, list[float]] | None:
    """Return the seconds an activity held each whole heart rate.

    The time of a sample is the time it holds, as the heart-rate zones count it.

    Args:
        samples: The activity's samples.

    Returns:
        The lowest bpm and the seconds held at it and at each bpm above it; ``None`` when no heart-rate time is held.
    """
    held_bpm = _held_bpm(samples)
    if held_bpm is None:
        return None
    _, bpm, held = held_bpm
    lowest = int(bpm.min())
    return lowest, np.bincount(bpm - lowest, weights=held).tolist()


def channel(values: Sequence[float | None]) -> np.ndarray:
    """Return a channel as floats, ``NaN`` where a sample has no value.

    Args:
        values: The channel.

    Returns:
        The array.
    """
    return np.array([np.nan if value is None else value for value in values], dtype=float)


def _grades(samples: activity_streams_contracts.ParsedSamples) -> np.ndarray:
    """Return the grade at each sample, as a fraction.

    The grade at a sample is the rise over the stretch of ``_GRADE_WINDOW_METERS`` centred on its distance, cut where
    the recording starts or ends. A sample without a distance, or whose stretch is shorter than
    ``_GRADE_MIN_SPAN_METERS``, is flat, and so is every sample of an activity without distance or elevation.

    Args:
        samples: The activity's samples.

    Returns:
        One grade per sample.
    """
    grades = np.zeros(len(samples.offsets_ms))
    if samples.distance is None or samples.elevation is None:
        return grades
    distance = channel(samples.distance)
    elevation = channel(samples.elevation)
    both = ~np.isnan(distance) & ~np.isnan(elevation)
    if not both.any():
        return grades
    path, first = np.unique(distance[both], return_index=True)
    height = elevation[both][first]
    has_distance = ~np.isnan(distance)
    low = np.maximum(distance[has_distance] - _GRADE_WINDOW_METERS / 2, path[0])
    high = np.minimum(distance[has_distance] + _GRADE_WINDOW_METERS / 2, path[-1])
    span = high - low
    usable = span >= _GRADE_MIN_SPAN_METERS
    rise = np.interp(high, path, height) - np.interp(low, path, height)
    grades[has_distance] = np.divide(rise, span, out=np.zeros_like(span), where=usable)
    return grades


def graded_speeds(samples: activity_streams_contracts.ParsedSamples) -> np.ndarray | None:
    """Return the speed at each sample adjusted for the grade, in m/s.

    Args:
        samples: The activity's samples.

    Returns:
        One speed per sample, ``NaN`` where it has none; ``None`` without a speed channel.
    """
    if samples.speed is None:
        return None
    return channel(samples.speed) * minetti_ratio(_grades(samples))


def whole_seconds(seconds: float) -> int:
    """Return how many values a clock of one per second has over a time, a started second included.

    Args:
        seconds: The time, exact to the millisecond.

    Returns:
        The number of values.
    """
    return int(np.ceil(np.round(seconds, 3)))


def per_second(values: np.ndarray, held: np.ndarray) -> np.ndarray:
    """Put values on a clock of one value per second of the time they hold, without the time between them.

    Args:
        values: The values, in recording order.
        held: The seconds each value holds.

    Returns:
        The value held at the start of each second.
    """
    starts = np.round(np.cumsum(held) - held, 3)
    return values[np.searchsorted(starts, np.arange(whole_seconds(float(held.sum()))), side="right") - 1]


def normalized_mean(clock: np.ndarray) -> float:
    """Return the normalized mean of an effort, as normalized power is one: the hard stretches count for more.

    The values are averaged over a rolling ``_NORMALIZED_WINDOW_SECONDS``, and those averages are raised to the 4th
    power, averaged and taken to the 4th root.

    Args:
        clock: One value per second, at least the window's.

    Returns:
        The normalized mean, in the unit of the values.
    """
    totals = np.concatenate(([0.0], np.cumsum(clock)))
    rolling = (totals[_NORMALIZED_WINDOW_SECONDS:] - totals[:-_NORMALIZED_WINDOW_SECONDS]) / _NORMALIZED_WINDOW_SECONDS
    return float(np.mean(rolling**4) ** 0.25)


def normalized_graded_speed(samples: activity_streams_contracts.ParsedSamples) -> tuple[float, float] | None:
    """Return an activity's normalized grade-adjusted moving speed, in m/s, and the moving time it covers.

    Only samples at or above the moving speed minimum count, each for the time it holds, so a pause adds no more than
    the pause threshold. Each speed is multiplied by how much more a meter costs at the grade than on the flat
    (Minetti et al. 2002), so a climb counts as the faster flat speed it costs the same as. The speed is then
    normalized as power is (:func:`normalized_mean`) on a clock of one value per second of moving time, so the hard
    stretches of an uneven run count for more than an average would give them.

    Args:
        samples: The activity's samples.

    Returns:
        The speed and the moving seconds; ``None`` without a speed channel or with less moving time than the window.
    """
    graded = graded_speeds(samples)
    if samples.speed is None or graded is None:
        return None
    kept = np.flatnonzero(channel(samples.speed) >= activities_computation.MOVING_SPEED_MINIMUM)
    if not kept.size:
        return None
    offsets_ms = np.asarray(samples.offsets_ms)[kept]
    threshold = activities_computation.offsets_pause_threshold_seconds(offsets_ms.tolist())
    held = activities_computation.held_seconds((offsets_ms / 1000).tolist(), threshold)
    moving_seconds = float(held.sum())
    if whole_seconds(moving_seconds) < _NORMALIZED_WINDOW_SECONDS:
        return None
    return normalized_mean(per_second(graded[kept], held)), moving_seconds


def paced_heart_rates(samples: activity_streams_contracts.ParsedSamples) -> tuple[list[float], list[float]] | None:
    """Return the grade-adjusted meters an activity covered at each whole heart rate, and the seconds they took.

    Only the samples with both a heart rate and a speed at or above the moving speed minimum count, each for the time
    it holds its heart rate in :func:`heart_rate_histogram`.

    Args:
        samples: The activity's samples.

    Returns:
        The meters and the seconds at each bpm of :func:`heart_rate_histogram`, 0 at a bpm never held moving; ``None``
        when no moving time has a heart rate.
    """
    held_bpm = _held_bpm(samples)
    graded = graded_speeds(samples)
    if held_bpm is None or samples.speed is None or graded is None:
        return None
    index, bpm, held = held_bpm
    moving = channel(samples.speed)[index] >= activities_computation.MOVING_SPEED_MINIMUM
    seconds = np.where(moving, held, 0.0)
    if float(seconds.sum()) == 0.0:
        return None
    meters = np.where(moving, graded[index] * held, 0.0)
    # Counted over every held sample, the stopped ones included, so both stay aligned with the histogram.
    place = bpm - bpm.min()
    return np.bincount(place, weights=meters).tolist(), np.bincount(place, weights=seconds).tolist()


def with_usable_heart_rate(
    samples: activity_streams_contracts.ParsedSamples, on_foot: bool
) -> activity_streams_contracts.ParsedSamples | None:
    """Return the samples with their heart rate cleaned of the readings that are not the athlete's.

    Args:
        samples: The activity's samples.
        on_foot: Whether the athlete runs or walks.

    Returns:
        The cleaned samples, as they are without a heart-rate channel; ``None`` when the cleaning refused the heart
        rate, as covering too little of the recording.
    """
    if samples.heart_rate is None:
        return samples
    graded = graded_speeds(samples)
    usable = activity_streams_heart_rate_quality.usable_heart_rate(
        samples.offsets_ms,
        samples.heart_rate,
        speed=None if graded is None else [None if np.isnan(speed) else speed for speed in graded.tolist()],
        on_foot=on_foot,
    )
    return None if usable is None else replace(samples, heart_rate=usable)


def effort_of(
    samples: activity_streams_contracts.ParsedSamples, *, on_foot: bool
) -> activity_streams_contracts.TrainingEffort:
    """Return what an activity's samples say about how hard it was.

    The heart rate is cleaned of the sensor's faults first, so its time can differ from the one the zones count.

    Args:
        samples: The activity's samples.
        on_foot: Whether the athlete runs or walks.

    Returns:
        The effort; its fields are ``None`` for what the samples do not hold, all of them when they hold neither
        enough usable heart rate nor a moving speed over the normalized speed's window. A heart rate the cleaning
        refused leaves no histogram and marks the effort ``hr_rejected``; one without any reading does not. The
        recorded time goes with the histogram, and the moving time with the normalized speed. The
        meters and moving seconds at each heart rate are counted on foot only, where a speed adjusted for the grade
        tells the effort.
    """
    cleaned = with_usable_heart_rate(samples, on_foot)
    histogram = None if cleaned is None else heart_rate_histogram(cleaned)
    paced = paced_heart_rates(cleaned) if on_foot and cleaned is not None else None
    normalized = normalized_graded_speed(samples)
    return activity_streams_contracts.TrainingEffort(
        hr_min_bpm=None if histogram is None else histogram[0],
        hr_seconds=None if histogram is None else tuple(histogram[1]),
        normalized_graded_speed=None if normalized is None else normalized[0],
        moving_seconds=None if normalized is None else normalized[1],
        hr_graded_meters=None if paced is None else tuple(paced[0]),
        hr_moving_seconds=None if paced is None else tuple(paced[1]),
        recorded_seconds=(
            None if histogram is None else activity_streams_heart_rate_quality.recorded_seconds(samples.offsets_ms)
        ),
        hr_rejected=cleaned is None,
    )
