"""Pydantic request and response shapes for training load."""

import datetime
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StrictInt, field_serializer, field_validator

import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.training.training_load.constants as training_load_constants
import modules.training.training_thresholds.constants as training_thresholds_constants

#: A number rounded to one decimal on output.
_Tenth = Annotated[float, PlainSerializer(lambda value: round(value, 1), return_type=float)]


class TrainingLoadTypeRead(BaseModel):
    """The training load of one activity type on one local day.

    Attributes:
        activity_type: The activity type.
        load: Training load of the day's activities of the type.
    """

    activity_type: activity_constants.ActivityType = Field(
        ..., description="Activity type; a leg of a multisport activity counts under its own type"
    )
    load: _Tenth = Field(
        ..., description="Training load of the day's activities of this type, 100 = one hour at threshold"
    )

    model_config = ConfigDict(from_attributes=True)


class TrainingLoadDayRead(BaseModel):
    """The training load numbers of one local day.

    Attributes:
        date: The local date.
        load: Training load of the day's activities.
        by_type: Training load of each activity type of the day.
        fitness: Fitness at the end of the day.
        fatigue: Fatigue at the end of the day.
        form: Form of the day.
    """

    date: datetime.date = Field(..., description="Local date")
    load: float = Field(..., description="Training load of the day's activities, 100 = one hour at threshold")
    by_type: list[TrainingLoadTypeRead] = Field(
        ...,
        description="Training load of each activity type of the day, one entry per type; empty when no activity of the "
        "day has a load. Each is rounded on its own, so their sum can differ from `load` by up to 0.1 per entry",
    )
    fitness: float = Field(
        ..., description="Fitness (chronic training load): 42-day exponentially weighted average of the daily load"
    )
    fatigue: float = Field(
        ..., description="Fatigue (acute training load): 7-day exponentially weighted average of the daily load"
    )
    form: float = Field(..., description="Form (training stress balance): the previous day's fitness minus its fatigue")

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("load", "fitness", "fatigue", "form")
    def _round_to_a_tenth(self, value: float) -> float:
        """Round a load number to one decimal on output.

        Args:
            value: The unrounded number.

        Returns:
            The number to one decimal.
        """
        return round(value, 1)


class TrainingWeekLoadRead(BaseModel):
    """The load of the 7 days before the last day of the window, against the weeks before them.

    Attributes:
        detail_locked: Whether the numbers read a day older than the days the account sees in detail; every other field
            is then ``None``.
        load: Load of the 7 days.
        change_percent: Change from the average week before them.
        previous_loads: Load of each week before them, oldest first.
    """

    detail_locked: bool = Field(
        ...,
        description="Whether these numbers read a day older than the days your account sees in activity detail, so "
        "none of them is served",
    )
    load: _Tenth | None = Field(
        ...,
        description="Training load of the 7 days before the last day of the window, 100 = one hour at threshold; null "
        "only when `detail_locked` is true",
    )
    change_percent: _Tenth | None = Field(
        ...,
        description="Change of `load`, in percent, from the average week of the 28 days before those 7, or of the days "
        "since the first load when fewer; null with fewer than 7 such days or without any load in them",
    )
    previous_loads: list[_Tenth] | None = Field(
        ...,
        description="Training load of each of the 4 weeks before those 7 days, oldest first, 100 = one hour at "
        "threshold; only whole weeks since the first load count, so a short history gives fewer, or an empty list; "
        "null only when `detail_locked` is true",
    )

    model_config = ConfigDict(from_attributes=True)


class TrainingLoadTrendRead(BaseModel):
    """The trend of the long-term daily load average on the last day of the window.

    Attributes:
        detail_locked: Whether the numbers are withheld because the day they compare with is older than the days the
            account sees in detail; every other field is then ``None``.
        change_percent: Change of the average over 28 days.
        average_load: The average.
    """

    detail_locked: bool = Field(
        ...,
        description="Whether both numbers are withheld because the day they compare with, 29 days before the last day "
        "of the window, is older than the days your account sees in activity detail; false when they are null for "
        "another reason",
    )
    change_percent: _Tenth | None = Field(
        ...,
        description="Change of the average daily load, in percent, over the 28 days up to the day before the last day "
        "of the window; null with less than 42 days since the first load, or with fewer than 6 days with a load in "
        "the 42 days up to either end of the change",
    )
    average_load: _Tenth | None = Field(
        ...,
        description="Average daily load on the last day of the window, 100 = one hour at threshold: the 42-day "
        "exponentially weighted average over the days since the first load only; null when `change_percent` is",
    )

    model_config = ConfigDict(from_attributes=True)


class TrainingLoadSeriesRead(BaseModel):
    """The daily training load numbers of a window.

    Attributes:
        start_date: First day of the window.
        end_date: Last day of the window.
        days: One entry per day that is served, oldest first.
        updating: Whether the days are recomputed after a change, so they, the week and the trend are from before it.
        locked_through: Last day of the window left out as older than the days the account sees in detail.
        detail_days: How many days back the account sees detail, when days are left out.
        week: The 7 days before the last day of the window.
        trend: The long-term average on the last day of the window.
    """

    start_date: datetime.date = Field(..., description="First day of the window (local date)")
    end_date: datetime.date = Field(..., description="Last day of the window (local date)")
    days: list[TrainingLoadDayRead] = Field(
        ..., description="One entry per day of the window after `locked_through`, oldest first"
    )
    updating: bool = Field(
        ...,
        description="True while the days are recomputed after a change of an activity, a threshold, a night's "
        "resting heart rate, the body profile or the settings; `days`, `week` and `trend` are from before it until "
        "then",
    )
    locked_through: datetime.date | None = Field(
        ...,
        description="Last day of the window that is older than the days your account sees in activity detail, so it "
        "and the days before it are left out; null when the whole window is served",
    )
    detail_days: int | None = Field(
        ...,
        description="How many days back your account sees activity detail; null when the whole window is served",
    )
    week: TrainingWeekLoadRead = Field(
        ..., description="Load of the 7 days before the last day of the window, against the weeks before them"
    )
    trend: TrainingLoadTrendRead = Field(
        ..., description="Trend of the long-term daily load average on the last day of the window"
    )


class ActivityTrainingLoadRead(BaseModel):
    """The training load of one activity and how it was computed.

    Attributes:
        activity_id: The activity.
        detail_locked: Whether the activity is older than the days the account sees in detail; every other field is
            then ``None`` or empty.
        load: Training load, or ``None`` when no method applies and the activity has no active time.
        intensity_factor: Intensity factor of the method, or ``None`` for heart rate, an estimated load or no load.
        method: The method that gave the load.
        threshold_metric: The threshold the load was measured against, or ``None`` for an estimated load.
        threshold_value: The value of that threshold; a detected threshold heart rate is aged to the
            activity's day, unrounded.
        threshold_source: Where that threshold came from.
        missing_thresholds: Thresholds that would give the activity a measured load, in method order.
    """

    activity_id: uuid.UUID = Field(..., description="Unique identifier of the activity")
    detail_locked: bool = Field(
        ...,
        description="Whether the activity is older than the days your account sees in activity detail, so its load is "
        "not served",
    )
    load: float | None = Field(
        default=None, description="Training load of the activity, 100 = one hour at threshold; null when it has none"
    )
    intensity_factor: float | None = Field(
        default=None,
        description=(
            "Intensity as a fraction of the threshold, 1.0 = at threshold; "
            "null for heart rate, an estimated load or no load"
        ),
    )
    method: training_load_constants.TrainingLoadMethod | None = Field(
        default=None,
        description=(
            "Method that gave the load; `rpe` (the hourly heart rate load of the athlete's perceived exertion), "
            "`usual` (the athlete's median hourly load in the sport) and `assumed` (a fixed hourly load) estimate it "
            "when no method can measure it; null when it has none"
        ),
    )
    threshold_metric: training_thresholds_constants.ThresholdMetric | None = Field(
        default=None, description="Threshold the load was measured against; null when it is estimated or has none"
    )
    threshold_value: float | None = Field(
        default=None,
        description=(
            "Value of that threshold in the metric's unit: bpm, watts, s/km or s/100 m; a detected threshold_hr is "
            "lowered for the time between the day it took effect and the activity's day, so it can have a fraction"
        ),
    )
    threshold_source: training_thresholds_constants.ThresholdSource | None = Field(
        default=None, description="Where that threshold came from"
    )
    missing_thresholds: list[training_thresholds_constants.ThresholdMetric] = Field(
        ..., description="Thresholds that would give the activity a measured load, in method order"
    )

    @field_serializer("load")
    def _round_load(self, value: float | None) -> float | None:
        """Round the load to one decimal on output.

        Args:
            value: The unrounded load, or ``None``.

        Returns:
            The load to one decimal, or ``None``.
        """
        return None if value is None else round(value, 1)

    @field_serializer("intensity_factor")
    def _round_intensity(self, value: float | None) -> float | None:
        """Round the intensity factor to two decimals on output.

        Args:
            value: The unrounded factor, or ``None``.

        Returns:
            The factor to two decimals, or ``None``.
        """
        return None if value is None else round(value, 2)


#: One page of activity training loads.
ActivityTrainingLoadPage = core_pagination.Page[ActivityTrainingLoadRead]


class TrainingLoadSettingsUpdate(BaseModel):
    """Schema for replacing a user's training load settings.

    Attributes:
        heart_rate_first_sports: The sports with another method whose load is measured by heart rate first.
    """

    heart_rate_first_sports: list[training_thresholds_constants.TrainingSport] = Field(
        ...,
        max_length=len(training_thresholds_constants.TrainingSport),
        description=(
            "Sports whose training load is measured by heart rate first, among the sports that have another method; "
            "the other methods are used when heart rate gives no load. A sport left out keeps the standard order: "
            "power, swim, pace, then heart rate"
        ),
    )

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    @field_validator("heart_rate_first_sports")
    @classmethod
    def _check_sports(
        cls, value: list[training_thresholds_constants.TrainingSport]
    ) -> list[training_thresholds_constants.TrainingSport]:
        """Refuse a sport without another method, and keep each sport once, in the order sports are declared.

        Args:
            value: The sports sent.

        Returns:
            The same sports without repeats, in a stable order.

        Raises:
            ValueError: If heart rate is the only method of a sport.
        """
        for sport in value:
            if sport not in training_load_constants.HEART_RATE_FIRST_SPORTS:
                raise ValueError(f"{sport} has no other method than heart rate")
        return [sport for sport in training_thresholds_constants.TrainingSport if sport in value]


class TrainingLoadSettingsRead(TrainingLoadSettingsUpdate):
    """Schema for reading a user's training load settings.

    Attributes:
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter, also sent as the ETag")

    model_config = ConfigDict(from_attributes=True, extra="ignore")
