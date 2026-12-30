"""The threshold pace deduced from the heart rate: how fast an athlete's recent runs are at the threshold heart rate.

Pure, as the detection that uses it: no session and no other module's state.
"""

import itertools
import math
import uuid
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_threshold_detection.constants as detection_constants


@dataclass(frozen=True)
class PacedRun:
    """A run the pace is deduced from.

    Attributes:
        activity_id: The activity.
        day: The day of the activity.
        external: Whether its file names an external heart-rate sensor throughout.
        min_bpm: The lowest heart rate of ``meters`` and ``seconds``.
        meters: The grade-adjusted meters covered at each whole bpm from ``min_bpm`` up.
        seconds: The moving seconds they were covered in.
    """

    activity_id: uuid.UUID
    day: date
    external: bool
    min_bpm: int
    meters: Sequence[float]
    seconds: Sequence[float]


@dataclass(frozen=True)
class DeducedSpeed:
    """What the runs of the days up to one say about the speed at the threshold heart rate.

    Attributes:
        speed: The speed in m/s; not positive when the line of the runs falls that low.
        run: The run of that day, the one of the smallest activity id among those counted, else among all; ``None`` when
            the day has none.
    """

    speed: float
    run: PacedRun | None


def paced_runs(
    day_refs: Iterable[activity_contracts.ActivityDayRef],
    efforts: Mapping[uuid.UUID, activity_streams_contracts.TrainingEffort],
) -> list[PacedRun]:
    """Return the runs the pace is deduced from: the road and track ones whose effort has a speed at each heart rate.

    A leg of a multisport activity is left out: the swim or ride before it changes the heart rate a pace is run at.

    Args:
        day_refs: The user's activities, in any order.
        efforts: The efforts at the current version, by activity id.

    Returns:
        The runs, by day, then activity id.
    """
    runs: list[PacedRun] = []
    for ref in day_refs:
        effort = efforts.get(ref.id)
        if (
            effort is None
            or ref.is_leg
            or ref.activity_type not in detection_constants.PACE_DEDUCTION_TYPES
            or effort.hr_min_bpm is None
            or effort.hr_graded_meters is None
            or effort.hr_moving_seconds is None
        ):
            continue
        runs.append(
            PacedRun(
                activity_id=ref.id,
                day=ref.local_date,
                external=ref.heart_rate_source is activity_constants.HeartRateSource.EXTERNAL,
                min_bpm=effort.hr_min_bpm,
                meters=effort.hr_graded_meters,
                seconds=effort.hr_moving_seconds,
            )
        )
    return sorted(runs, key=lambda run: (run.day, run.activity_id))


def deduce_speeds(
    runs: Sequence[PacedRun], days: Collection[date], threshold_hr_on: Callable[[date], float | None]
) -> dict[date, DeducedSpeed]:
    """Return the speed at the threshold heart rate on each day whose last ``PACE_WINDOW_DAYS`` days have enough data.

    Once one run of those days has an external heart-rate sensor, only the runs that have one count.

    Args:
        runs: The runs, by day, then activity id.
        days: The days to examine, in any order.
        threshold_hr_on: The running threshold heart rate in force on a day, ``None`` for none.

    Returns:
        The speeds by day; a day without enough data is absent.
    """
    speeds: dict[date, DeducedSpeed] = {}
    window: deque[PacedRun] = deque()
    upcoming = deque(runs)
    for day in sorted(days):
        while upcoming and upcoming[0].day <= day:
            window.append(upcoming.popleft())
        first_day = day - timedelta(days=detection_constants.PACE_WINDOW_DAYS - 1)
        while window and window[0].day < first_day:
            window.popleft()
        threshold_hr = threshold_hr_on(day)
        if threshold_hr is None:
            continue
        counted = [run for run in window if run.external] or list(window)
        speed = _speed_at(threshold_hr, counted)
        if speed is None:
            continue
        run = next((run for run in counted if run.day == day), None)
        if run is None:
            run = next((run for run in window if run.day == day), None)
        speeds[day] = DeducedSpeed(speed, run)
    return speeds


def _sum_by_bpm(series: Iterable[tuple[int, Sequence[float]]], lowest: int, highest: int) -> dict[int, float]:
    """Return the sum of several series at each heart rate from ``lowest`` to ``highest``.

    The window is summed again for each day: a running total would keep the rounding errors of the runs that left it,
    and tip a day that has exactly the fewest seconds.

    Args:
        series: The first heart rate of each series, and its value at each whole bpm from there up.
        lowest: The first heart rate summed.
        highest: The last one.

    Returns:
        The sums by heart rate; one above every series may be absent.
    """
    aligned = (
        [0.0] * (first - lowest) + list(values[max(lowest - first, 0) : max(highest + 1 - first, 0)])
        for first, values in series
    )
    columns = itertools.zip_longest(*aligned, fillvalue=0.0)
    return {bpm: sum(column) for bpm, column in zip(range(lowest, highest + 1), columns, strict=False)}


def _speed_at(threshold_hr: float, runs: Collection[PacedRun]) -> float | None:
    """Return the speed at the threshold heart rate on the line fitted to the runs, ``None`` without enough data.

    The line is the least-squares one of the speed at each heart rate, weighted by the time held there. One whose speed
    does not rise with the heart rate, as heat, cardiac drift or a faulty sensor gives, says nothing at the threshold.

    Args:
        threshold_hr: The threshold heart rate, in bpm.
        runs: The runs counted.

    Returns:
        The speed in m/s.
    """
    lowest = math.ceil(threshold_hr - detection_constants.PACE_BPM_BELOW_THRESHOLD)
    highest = math.floor(threshold_hr + detection_constants.PACE_BPM_ABOVE_THRESHOLD)
    meters = _sum_by_bpm(((run.min_bpm, run.meters) for run in runs), lowest, highest)
    seconds = _sum_by_bpm(((run.min_bpm, run.seconds) for run in runs), lowest, highest)
    near = threshold_hr - detection_constants.PACE_NEAR_BPM_BELOW_THRESHOLD
    fitted = [bpm for bpm, held in seconds.items() if held >= detection_constants.PACE_MIN_SECONDS_AT_BPM]
    total = sum(seconds[bpm] for bpm in fitted)
    if (
        len(fitted) < detection_constants.PACE_MIN_FITTED_BPM
        or total < detection_constants.PACE_MIN_FITTED_SECONDS
        or sum(held for bpm, held in seconds.items() if bpm >= near) < detection_constants.PACE_MIN_NEAR_SECONDS
    ):
        return None
    mean_bpm = sum(seconds[bpm] * bpm for bpm in fitted) / total
    mean_speed = sum(meters[bpm] for bpm in fitted) / total
    covariance = sum((bpm - mean_bpm) * (meters[bpm] - mean_speed * seconds[bpm]) for bpm in fitted)
    if covariance <= 0:
        return None
    variance = sum(seconds[bpm] * (bpm - mean_bpm) ** 2 for bpm in fitted)
    return mean_speed + covariance / variance * (threshold_hr - mean_bpm)
