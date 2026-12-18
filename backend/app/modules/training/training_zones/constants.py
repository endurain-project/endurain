"""Constants of the training zones module."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import modules.training.training_thresholds.constants as training_thresholds_constants


class ZoneKind(StrEnum):
    """What a set of zones divides.

    Attributes:
        HEART_RATE: Heart-rate zones, in bpm.
        POWER: Power zones, in watts.
        PACE: Pace zones, as speed in metres per second.
    """

    HEART_RATE = "heart_rate"
    POWER = "power"
    PACE = "pace"


class ZoneMethod(StrEnum):
    """How the edges of a set of zones are read.

    Attributes:
        PERCENT_MAX_HR: Edges are percentages of the max heart rate.
        PERCENT_HRR: Edges are percentages of the heart-rate reserve (max minus resting), added to the resting
            heart rate.
        PERCENT_THRESHOLD_HR: Edges are percentages of the threshold heart rate.
        PERCENT_FTP: Edges are percentages of the functional threshold power.
        PERCENT_THRESHOLD_PACE: Edges are percentages of the threshold pace (time per kilometre), not of speed.
        PERCENT_CSS: Edges are percentages of the critical swim speed as a pace (time per 100 metres).
    """

    PERCENT_MAX_HR = "percent_max_hr"
    PERCENT_HRR = "percent_hrr"
    PERCENT_THRESHOLD_HR = "percent_threshold_hr"
    PERCENT_FTP = "percent_ftp"
    PERCENT_THRESHOLD_PACE = "percent_threshold_pace"
    PERCENT_CSS = "percent_css"


#: The methods a kind of zones can use. Garmin sets heart-rate zones as %max HR, %HRR or %LTHR
#: (https://www8.garmin.com/manuals-apac/webhelp/forerunner945/EN-SG/GUID-6CC225C9-01C6-4B58-A40D-6B1A80091092-1111.html).
METHODS_BY_KIND: Final[dict[ZoneKind, frozenset[ZoneMethod]]] = {
    ZoneKind.HEART_RATE: frozenset(
        {ZoneMethod.PERCENT_MAX_HR, ZoneMethod.PERCENT_HRR, ZoneMethod.PERCENT_THRESHOLD_HR}
    ),
    ZoneKind.POWER: frozenset({ZoneMethod.PERCENT_FTP}),
    ZoneKind.PACE: frozenset({ZoneMethod.PERCENT_THRESHOLD_PACE, ZoneMethod.PERCENT_CSS}),
}

#: The threshold metrics each method reads, in the order its formula uses them. Platforms store the edges as
#: percentages of an anchor and derive bpm, watts or pace from it (https://forum.intervals.icu/t/popular-training-zone-setups/3866).
ANCHORS_BY_METHOD: Final[dict[ZoneMethod, tuple[training_thresholds_constants.ThresholdMetric, ...]]] = {
    ZoneMethod.PERCENT_MAX_HR: (training_thresholds_constants.ThresholdMetric.MAX_HR,),
    ZoneMethod.PERCENT_HRR: (
        training_thresholds_constants.ThresholdMetric.MAX_HR,
        training_thresholds_constants.ThresholdMetric.RESTING_HR,
    ),
    ZoneMethod.PERCENT_THRESHOLD_HR: (training_thresholds_constants.ThresholdMetric.THRESHOLD_HR,),
    ZoneMethod.PERCENT_FTP: (training_thresholds_constants.ThresholdMetric.FTP,),
    ZoneMethod.PERCENT_THRESHOLD_PACE: (training_thresholds_constants.ThresholdMetric.THRESHOLD_PACE,),
    ZoneMethod.PERCENT_CSS: (training_thresholds_constants.ThresholdMetric.CSS,),
}

#: The sports each method may be set for; ``None`` is a setting for all sports. Each is the allowed sports of the
#: method's anchor, so the two cannot drift. The exceptions are deliberate: percent_hrr reads the max heart rate's
#: sports, because the resting heart rate is recorded for all sports only and is looked up for the sport at use
#: time; percent_ftp adds ``None``, because an FTP is recorded per sport (never for all sports) while the zone
#: percentages may apply to every sport, and the FTP is looked up for the activity's sport at use time.
ALLOWED_SPORTS_BY_METHOD: Final[dict[ZoneMethod, frozenset[training_thresholds_constants.TrainingSport | None]]] = {
    ZoneMethod.PERCENT_MAX_HR: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.MAX_HR
    ],
    ZoneMethod.PERCENT_HRR: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.MAX_HR
    ],
    ZoneMethod.PERCENT_THRESHOLD_HR: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.THRESHOLD_HR
    ],
    ZoneMethod.PERCENT_FTP: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.FTP
    ]
    | {None},
    ZoneMethod.PERCENT_THRESHOLD_PACE: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.THRESHOLD_PACE
    ],
    ZoneMethod.PERCENT_CSS: training_thresholds_constants.ALLOWED_SPORTS[
        training_thresholds_constants.ThresholdMetric.CSS
    ],
}

#: The methods whose edges are a percentage of a pace, so a harder zone has a smaller percentage and the edges
#: strictly decrease. X % of a pace is not X % of a speed.
DESCENDING_METHODS: Final[frozenset[ZoneMethod]] = frozenset(
    {ZoneMethod.PERCENT_THRESHOLD_PACE, ZoneMethod.PERCENT_CSS}
)

#: The fewest edges a set has: three zones. intervals.icu allows 3 to 7 zones and TrainingPeaks presets 4 to 10
#: (https://forum.intervals.icu/t/popular-training-zone-setups/3866).
MIN_EDGES: Final[int] = 2

#: The most edges a set has: ten zones, the most a TrainingPeaks preset has.
MAX_EDGES: Final[int] = 9

#: Lowest and highest edge accepted per method, inclusive, in whole percent. Heart rate cannot pass its anchor's
#: 100 %; power and pace edges go beyond it (Coggan's top level starts at 151 % of FTP, Friel's easiest pace zone
#: at 129 % of threshold pace).
EDGE_BOUNDS: Final[dict[ZoneMethod, tuple[int, int]]] = {
    ZoneMethod.PERCENT_MAX_HR: (1, 100),
    ZoneMethod.PERCENT_HRR: (1, 100),
    ZoneMethod.PERCENT_THRESHOLD_HR: (1, 300),
    ZoneMethod.PERCENT_FTP: (1, 300),
    ZoneMethod.PERCENT_THRESHOLD_PACE: (1, 300),
    ZoneMethod.PERCENT_CSS: (1, 300),
}


@dataclass(frozen=True)
class DefaultZones:
    """The zones in force for a kind when the athlete set nothing.

    Attributes:
        method: How the edges are read.
        edges_percent: The edges, in whole percent.
        sports: The sports the default applies to; ``None`` is the scope for all sports. A sport outside it has no
            default zones of the kind.
    """

    method: ZoneMethod
    edges_percent: tuple[int, ...]
    sports: frozenset[training_thresholds_constants.TrainingSport | None]


#: The zones in force when the athlete set nothing: the defaults of each kind, whose sports never overlap. Heart rate
#: is Garmin and Polar's %max HR zones at 60, 70, 80 and 90 % (https://www.polar.com/en/guide/heart-rate-zones), for
#: every sport. Power is Coggan's levels for cycling, a cycling standard
#: (https://www.trainingpeaks.com/learn/articles/power-training-levels/), and Stryd's five running power zones
#: (Easy, Moderate, Threshold, Interval, Repetition) for running, read from the run FTP in place of Stryd's critical
#: power (https://the5krunner.com/wp-content/uploads/2018/08/stryd-power-manual-3.pdf). Pace is Friel's pace zones
#: as a percentage of threshold pace, a running standard
#: (https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/), so only for running.
#: Swimming and the all-sports power scope have no standard and so no power default.
DEFAULT_ZONES: Final[dict[ZoneKind, tuple[DefaultZones, ...]]] = {
    ZoneKind.HEART_RATE: (
        DefaultZones(
            ZoneMethod.PERCENT_MAX_HR,
            (60, 70, 80, 90),
            frozenset(training_thresholds_constants.TrainingSport) | {None},
        ),
    ),
    ZoneKind.POWER: (
        DefaultZones(
            ZoneMethod.PERCENT_FTP,
            (56, 76, 91, 106, 121, 151),
            frozenset({training_thresholds_constants.TrainingSport.BIKE}),
        ),
        DefaultZones(
            ZoneMethod.PERCENT_FTP,
            (80, 90, 100, 115),
            frozenset({training_thresholds_constants.TrainingSport.RUN}),
        ),
    ),
    ZoneKind.PACE: (
        DefaultZones(
            ZoneMethod.PERCENT_THRESHOLD_PACE,
            (129, 113, 105, 100, 96, 89),
            frozenset({training_thresholds_constants.TrainingSport.RUN}),
        ),
    ),
}

#: Name of the profile archive section, and its count key.
PROFILE_SECTION_KEY: Final[str] = "training_zone_sets"

#: The archive entry holding the zone sets.
PROFILE_ARCHIVE_PATH: Final[str] = "data/training_zone_sets.json"
