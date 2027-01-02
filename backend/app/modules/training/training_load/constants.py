"""Constants of the training load module."""

from datetime import timedelta
from enum import StrEnum
from typing import Final

import modules.training.training_thresholds.constants as training_thresholds_constants

#: Version of the algorithm that derives a training effort from an activity's samples. An effort below it is not
#: current, so a settle recomputes it; a pass of the scheduled net is bounded in time, so raising it needs a
#: data migration that walks the efforts again, as migration 25 does.
EFFORT_VERSION: Final[int] = 5

#: Seconds one pass of the scheduled effort net settles activities for, the activity it is on finished.
EFFORT_SWEEP_TIME_BUDGET_SECONDS: Final[float] = 600.0

#: The activity columns a load reads, directly or through the local date and the leaf and hidden conditions; an update
#: that writes one of them recomputes the owner's stored daily loads.
ACTIVITY_LOAD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "activity_type",
        "start_time",
        "timezone",
        "total_timer_time",
        "distance",
        "normalized_power",
        "average_hr",
        "workout_rpe",
        "parent_activity_id",
        "is_hidden",
        "analysis_version",
    }
)

#: How long a recompute of a user's stored daily loads holds its claim when its holder never releases it.
RECOMPUTE_CLAIM_SECONDS: Final[int] = 600

#: The scheduled net recomputes a user whose stored daily loads were computed longer ago than this, so a change whose
#: event was lost, or that publishes none, reaches them within it.
REFRESH_INTERVAL: Final[timedelta] = timedelta(days=1)

#: Seconds one pass of the scheduled load net recomputes users for, the user it is on finished.
LOAD_SWEEP_TIME_BUDGET_SECONDS: Final[float] = 600.0
#: Users listed at a time by the scheduled load net.
LOAD_SWEEP_BATCH_SIZE: Final[int] = 100


class TrainingLoadMethod(StrEnum):
    """The method that gave an activity's load, in the standard order.

    The last three estimate it instead of measuring it.

    Attributes:
        POWER: Normalized power against functional threshold power.
        SWIM: Swim speed against critical swim speed.
        PACE: Speed against threshold pace.
        HEART_RATE: Heart rate stress score against threshold heart rate.
        RPE: The hourly heart rate load the athlete's perceived exertion goes with, times the active time.
        USUAL: The athlete's usual hourly load in the sport, times the active time.
        ASSUMED: A fixed hourly load, times the active time.
    """

    POWER = "power"
    SWIM = "swim"
    PACE = "pace"
    HEART_RATE = "heart_rate"
    RPE = "rpe"
    USUAL = "usual"
    ASSUMED = "assumed"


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

#: Days of a week, and how many weeks one is compared with.
WEEK_DAYS: Final[int] = 7
PREVIOUS_WEEKS: Final[int] = 4

#: Days between the two ends of the trend, and the fewest days with a load in the ``FITNESS_DAYS`` days up to each end.
TREND_DAYS: Final[int] = 28
TREND_MIN_LOADED_DAYS: Final[int] = 6

#: Exponent of the heart rate stress score weight ``x * e^(k * x)``, for men (and unspecified) and for women.
HRSS_K_MALE: Final[float] = 1.92
HRSS_K_FEMALE: Final[float] = 1.67

#: How far above the max heart rate, in bpm, a reading counts: an effort can pass the known max a little. Chosen value.
MAX_HR_MARGIN_BPM: Final[int] = 8

#: The usual hourly load of a sport: the median of its measured activities in this many days, at least this many.
USUAL_WINDOW_DAYS: Final[int] = 180
USUAL_MIN_ACTIVITIES: Final[int] = 3

#: The perceived exertion of an activity is read on the scale of the activity's own schema; a value off it is none.
RPE_LOWEST: Final[int] = 10
RPE_HIGHEST: Final[int] = 100

#: The line from perceived exertion to hourly heart rate load is fitted over ``USUAL_WINDOW_DAYS`` days, on this many.
RPE_MIN_ACTIVITIES: Final[int] = 10

#: Load of an hour that nothing measures: 65 % of the heart rate reserve for an endurance sport, 40 % otherwise, which
#: a threshold at 87 % of the reserve puts near 50 and 20.
ASSUMED_LOAD_PER_HOUR_ENDURANCE: Final[float] = 50.0
ASSUMED_LOAD_PER_HOUR_OTHER: Final[float] = 20.0
ENDURANCE_SPORTS: Final[frozenset[training_thresholds_constants.TrainingSport]] = frozenset(
    {
        training_thresholds_constants.TrainingSport.RUN,
        training_thresholds_constants.TrainingSport.BIKE,
        training_thresholds_constants.TrainingSport.SWIM,
        training_thresholds_constants.TrainingSport.ROWING,
    }
)

#: Days of the series returned when the client names no window, and the longest window it may ask for.
DEFAULT_WINDOW_DAYS: Final[int] = 90
MAX_WINDOW_DAYS: Final[int] = 1096

#: The profile archive's section and entry name of the settings.
PROFILE_SECTION_KEY: Final[str] = "training_load_settings"
