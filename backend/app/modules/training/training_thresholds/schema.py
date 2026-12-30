"""Pydantic request and response shapes for training thresholds."""

import datetime
import uuid
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

import core.pagination as core_pagination
import core.partial_update as core_partial_update
import core.types as core_types
import modules.training.training_thresholds.constants as training_thresholds_constants

_VALUE_DESCRIPTION = (
    "Value in the metric's unit: bpm for max_hr, resting_hr and threshold_hr, watts for ftp, "
    "seconds per kilometer for threshold_pace, seconds per 100 meters for css"
)


def check_value(metric: training_thresholds_constants.ThresholdMetric, value: int) -> None:
    """Refuse a value outside its metric's bounds.

    Args:
        metric: The threshold metric.
        value: The value, in the metric's unit.

    Raises:
        ValueError: If the value is outside the bounds.
    """
    lowest, highest = training_thresholds_constants.VALUE_BOUNDS[metric]
    if not lowest <= value <= highest:
        raise ValueError(f"{metric} must be between {lowest} and {highest}")


def check_sport(
    metric: training_thresholds_constants.ThresholdMetric, sport: training_thresholds_constants.TrainingSport | None
) -> None:
    """Refuse a sport a metric cannot be recorded for.

    Args:
        metric: The threshold metric.
        sport: The sport, or ``None`` for all sports.

    Raises:
        ValueError: If the metric cannot be recorded for that sport.
    """
    if sport not in training_thresholds_constants.ALLOWED_SPORTS[metric]:
        raise ValueError(f"{metric} cannot be recorded for {sport or 'all sports'}")


class TrainingThresholdCreate(BaseModel):
    """A threshold value a client records.

    Attributes:
        metric: Which threshold.
        sport: The sport it is specific to, or ``None`` for all sports.
        value: The value, in the metric's unit.
        effective_from: The first day the value applies.
    """

    metric: training_thresholds_constants.ThresholdMetric = Field(..., description="Which threshold")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport the threshold is specific to; null for all sports"
    )
    value: StrictInt = Field(..., description=_VALUE_DESCRIPTION)
    effective_from: core_types.RecordDate = Field(..., description="First day the value applies (local date)")

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _check_sport_and_value(self) -> Self:
        """Apply the metric's sport rule and bounds.

        Returns:
            The validated threshold.

        Raises:
            ValueError: If the sport or the value does not fit the metric.
        """
        check_sport(self.metric, self.sport)
        check_value(self.metric, self.value)
        return self


class TrainingThresholdUpdate(core_partial_update.NotClearable):
    """The fields a PATCH changes on a threshold value.

    The metric and the sport cannot change, because that is a different threshold: a client deletes the value
    and records a new one. The value's bounds depend on the stored metric, so the service checks them.

    Attributes:
        value: The new value, in the metric's unit.
        effective_from: The new first day the value applies.
    """

    not_clearable: ClassVar[tuple[str, ...]] = ("value", "effective_from")

    value: StrictInt | None = Field(default=None, description=_VALUE_DESCRIPTION)
    effective_from: core_types.RecordDate | None = Field(
        default=None, description="First day the value applies (local date)"
    )

    model_config = ConfigDict(extra="forbid")


class TrainingThresholdRead(BaseModel):
    """A recorded threshold value.

    Attributes:
        id: Unique identifier of the value.
        user_id: Its owner.
        metric: Which threshold.
        sport: The sport it is specific to, or ``None`` for all sports.
        value: The value, in the metric's unit.
        effective_from: The first day the value applies.
        source: Whether the athlete entered the value or it was detected from an activity.
        activity_id: The activity a detected value came from, or ``None`` for an entered value.
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    id: uuid.UUID = Field(..., description="Unique identifier of the threshold value")
    user_id: uuid.UUID = Field(..., description="The threshold's owner")
    metric: training_thresholds_constants.ThresholdMetric = Field(..., description="Which threshold")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport the threshold is specific to; null for all sports"
    )
    value: StrictInt = Field(..., description=_VALUE_DESCRIPTION)
    effective_from: datetime.date = Field(..., description="First day the value applies (local date)")
    source: training_thresholds_constants.ThresholdSource = Field(
        ..., description="Whether the value was entered by the athlete or detected from an activity"
    )
    activity_id: uuid.UUID | None = Field(
        default=None, description="The activity a detected value came from; null for an entered value"
    )
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")

    model_config = ConfigDict(from_attributes=True, extra="forbid")


#: One page of a user's threshold values.
TrainingThresholdPage = core_pagination.Page[TrainingThresholdRead]


class EffectiveThresholdRead(BaseModel):
    """A threshold value in force, and where it came from.

    Attributes:
        value: The value, in the metric's unit; a detected max or threshold heart rate is aged to the date asked for.
        source: Whether it was entered, detected, measured or estimated.
        as_of: When it was entered or detected to take effect, the latest night it was measured from, or the date
            it was estimated for.
    """

    value: StrictFloat = Field(
        ...,
        description=(
            _VALUE_DESCRIPTION + "; a detected max_hr or threshold_hr is lowered for the time since the day it took "
            "effect, so it can have a fraction, as a measured value can"
        ),
    )
    source: training_thresholds_constants.ThresholdSource = Field(
        ...,
        description=(
            "entered by the athlete, detected from an activity, measured from sleep records, or estimated from age"
        ),
    )
    as_of: datetime.date = Field(
        ...,
        description=(
            "For an entered or detected value, the day it took effect; for a measured one, the latest night it was "
            "measured from; for an estimated one, the date it was estimated for"
        ),
    )

    model_config = ConfigDict(extra="forbid")


class TrainingThresholdsEffectiveRead(BaseModel):
    """Every threshold in force for a user on a date and sport.

    Attributes:
        date: The date the values are in force on.
        sport: The sport asked for, or ``None`` for all sports.
        max_hr: The max heart rate, or ``None`` when none is known.
        resting_hr: The resting heart rate, or ``None`` when none is known.
        threshold_hr: The threshold heart rate, or ``None`` when none is entered or detected.
        ftp: The functional threshold power, or ``None`` when none is entered or detected.
        threshold_pace: The threshold pace, or ``None`` when none is entered or detected.
        css: The critical swim speed, or ``None`` when none is entered or detected.
    """

    date: datetime.date = Field(..., description="Local date the values are in force on")
    sport: training_thresholds_constants.TrainingSport | None = Field(
        default=None, description="Sport asked for; null for all sports"
    )
    max_hr: EffectiveThresholdRead | None = Field(default=None, description="Max heart rate in bpm")
    resting_hr: EffectiveThresholdRead | None = Field(default=None, description="Resting heart rate in bpm")
    threshold_hr: EffectiveThresholdRead | None = Field(default=None, description="Threshold heart rate in bpm")
    ftp: EffectiveThresholdRead | None = Field(default=None, description="Functional threshold power in watts")
    threshold_pace: EffectiveThresholdRead | None = Field(default=None, description="Threshold pace in s/km")
    css: EffectiveThresholdRead | None = Field(default=None, description="Critical swim speed in s/100 m")

    model_config = ConfigDict(extra="forbid")
