"""Constants of the training threshold detection package."""

from typing import Final

import modules.activities.activity.constants as activity_constants
import modules.training.training_thresholds.constants as training_thresholds_constants

_METRIC = training_thresholds_constants.ThresholdMetric
_SPORT = training_thresholds_constants.TrainingSport

#: The share of the best 20-minute effort that counts as threshold: a 20-minute effort is held above the threshold
#: that can be held for an hour (the TrainingPeaks rule for threshold heart rate and FTP).
SHARE_OF_PEAK_20_MIN: Final[float] = 0.95

#: The sports each detected metric is detected for; ``None`` is a value for all sports. Max heart rate is the same in
#: every sport, so every activity feeds it. Swimming heart rate is left out because wrist heart rate under water is
#: unreliable and many swim files have none. Critical swim speed is not detected because no automatic rule exists for
#: it, and resting heart rate is measured from sleep, so neither metric is here.
DETECTED_SPORTS: Final[dict[training_thresholds_constants.ThresholdMetric, frozenset[_SPORT | None]]] = {
    _METRIC.MAX_HR: frozenset({None}),
    _METRIC.THRESHOLD_HR: frozenset({_SPORT.RUN, _SPORT.BIKE}),
    _METRIC.FTP: frozenset({_SPORT.BIKE, _SPORT.RUN}),
    _METRIC.THRESHOLD_PACE: frozenset({_SPORT.RUN}),
}

#: The activity types no threshold is detected from. A multisport transition is a few minutes of changing kit, when a
#: wrist or chest sensor loses contact and reads spikes no effort explains.
UNDETECTED_ACTIVITY_TYPES: Final[frozenset[activity_constants.ActivityType]] = frozenset(
    {activity_constants.ActivityType.TRANSITION}
)

#: More types left out, by metric: the running threshold heart rate and pace are those held on the road, not on a trail.
UNDETECTED_TYPES_BY_METRIC: Final[
    dict[training_thresholds_constants.ThresholdMetric, frozenset[activity_constants.ActivityType]]
] = {
    _METRIC.THRESHOLD_HR: frozenset({activity_constants.ActivityType.TRAIL_RUN}),
    _METRIC.THRESHOLD_PACE: frozenset({activity_constants.ActivityType.TRAIL_RUN}),
}

#: How far apart two activities may be for one to confirm the other. A chosen value: two hard days may differ, but a
#: spike no other activity comes near is left out.
CONFIRMATION_MARGIN_BPM: Final[int] = 3

#: The share of a value from another source that a confirmed external-sensor measure must reach to replace it. A chosen
#: value: a wrist reading that was too high can come down, but not to a clearly easier activity.
EXTERNAL_REPLACEMENT_SHARE: Final[float] = 0.90

#: The activity types the threshold pace is deduced from: no trail, and no speed given by a treadmill or a platform.
PACE_DEDUCTION_TYPES: Final[frozenset[activity_constants.ActivityType]] = frozenset(
    {activity_constants.ActivityType.RUN, activity_constants.ActivityType.TRACK_RUN}
)

#: The rest are the limits of that deduction, all chosen values. The window ends on the day examined, and the bounds
#: around the threshold heart rate are included.
PACE_WINDOW_DAYS: Final[int] = 90
PACE_BPM_BELOW_THRESHOLD: Final[int] = 30
PACE_BPM_ABOVE_THRESHOLD: Final[int] = 5
PACE_MIN_SECONDS_AT_BPM: Final[int] = 120
PACE_MIN_FITTED_BPM: Final[int] = 8
PACE_MIN_FITTED_SECONDS: Final[int] = 60 * 60

#: The least time near the threshold heart rate counts every bpm from here up, held long enough to be fitted or not.
PACE_NEAR_BPM_BELOW_THRESHOLD: Final[int] = 10
PACE_MIN_NEAR_SECONDS: Final[int] = 20 * 60

#: In seconds per kilometre, from the detected pace in force.
PACE_MIN_CHANGE: Final[int] = 2
