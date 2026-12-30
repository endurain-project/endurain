"""Pydantic schemas of the weekly streak and its settings."""

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationInfo, field_validator

import modules.activities.activity.constants as activity_constants
import modules.users.users_streaks.constants as streaks_constants


class UserStreakSettingsBase(BaseModel):
    """What a week needs to keep a user's streak.

    Attributes:
        enabled: Whether the user keeps a streak.
        target_unit: What the target counts, days with an activity or activities.
        min_per_week: The days or activities a week needs.
        activity_types: The activity types that count; empty when every type does.
    """

    enabled: StrictBool = Field(
        ..., description="Whether the user keeps a streak; the other settings are kept while it is off"
    )
    target_unit: streaks_constants.StreakTargetUnit = Field(
        ..., description="What the weekly target counts: days with at least one activity, or activities"
    )
    min_per_week: StrictInt = Field(
        ...,
        ge=1,
        le=max(streaks_constants.MAX_PER_WEEK.values()),
        description="Days or activities a week needs to keep the streak; at most 7 days or 21 activities",
    )
    activity_types: list[activity_constants.ActivityType] = Field(
        ...,
        max_length=len(activity_constants.ActivityType),
        description="Activity types that count towards the streak; every type counts when the list is empty",
    )

    model_config = ConfigDict(extra="forbid")


class UserStreakSettingsUpdate(UserStreakSettingsBase):
    """Schema for replacing a user's streak settings.

    Inherits all attributes from UserStreakSettingsBase.
    """

    @field_validator("min_per_week")
    @classmethod
    def _refuse_more_than_the_unit_allows(cls, value: int, info: ValidationInfo) -> int:
        """Refuse a target above the highest one of its unit.

        Args:
            value: The target sent.
            info: The fields validated so far; the unit is missing when it was refused itself.

        Returns:
            The target.

        Raises:
            ValueError: If the target is too high.
        """
        unit = info.data.get("target_unit")
        if unit is not None and value > streaks_constants.MAX_PER_WEEK[unit]:
            raise ValueError(f"Must be at most {streaks_constants.MAX_PER_WEEK[unit]} when counting {unit.value}")
        return value

    @field_validator("activity_types")
    @classmethod
    def _fold_types(cls, value: list[activity_constants.ActivityType]) -> list[activity_constants.ActivityType]:
        """Keep each type once, in the order types are stored.

        Args:
            value: The types sent.

        Returns:
            The same types without repeats, in a stable order.
        """
        return sorted(set(value), key=lambda activity_type: activity_type.stored)


class UserStreakSettingsRead(UserStreakSettingsBase):
    """Schema for reading a user's streak settings.

    Attributes:
        id: Unique identifier of the settings.
        user_id: The user the settings belong to.
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    id: uuid.UUID = Field(..., description="Unique identifier of the streak settings")
    user_id: uuid.UUID = Field(..., description="The user the settings belong to")
    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter, also sent as the ETag")


class UserStreakWeekRead(BaseModel):
    """One week of a streak's history.

    Attributes:
        start_date: First day of the week.
        count: Days with an activity, or activities, of the week, as the target counts them.
        is_met: Whether the week reached the weekly target.
    """

    start_date: date = Field(..., description="First day of the week, in the owner's calendar")
    count: StrictInt = Field(
        ..., ge=0, description="Days with an activity, or activities, of the week, as the target counts them"
    )
    is_met: StrictBool = Field(..., description="Whether the week reached the weekly target")

    model_config = ConfigDict(extra="forbid")


class UserStreakDayRead(BaseModel):
    """One day of a streak's current week.

    Attributes:
        local_date: The day.
        activity_count: The activities of the day that count towards the streak.
        activity_type: The type of the latest one, or None without any.
    """

    local_date: date = Field(..., description="The day, in the timezone of the activities that started on it")
    activity_count: StrictInt = Field(
        ...,
        ge=0,
        description="Activities of the day that count towards the streak; a multisport activity counts as one",
    )
    activity_type: activity_constants.ActivityType | None = Field(
        ..., description="Type of the latest of these activities, or null on a day without any"
    )

    model_config = ConfigDict(extra="forbid")


class UserStreakRead(BaseModel):
    """A user's weekly streak.

    Attributes:
        current_streak_weeks: Weeks in a row that reached the target, up to now.
        current_streak_start_date: First day of the current streak, or None without one.
        longest_streak_weeks: The longest run of weeks that reached the target.
        longest_streak_start_date: First day of the longest streak's first week, or None without one.
        longest_streak_end_date: First day of the longest streak's last week, or None without one.
        today: The current date of the streak's owner.
        current_week_start_date: First day of the current week.
        current_week_count: Days with an activity, or activities, of the current week, as the target counts them.
        current_week_days: The seven days of the current week, in order.
        is_current_week_met: Whether the current week reached the target.
        is_at_risk: Whether a streak is running and needs every day the current week has left.
        target_unit: What the owner's weekly target counts, days with an activity or activities.
        min_per_week: The owner's weekly target.
        recent_weeks: The latest weeks, oldest first, ending with the current one.
    """

    current_streak_weeks: StrictInt = Field(
        ...,
        ge=0,
        description="Weeks in a row that reached the weekly target; the current week counts once it reaches it",
    )
    current_streak_start_date: date | None = Field(
        ..., description="First day of the current streak's first week, or null without a streak"
    )
    longest_streak_weeks: StrictInt = Field(
        ..., ge=0, description="Weeks of the longest run that reached the weekly target"
    )
    longest_streak_start_date: date | None = Field(
        ..., description="First day of the longest streak's first week, or null without one"
    )
    longest_streak_end_date: date | None = Field(
        ..., description="First day of the longest streak's last week, or null without one"
    )
    today: date = Field(..., description="The current date in the owner's timezone")
    current_week_start_date: date = Field(..., description="First day of the current week, in the owner's calendar")
    current_week_count: StrictInt = Field(
        ..., ge=0, description="Days with an activity, or activities, of the current week, as the target counts them"
    )
    current_week_days: list[UserStreakDayRead] = Field(
        ...,
        min_length=streaks_constants.DAYS_PER_WEEK,
        max_length=streaks_constants.DAYS_PER_WEEK,
        description="The seven days of the current week, in order, and the activities of each that count",
    )
    is_current_week_met: StrictBool = Field(..., description="Whether the current week reached the weekly target")
    is_at_risk: StrictBool = Field(
        ...,
        description=(
            "Whether a streak is running and the current week needs at least one more active day or activity for every "
            "day it has left: today, unless it has an activity that counts, and the days after it"
        ),
    )
    target_unit: streaks_constants.StreakTargetUnit = Field(
        ..., description="What the weekly target counts: days with at least one activity, or activities"
    )
    min_per_week: StrictInt = Field(
        ...,
        ge=1,
        le=max(streaks_constants.MAX_PER_WEEK.values()),
        description="Days or activities a week needs to keep the streak; at most 7 days or 21 activities",
    )
    recent_weeks: list[UserStreakWeekRead] = Field(
        ...,
        max_length=streaks_constants.RECENT_WEEKS,
        description="The latest weeks, oldest first, ending with the current week",
    )

    model_config = ConfigDict(extra="forbid")
