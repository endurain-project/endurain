"""The detection rules: the threshold values a user's activities give when they are replayed oldest to newest.

Pure: no session and no other module's state, so the rules are tested with plain values.
"""

import math
import operator
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_threshold_detection.constants as detection_constants
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.schema as training_thresholds_schema

_METRIC = training_thresholds_constants.ThresholdMetric

#: A metric with the sport it is detected for, ``None`` for all sports.
type _Scope = tuple[training_thresholds_constants.ThresholdMetric, training_thresholds_constants.TrainingSport | None]

#: The value an activity gives on a day, and the activity it came from.
type _DayBest = tuple[int, uuid.UUID]


@dataclass(frozen=True)
class _Rule:
    """How a metric's value is read off an activity's peaks.

    Attributes:
        candidate: The unrounded value an activity's peaks give, ``None`` when they give none.
        better: Whether the first value is better than the second: higher, or lower for a pace.
    """

    candidate: Callable[[activity_streams_contracts.ActivityPeaks], float | None]
    better: Callable[[int, int], bool]


def _highest(*values: float | None) -> float | None:
    """Return the highest of the values that are present, ``None`` when none is."""
    return max((value for value in values if value is not None), default=None)


def _share_of(value: float | None) -> float | None:
    """Return the share of a 20-minute peak that counts as threshold, ``None`` for a missing peak."""
    return None if value is None else detection_constants.SHARE_OF_PEAK_20_MIN * value


def _threshold_hr(peaks: activity_streams_contracts.ActivityPeaks) -> float | None:
    """Return the higher of the best 60-minute heart rate and the share of the best 20-minute one."""
    return _highest(peaks.heart_rate_60m, _share_of(peaks.heart_rate_20m))


def _ftp(peaks: activity_streams_contracts.ActivityPeaks) -> float | None:
    """Return the higher of the best 60-minute normalized power and the share of the best 20-minute power."""
    return _highest(peaks.normalized_power_60m, _share_of(peaks.power_20m))


def _threshold_pace(peaks: activity_streams_contracts.ActivityPeaks) -> float | None:
    """Return the pace of the best 45 minutes in seconds per kilometre, ``None`` unless the speed is positive."""
    if peaks.speed_45m is None or peaks.speed_45m <= 0:
        return None
    return 1000 / peaks.speed_45m


_RULES: dict[training_thresholds_constants.ThresholdMetric, _Rule] = {
    _METRIC.MAX_HR: _Rule(lambda peaks: peaks.heart_rate_5s, operator.gt),
    _METRIC.THRESHOLD_HR: _Rule(_threshold_hr, operator.gt),
    _METRIC.FTP: _Rule(_ftp, operator.gt),
    _METRIC.THRESHOLD_PACE: _Rule(_threshold_pace, operator.lt),
}


def _value_of(
    metric: training_thresholds_constants.ThresholdMetric, peaks: activity_streams_contracts.ActivityPeaks
) -> int | None:
    """Return the value an activity's peaks give for a metric, rounded half up, or ``None`` for none.

    A value outside the metric's bounds is a bad reading, not a threshold, so it gives none.

    Args:
        metric: The metric.
        peaks: The activity's peaks.

    Returns:
        The rounded value, or ``None`` when the peaks give none or an out-of-bounds one.
    """
    candidate = _RULES[metric].candidate(peaks)
    if candidate is None:
        return None
    value = math.floor(candidate + 0.5)
    try:
        training_thresholds_schema.check_value(metric, value)
    except ValueError:
        return None
    return value


def _best_by_day(
    day_refs: Sequence[activity_contracts.ActivityDayRef],
    peaks: Mapping[uuid.UUID, activity_streams_contracts.ActivityPeaks],
) -> dict[_Scope, dict[date, _DayBest]]:
    """Return, for each scope, the best value of each day and the activity that gave it.

    An activity without peaks or of a type no threshold is detected from is skipped, and one with no sport feeds only
    the scopes for all sports. On a tie the smallest activity id is kept, so the result does not depend on the order
    of the activities.

    Args:
        day_refs: The user's activities.
        peaks: The peaks of the activities, by activity id.

    Returns:
        The best value of each day, by scope.
    """
    best: dict[_Scope, dict[date, _DayBest]] = {}
    for ref in day_refs:
        activity_peaks = peaks.get(ref.id)
        if activity_peaks is None or ref.activity_type in detection_constants.UNDETECTED_ACTIVITY_TYPES:
            continue
        sport = activity_constants.SPORT_BY_ACTIVITY_TYPE.get(ref.activity_type.stored)
        for metric, sports in detection_constants.DETECTED_SPORTS.items():
            value = _value_of(metric, activity_peaks)
            if value is None:
                continue
            for scope_sport in sports:
                if scope_sport is not None and scope_sport != sport:
                    continue
                days = best.setdefault((metric, scope_sport), {})
                held = days.get(ref.local_date)
                if held is None or _RULES[metric].better(value, held[0]) or (value == held[0] and ref.id < held[1]):
                    days[ref.local_date] = (value, ref.id)
    return best


def _entered_by_day(
    entered: Sequence[training_thresholds_schema.TrainingThresholdRead],
    metric: training_thresholds_constants.ThresholdMetric,
    sport: training_thresholds_constants.TrainingSport | None,
) -> dict[date, int]:
    """Return the values the athlete entered for a metric and sport, by the day each takes effect.

    Args:
        entered: The values the athlete entered.
        metric: The metric.
        sport: The sport, or ``None`` for the values for all sports.

    Returns:
        The values by day; one per day, as the athlete has one value per metric, sport and date.
    """
    return {row.effective_from: row.value for row in entered if row.metric == metric and row.sport == sport}


def detect(
    day_refs: Sequence[activity_contracts.ActivityDayRef],
    peaks: Mapping[uuid.UUID, activity_streams_contracts.ActivityPeaks],
    entered: Sequence[training_thresholds_schema.TrainingThresholdRead],
    today: date,
    *,
    max_hr_estimate: Callable[[date], int] | None,
) -> list[training_thresholds_contracts.DetectedThreshold]:
    """Return the detected values a user should have, replaying their activities oldest to newest.

    In each scope a day gives a value only when it is strictly better than the value in force that day, so a value
    never goes down by itself. The value in force is the scope's latest value, entered or detected, as the value of a
    date is resolved: for a sport, its own latest value, else the latest one entered for all sports. A value the
    athlete enters therefore resets the baseline, lower or higher, and the activities after it are measured against
    it. A day on which the athlete entered a value for the scope is theirs, so no activity that day gives one. With no
    value in force, a max heart rate must beat the age estimate on its day, when there is one, so an easy first
    activity does not set a value lower than the estimate it would replace. The days after today are ignored.

    Args:
        day_refs: The user's stand-alone activities and legs, in any order.
        peaks: The peaks of the activities, by activity id; an activity without peaks gives nothing.
        entered: The values the athlete entered.
        today: The user's local date today.
        max_hr_estimate: The age estimate of the max heart rate on a day, ``None`` without a birthdate.

    Returns:
        The values, by metric, then sport, then date.
    """
    detected: list[training_thresholds_contracts.DetectedThreshold] = []
    best = _best_by_day(day_refs, peaks)
    for scope in sorted(best, key=lambda scope: (scope[0].value, scope[1].value if scope[1] else "")):
        metric, sport = scope
        better = _RULES[metric].better
        own_entered = _entered_by_day(entered, metric, sport)
        shared_entered = _entered_by_day(entered, metric, None) if sport is not None else {}
        own: int | None = None
        shared: int | None = None
        for day in sorted(best[scope].keys() | own_entered.keys() | shared_entered.keys()):
            if day > today:
                break
            own = own_entered.get(day, own)
            shared = shared_entered.get(day, shared)
            if day in own_entered or day not in best[scope]:
                continue
            value, activity_id = best[scope][day]
            in_force = own if own is not None else shared
            if in_force is None and metric is _METRIC.MAX_HR and max_hr_estimate is not None:
                in_force = max_hr_estimate(day)
            if in_force is None or better(value, in_force):
                detected.append(
                    training_thresholds_contracts.DetectedThreshold(
                        metric=metric, sport=sport, value=value, effective_from=day, activity_id=activity_id
                    )
                )
                own = value
    return detected
