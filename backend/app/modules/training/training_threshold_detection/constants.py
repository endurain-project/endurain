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
#: wrist or chest sensor loses contact and reads spikes no effort explains, and a detected value is never lowered.
UNDETECTED_ACTIVITY_TYPES: Final[frozenset[activity_constants.ActivityType]] = frozenset(
    {activity_constants.ActivityType.TRANSITION}
)
