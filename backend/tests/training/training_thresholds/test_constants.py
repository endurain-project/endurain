"""Tests that the training thresholds constants agree with each other and with the activities module."""

import modules.activities.activity.constants as activity_constants
import modules.training.training_thresholds.constants as training_thresholds_constants


def test_the_training_sports_are_the_sports_of_the_activity_types() -> None:
    assert {sport.value for sport in training_thresholds_constants.TrainingSport} == set(
        activity_constants.ACTIVITY_TYPES_BY_SPORT
    )


def test_every_metric_states_the_sports_it_allows() -> None:
    assert set(training_thresholds_constants.ALLOWED_SPORTS) == set(training_thresholds_constants.ThresholdMetric)


def test_the_sports_each_metric_allows_follow_the_industry() -> None:
    sports = training_thresholds_constants.TrainingSport
    allowed = training_thresholds_constants.ALLOWED_SPORTS
    metric = training_thresholds_constants.ThresholdMetric
    assert allowed[metric.FTP] == {sports.BIKE, sports.RUN}
    assert allowed[metric.THRESHOLD_PACE] == {sports.RUN}
    assert allowed[metric.CSS] == {sports.SWIM}
    assert allowed[metric.RESTING_HR] == {None}
    for heart_rate in (metric.MAX_HR, metric.THRESHOLD_HR):
        assert allowed[heart_rate] == set(sports) | {None}


def test_every_metric_states_its_value_bounds() -> None:
    assert set(training_thresholds_constants.VALUE_BOUNDS) == set(training_thresholds_constants.ThresholdMetric)
