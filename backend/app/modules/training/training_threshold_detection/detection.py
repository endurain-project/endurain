"""The detection rules: the threshold values a user's activities give when they are replayed oldest to newest.

Pure: no session and no other module's state, so the rules are tested with plain values.
"""

import math
import operator
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_threshold_detection.constants as detection_constants
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.training.training_thresholds.schema as training_thresholds_schema

_METRIC = training_thresholds_constants.ThresholdMetric

#: A metric with the sport it is detected for, ``None`` for all sports.
type _Scope = tuple[training_thresholds_constants.ThresholdMetric, training_thresholds_constants.TrainingSport | None]

#: The metrics whose values are confirmed by another activity, ranked by heart-rate source and aged.
_HEART_RATE_METRICS = frozenset({_METRIC.MAX_HR, _METRIC.THRESHOLD_HR})


@dataclass(frozen=True)
class _Measure:
    """The value an activity gives in a scope.

    Attributes:
        value: The rounded value.
        day: The day of the activity.
        activity_id: The activity.
        external: Whether its file names an external heart-rate sensor throughout; any other source, or an unknown one,
            ranks below it.
    """

    value: int
    day: date
    activity_id: uuid.UUID
    external: bool


@dataclass(frozen=True)
class _InForce:
    """The value in force in a scope on a day.

    Attributes:
        entered: The last value the athlete entered, ``None`` when they entered none.
        detected: The measure in force since, ``None`` while the entered value is.
    """

    entered: int | None
    detected: _Measure | None = None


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


def _measures_by_day(
    day_refs: Sequence[activity_contracts.ActivityDayRef],
    peaks: Mapping[uuid.UUID, activity_streams_contracts.ActivityPeaks],
) -> dict[_Scope, dict[date, list[_Measure]]]:
    """Return, for each scope, the measures of each day.

    An activity without peaks or of a type the metric is not detected from is skipped, and one with no sport feeds only
    the scopes for all sports.

    Args:
        day_refs: The user's activities.
        peaks: The peaks of the activities, by activity id.

    Returns:
        The measures of each day, by scope.
    """
    measures: dict[_Scope, dict[date, list[_Measure]]] = {}
    for ref in day_refs:
        activity_peaks = peaks.get(ref.id)
        if activity_peaks is None or ref.activity_type in detection_constants.UNDETECTED_ACTIVITY_TYPES:
            continue
        sport = activity_constants.SPORT_BY_ACTIVITY_TYPE.get(ref.activity_type.stored)
        external = ref.heart_rate_source is activity_constants.HeartRateSource.EXTERNAL
        for metric, sports in detection_constants.DETECTED_SPORTS.items():
            if ref.activity_type in detection_constants.UNDETECTED_TYPES_BY_METRIC.get(metric, ()):
                continue
            value = _value_of(metric, activity_peaks)
            if value is None:
                continue
            for scope_sport in sports:
                if scope_sport is None or scope_sport == sport:
                    days = measures.setdefault((metric, scope_sport), {})
                    days.setdefault(ref.local_date, []).append(_Measure(value, ref.local_date, ref.id, external))
    return measures


def _best(metric: training_thresholds_constants.ThresholdMetric, measures: Iterable[_Measure]) -> _Measure | None:
    """Return the best of the measures, the one of the smallest activity id on a tie, or ``None`` without any."""
    best: _Measure | None = None
    for measure in sorted(measures, key=lambda measure: measure.activity_id):
        if best is None or _RULES[metric].better(measure.value, best.value):
            best = measure
    return best


def _best_of_each_rank(
    metric: training_thresholds_constants.ThresholdMetric, measures: Sequence[_Measure]
) -> list[_Measure]:
    """Return the best external measure of a day, then its best one of any other source, leaving out a missing one."""
    bests = (
        _best(metric, (measure for measure in measures if measure.external is external)) for external in (True, False)
    )
    return [best for best in bests if best is not None]


def _is_confirmed(measure: _Measure, earlier: Iterable[tuple[int, bool]]) -> bool:
    """Return whether an activity of an earlier day confirms a heart rate.

    Args:
        measure: The measure to confirm.
        earlier: The value of the best measure of each rank of each earlier day, and whether it is external.

    Returns:
        ``True`` when one of a source at least as high is within the confirmation margin.
    """
    return any(
        abs(value - measure.value) <= detection_constants.CONFIRMATION_MARGIN_BPM and (external or not measure.external)
        for value, external in earlier
    )


def _heart_rate_replaces(measure: _Measure, in_force: _InForce | None, estimate: int | None) -> bool:
    """Return whether a confirmed heart rate takes the place of the value in force.

    Args:
        measure: The confirmed measure.
        in_force: The value in force, ``None`` for none.
        estimate: The age estimate of the metric on the day, ``None`` without one.

    Returns:
        ``True`` when the measure is the value from its day.
    """
    if in_force is None:
        return estimate is None or measure.value > estimate
    if in_force.entered is not None and measure.value <= in_force.entered:
        return False
    held = in_force.detected
    if held is None:
        return True
    if held.external and not measure.external:
        return False
    aged = training_thresholds_integration.aged_heart_rate(held.value, held.day, measure.day)
    if measure.external and not held.external:
        return measure.value >= detection_constants.EXTERNAL_REPLACEMENT_SHARE * aged
    return measure.value > aged


def _heart_rate_of_day(
    measures: Sequence[_Measure],
    earlier: Collection[tuple[int, bool]],
    in_force: _InForce | None,
    estimate: int | None,
) -> _Measure | None:
    """Return the heart rate a day sets: the first of its best ones that is confirmed and replaces the value in force.

    Args:
        measures: The best measure of each rank of the day, the external one first.
        earlier: The value of the best measure of each rank of each earlier day, and whether it is external.
        in_force: The value in force, ``None`` for none.
        estimate: The age estimate of the metric on the day, ``None`` without one.

    Returns:
        The measure, or ``None`` when the day sets none.
    """
    for measure in measures:
        if _is_confirmed(measure, earlier) and _heart_rate_replaces(measure, in_force, estimate):
            return measure
    return None


def _effort_of_day(
    metric: training_thresholds_constants.ThresholdMetric, measures: Sequence[_Measure], in_force: _InForce | None
) -> _Measure | None:
    """Return the power or pace a day sets: its best one, when it is strictly better than the value in force.

    Args:
        metric: The metric.
        measures: The measures of the day.
        in_force: The value in force, ``None`` for none.

    Returns:
        The measure, or ``None`` when the day sets none.
    """
    best = _best(metric, measures)
    if best is None or in_force is None:
        return best
    held = in_force.detected.value if in_force.detected is not None else in_force.entered
    return best if held is None or _RULES[metric].better(best.value, held) else None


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

    The value in force in a scope is its latest value, entered or detected, as the value of a date is resolved: for a
    sport, its own latest value, else the latest one entered for all sports. A day on which the athlete entered a value
    for the scope is theirs, so no activity that day gives one, and a day gives at most one value. The days after today
    are ignored.

    A power or a pace sets a value when it is strictly better than the one in force, so it never gets worse by itself.

    A heart rate counts only when an activity of an earlier day, of a source at least as high, gave a value close to it:
    an external sensor ranks above every other source. Of each day, only the best heart rate of each rank counts, to set
    a value and to confirm one of a later day, whether or not it is itself confirmed. A bad reading within the bounds
    can therefore hide another activity of its day. A confirmed one replaces a detected value of the same rank when it
    is above what that value is worth after ageing, so a value can come down over the years. One of a higher rank
    replaces it from a share of that worth, and one of a lower rank never does. A value the athlete entered does not
    age, and no later heart rate sets a value that is not above it. With no value in force, a max heart rate must be
    above the age estimate on its day, when there is one.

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
    measures_by_scope = _measures_by_day(day_refs, peaks)
    for scope in sorted(measures_by_scope, key=lambda scope: (scope[0].value, scope[1].value if scope[1] else "")):
        metric, sport = scope
        measures_by_day = measures_by_scope[scope]
        own_entered = _entered_by_day(entered, metric, sport)
        shared_entered = _entered_by_day(entered, metric, None) if sport is not None else {}
        own: _InForce | None = None
        shared: _InForce | None = None
        earlier: set[tuple[int, bool]] = set()
        for day in sorted(measures_by_day.keys() | own_entered.keys() | shared_entered.keys()):
            if day > today:
                break
            if day in own_entered:
                own = _InForce(own_entered[day])
            if day in shared_entered:
                shared = _InForce(shared_entered[day])
            measures = measures_by_day.get(day, [])
            if metric in _HEART_RATE_METRICS:
                measures = _best_of_each_rank(metric, measures)
            if day not in own_entered:
                in_force = own if own is not None else shared
                if metric in _HEART_RATE_METRICS:
                    estimate: int | None = None
                    if metric is _METRIC.MAX_HR and max_hr_estimate is not None:
                        estimate = max_hr_estimate(day)
                    chosen = _heart_rate_of_day(measures, earlier, in_force, estimate)
                else:
                    chosen = _effort_of_day(metric, measures, in_force)
                if chosen is not None:
                    detected.append(
                        training_thresholds_contracts.DetectedThreshold(
                            metric=metric,
                            sport=sport,
                            value=chosen.value,
                            effective_from=day,
                            activity_id=chosen.activity_id,
                        )
                    )
                    own = _InForce(in_force.entered if in_force is not None else None, chosen)
            earlier.update((measure.value, measure.external) for measure in measures)
    return detected
