"""Typed seams of the training thresholds module, for other modules. Never serialized."""

from dataclasses import dataclass
from datetime import date

import modules.training.training_thresholds.constants as training_thresholds_constants


@dataclass(frozen=True, kw_only=True)
class ResolvedThreshold:
    """A threshold value in force on a date, and where it came from.

    Attributes:
        value: The value, in the metric's unit (see ``ThresholdMetric``).
        source: Whether it was entered, measured or estimated.
        as_of: For an entered value, the date it took effect; for a measured one, the latest night it was
            measured from; for an estimate, the date it was estimated for.
    """

    value: float
    source: training_thresholds_constants.ThresholdSource
    as_of: date
