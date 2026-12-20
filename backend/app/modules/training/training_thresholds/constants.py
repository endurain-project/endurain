"""Constants of the training thresholds module."""

from enum import StrEnum
from typing import Final


class ThresholdMetric(StrEnum):
    """The thresholds an athlete can record.

    Attributes:
        MAX_HR: Maximum heart rate, in bpm.
        RESTING_HR: Resting heart rate, in bpm.
        THRESHOLD_HR: Lactate threshold heart rate, in bpm.
        FTP: Functional threshold power, in watts.
        THRESHOLD_PACE: Threshold pace, in seconds per kilometer.
        CSS: Critical swim speed as a pace, in seconds per 100 meters.
    """

    MAX_HR = "max_hr"
    RESTING_HR = "resting_hr"
    THRESHOLD_HR = "threshold_hr"
    FTP = "ftp"
    THRESHOLD_PACE = "threshold_pace"
    CSS = "css"


class ThresholdSource(StrEnum):
    """Where an effective threshold came from.

    Attributes:
        ENTERED: The athlete recorded it.
        DETECTED: Detected from the athlete's activities.
        MEASURED: Derived from recorded data (resting heart rate from sleep records).
        ESTIMATED: Estimated from a formula (max heart rate from age).
    """

    ENTERED = "entered"
    DETECTED = "detected"
    MEASURED = "measured"
    ESTIMATED = "estimated"


class TrainingSport(StrEnum):
    """The sports a threshold can be specific to.

    The keys of ``modules.activities.activity.constants.ACTIVITY_TYPES_BY_SPORT``, declared here so the API
    schema names them; ``tests/training/training_thresholds/test_constants.py`` keeps the two equal.
    """

    RUN = "run"
    BIKE = "bike"
    SWIM = "swim"
    WALK = "walk"
    HIKE = "hike"
    ROWING = "rowing"
    SNOW_SKI = "snow_ski"
    SNOWBOARD = "snowboard"
    WINDSURF = "windsurf"
    STAND_UP_PADDLING = "stand_up_paddling"
    SURF = "surf"
    KAYAKING = "kayaking"
    SAILING = "sailing"
    SNOW_SHOEING = "snow_shoeing"
    INLINE_SKATING = "inline_skating"


_EVERY_SPORT: Final[frozenset[TrainingSport | None]] = frozenset(TrainingSport)

#: The sports each metric may be recorded for; ``None`` is a row for all sports. Heart rate applies to every sport
#: and resting heart rate does not depend on the sport. Power is a cycling threshold and also a running one, as
#: running power; pace thresholds are a running one; swimming has its own, CSS. This follows what Strava, Polar
#: and TrainingPeaks offer per sport
#: (https://support.strava.com/hc/en-us/articles/39113532401421-Training-Zones-on-Strava,
#: https://support.polar.com/us-en/how_can_i_edit_sport_profiles_in_polar_flow_web_service_all_devices,
#: https://www.trainingpeaks.com/learn/trainingpeaks-athlete-user-guide/).
ALLOWED_SPORTS: Final[dict[ThresholdMetric, frozenset[TrainingSport | None]]] = {
    ThresholdMetric.MAX_HR: _EVERY_SPORT | {None},
    ThresholdMetric.RESTING_HR: frozenset({None}),
    ThresholdMetric.THRESHOLD_HR: _EVERY_SPORT | {None},
    ThresholdMetric.FTP: frozenset({TrainingSport.BIKE, TrainingSport.RUN}),
    ThresholdMetric.THRESHOLD_PACE: frozenset({TrainingSport.RUN}),
    ThresholdMetric.CSS: frozenset({TrainingSport.SWIM}),
}

#: Lowest and highest value accepted per metric, inclusive, in the metric's unit. The heart-rate bounds are the
#: ones the user profile used for its max heart rate; pace runs from 1:00 to 30:00 per km and CSS from 0:30 to
#: 10:00 per 100 m.
VALUE_BOUNDS: Final[dict[ThresholdMetric, tuple[int, int]]] = {
    ThresholdMetric.MAX_HR: (30, 250),
    ThresholdMetric.RESTING_HR: (20, 150),
    ThresholdMetric.THRESHOLD_HR: (30, 250),
    ThresholdMetric.FTP: (1, 2500),
    ThresholdMetric.THRESHOLD_PACE: (60, 1800),
    ThresholdMetric.CSS: (30, 600),
}

#: The metrics whose detected value declines with age when it is read on a later date.
AGED_METRICS: Final[frozenset[ThresholdMetric]] = frozenset({ThresholdMetric.MAX_HR, ThresholdMetric.THRESHOLD_HR})

#: How many nights, ending on the date asked, a measured resting heart rate is taken from. Two weeks covers a
#: watch left charging or a trip without it, while staying close to current fitness.
MEASURED_RESTING_HR_WINDOW_DAYS: Final[int] = 14

#: The fewest nights with a resting heart rate a measured value needs. Their median ignores one bad night
#: (alcohol, illness, poor sleep), which a single reading would not.
MEASURED_RESTING_HR_MIN_NIGHTS: Final[int] = 3

#: Name of the profile archive section, and its count key.
PROFILE_SECTION_KEY: Final[str] = "training_thresholds"

#: The archive entry holding the thresholds.
PROFILE_ARCHIVE_PATH: Final[str] = "data/training_thresholds.json"

#: The archive entry in which an archive from before v0.23 carries the user's max heart rate.
LEGACY_PROFILE_USER_PATH: Final[str] = "data/user.json"
