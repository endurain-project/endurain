"""Training-effort maths for activity streams.

Pure computation over parsed samples: no session, no ORM, no other module. It reduces the samples of an activity to
what a training load needs of them, whatever the athlete's thresholds are: the time held at each heart rate and the
moving speed adjusted for the grade.
"""

import datetime
from collections.abc import Sequence

import numpy as np

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.computation as activities_computation

#: The distance over which the grade at a sample is measured, centred on it.
_GRADE_WINDOW_METERS = 50
#: The shortest stretch of the grade window, in meters, that gives a usable grade; a shorter one counts as flat.
_GRADE_MIN_SPAN_METERS = 10
#: The steepest grade, as a fraction, the energy cost model is defined for (Minetti et al. 2002).
_GRADE_LIMIT = 0.45
#: Coefficients of the metabolic cost of running per kilogram and meter, J/(kg*m), highest power first.
_MINETTI_COEFFICIENTS = (155.4, -30.4, -43.3, 46.3, 19.5, 3.6)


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


def heart_rate_histogram(samples: activity_streams_contracts.ParsedSamples) -> tuple[int, list[float]] | None:
    """Return the seconds an activity held each whole heart rate.

    The time of a sample is the time it holds, as the heart-rate zones count it.

    Args:
        samples: The activity's samples.

    Returns:
        The lowest bpm and the seconds held at it and at each bpm above it; ``None`` when no heart-rate time is held.
    """
    if samples.heart_rate is None:
        return None
    heart_rates, held = activities_computation.held_values(samples.offsets_ms, samples.heart_rate, zero_counts=False)
    if not held.size or float(held.sum()) == 0.0:
        return None
    bpm = np.rint(heart_rates).astype(int)
    lowest = int(bpm.min())
    return lowest, np.bincount(bpm - lowest, weights=held).tolist()


def _channel(values: Sequence[float | None]) -> np.ndarray:
    """Return a channel as floats, ``NaN`` where a sample has no value.

    Args:
        values: The channel.

    Returns:
        The array.
    """
    return np.array([np.nan if value is None else value for value in values], dtype=float)


def _grades(samples: activity_streams_contracts.ParsedSamples, kept: np.ndarray) -> np.ndarray:
    """Return the grade at the kept samples, as a fraction.

    The grade at a sample is the rise over the stretch of ``_GRADE_WINDOW_METERS`` centred on its distance, cut where
    the recording starts or ends. A sample without a distance, or whose stretch is shorter than
    ``_GRADE_MIN_SPAN_METERS``, is flat, and so is every sample of an activity without distance or elevation.

    Args:
        samples: The activity's samples.
        kept: The indexes of the samples to grade.

    Returns:
        One grade per kept sample.
    """
    grades = np.zeros(len(kept))
    if samples.distance is None or samples.elevation is None:
        return grades
    distance = _channel(samples.distance)
    elevation = _channel(samples.elevation)
    both = ~np.isnan(distance) & ~np.isnan(elevation)
    if not both.any():
        return grades
    path, first = np.unique(distance[both], return_index=True)
    height = elevation[both][first]
    at = distance[kept]
    has_distance = ~np.isnan(at)
    low = np.maximum(at[has_distance] - _GRADE_WINDOW_METERS / 2, path[0])
    high = np.minimum(at[has_distance] + _GRADE_WINDOW_METERS / 2, path[-1])
    span = high - low
    usable = span >= _GRADE_MIN_SPAN_METERS
    rise = np.interp(high, path, height) - np.interp(low, path, height)
    grades[has_distance] = np.divide(rise, span, out=np.zeros_like(span), where=usable)
    return grades


def graded_speed(samples: activity_streams_contracts.ParsedSamples) -> float | None:
    """Return an activity's moving speed adjusted for the grade, in m/s.

    Only samples at or above the moving speed minimum count, each for the time it holds, so a pause adds no more than
    the pause threshold. Each speed is multiplied by how much more a meter costs at the grade than on the flat
    (Minetti et al. 2002), so a climb counts as the faster flat speed it costs the same as.

    Args:
        samples: The activity's samples.

    Returns:
        The time-weighted grade-adjusted speed; ``None`` without a speed channel or without a moving sample.
    """
    if samples.speed is None:
        return None
    speed = _channel(samples.speed)
    kept = np.flatnonzero(speed >= activities_computation.MOVING_SPEED_MINIMUM)
    if not kept.size:
        return None
    offsets_ms = np.asarray(samples.offsets_ms)[kept]
    threshold = activities_computation.pause_threshold_seconds(
        [activities_computation.OFFSET_EPOCH + datetime.timedelta(milliseconds=int(offset)) for offset in offsets_ms]
    )
    weights = activities_computation.held_seconds((offsets_ms / 1000).tolist(), threshold)
    total = float(weights.sum())
    if total == 0.0:
        return None
    adjusted = speed[kept] * minetti_ratio(_grades(samples, kept))
    return float((adjusted * weights).sum() / total)


def effort_of(samples: activity_streams_contracts.ParsedSamples) -> activity_streams_contracts.TrainingEffort:
    """Return what an activity's samples say about how hard it was.

    Args:
        samples: The activity's samples.

    Returns:
        The effort; its fields are ``None`` for what the samples do not hold, all of them when they hold neither
        heart-rate time nor a moving speed.
    """
    histogram = heart_rate_histogram(samples)
    speed = graded_speed(samples)
    return activity_streams_contracts.TrainingEffort(
        hr_min_bpm=None if histogram is None else histogram[0],
        hr_seconds=None if histogram is None else tuple(histogram[1]),
        graded_speed=speed,
    )
