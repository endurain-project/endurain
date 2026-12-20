"""Constants of the training load module."""

from enum import StrEnum
from typing import Final

import modules.training.training_thresholds.constants as training_thresholds_constants

#: Version of the algorithm that derives a training effort from an activity's samples. An effort below it is not
#: current, so a settle recomputes it; the scheduled net only tops up a bounded number per pass, so raising it needs a
#: data migration that walks the efforts again, as migration 25 does.
EFFORT_VERSION: Final[int] = 1

#: Most activities one pass of the scheduled effort net attempts, failed ones included.
SWEEP_MAX_SETTLES: Final[int] = 200


class TrainingLoadMethod(StrEnum):
    """The method that gave an activity's load, in the standard order.

    Attributes:
        POWER: Normalized power against functional threshold power.
        SWIM: Swim speed against critical swim speed.
        PACE: Speed against threshold pace.
        HEART_RATE: Heart rate stress score against threshold heart rate.
    """

    POWER = "power"
    SWIM = "swim"
    PACE = "pace"
    HEART_RATE = "heart_rate"


#: The sports with another method than heart rate, the only ones where measuring by heart rate first changes a load: the
#: ones the threshold of another method is recorded for.
HEART_RATE_FIRST_SPORTS: Final[frozenset[training_thresholds_constants.TrainingSport]] = frozenset(
    sport
    for metric in (
        training_thresholds_constants.ThresholdMetric.FTP,
        training_thresholds_constants.ThresholdMetric.CSS,
        training_thresholds_constants.ThresholdMetric.THRESHOLD_PACE,
    )
    for sport in training_thresholds_constants.ALLOWED_SPORTS[metric]
    if sport is not None
)

#: Time constants, in days, of the fitness and fatigue exponential averages.
FITNESS_DAYS: Final[int] = 42
FATIGUE_DAYS: Final[int] = 7

#: Exponent of the heart rate stress score weight ``x * e^(k * x)``, for men (and unspecified) and for women.
HRSS_K_MALE: Final[float] = 1.92
HRSS_K_FEMALE: Final[float] = 1.67

#: Days of the series returned when the client names no window, and the longest window it may ask for.
DEFAULT_WINDOW_DAYS: Final[int] = 90
MAX_WINDOW_DAYS: Final[int] = 1096

#: The profile archive's section and entry name of the settings.
PROFILE_SECTION_KEY: Final[str] = "training_load_settings"
