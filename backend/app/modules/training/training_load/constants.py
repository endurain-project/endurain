"""Constants of the training load module."""

from enum import StrEnum
from typing import Final

from modules.training.training_thresholds.constants import TrainingSport

#: Version of the algorithm that derives a training effort from an activity's samples. Raising it makes the
#: sweep recompute every stored effort below it.
EFFORT_VERSION: Final[int] = 1


class TrainingLoadMethod(StrEnum):
    """The method that gave an activity's load, in priority order.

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


#: Time constants, in days, of the fitness and fatigue exponential averages.
FITNESS_DAYS: Final[int] = 42
FATIGUE_DAYS: Final[int] = 7

#: The sports whose pace load uses the grade-adjusted speed of the effort.
GRADED_SPORTS: Final[frozenset[TrainingSport]] = frozenset({TrainingSport.RUN, TrainingSport.WALK, TrainingSport.HIKE})

#: Exponent of the heart rate stress score weight ``x * e^(k * x)``, for men (and unspecified) and for women.
HRSS_K_MALE: Final[float] = 1.92
HRSS_K_FEMALE: Final[float] = 1.67

#: Days of the series returned when the client names no window, and the longest window it may ask for.
DEFAULT_WINDOW_DAYS: Final[int] = 90
MAX_WINDOW_DAYS: Final[int] = 1096
