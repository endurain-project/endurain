"""Contracts of the training load module."""

from dataclasses import dataclass
from datetime import date

from modules.training.training_load.constants import TrainingLoadMethod
from modules.training.training_thresholds.constants import ThresholdMetric, ThresholdSource, TrainingSport


@dataclass(frozen=True)
class ActivityLoad:
    """The training load of one activity.

    Attributes:
        load: Load, 100 for one hour at threshold; None when no method applies.
        intensity: Intensity factor of the method; None for heart rate or when there is no load.
        method: Method that gave the load.
        threshold_metric: Threshold the load was measured against.
        threshold_value: Value of that threshold, in its unit.
        threshold_source: Where that threshold came from.
        missing: Thresholds that would let a method with data apply, in method order.
        sport: Training sport of the activity; None for a type without a sport or a multisport activity.
    """

    load: float | None
    intensity: float | None
    method: TrainingLoadMethod | None
    threshold_metric: ThresholdMetric | None
    threshold_value: float | None
    threshold_source: ThresholdSource | None
    missing: tuple[ThresholdMetric, ...]
    sport: TrainingSport | None


@dataclass(frozen=True)
class DayValues:
    """The training load numbers of one day.

    Attributes:
        date: Local date.
        load: Sum of the loads of the activities of the day.
        fitness: Long-term load average at the end of the day.
        fatigue: Short-term load average at the end of the day.
        form: Fitness minus fatigue at the end of the previous day.
    """

    date: date
    load: float
    fitness: float
    fatigue: float
    form: float
