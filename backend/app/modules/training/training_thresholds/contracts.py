"""Typed seams of the training thresholds module, for other modules. Never serialized."""

import uuid
from dataclasses import dataclass
from datetime import date

import modules.training.training_thresholds.constants as training_thresholds_constants


@dataclass(frozen=True, kw_only=True)
class ResolvedThreshold:
    """A threshold value in force on a date, and where it came from.

    Attributes:
        value: The value, in the metric's unit (see ``ThresholdMetric``).
        source: Whether it was entered, detected, measured or estimated.
        as_of: For an entered or detected value, the date it took effect; for a measured one, the latest night it
            was measured from; for an estimate, the date it was estimated for.
    """

    value: float
    source: training_thresholds_constants.ThresholdSource
    as_of: date


@dataclass(frozen=True, kw_only=True)
class DetectedThreshold:
    """A threshold value detected from an activity, to be stored as a detected row.

    Attributes:
        metric: Which threshold.
        sport: The sport it is specific to, or ``None`` for all sports.
        value: The value, in the metric's unit.
        effective_from: The day the value took effect: the local day of the activity.
        activity_id: The activity the value was detected from.
    """

    metric: training_thresholds_constants.ThresholdMetric
    sport: training_thresholds_constants.TrainingSport | None
    value: int
    effective_from: date
    activity_id: uuid.UUID
