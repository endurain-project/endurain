"""Pydantic schemas of the weekly streak and its settings."""

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

import modules.activities.activity.constants as activity_constants
import modules.users.users_streaks.constants as streaks_constants


class UserStreakSettingsBase(BaseModel):
    """What a week needs to keep a user's streak.

    Attributes:
        min_active_days_per_week: The days a week that need an activity.
        activity_types: The activity types that count; empty when every type does.
    """

    min_active_days_per_week: StrictInt = Field(
        ...,
        ge=1,
        le=streaks_constants.DAYS_PER_WEEK,
        description="Days a week that need at least one activity to keep the streak",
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
        active_day_count: Days of the week with an activity that counts.
        is_met: Whether the week reached the weekly target.
    """

    start_date: date = Field(..., description="First day of the week, in the owner's calendar")
    active_day_count: StrictInt = Field(
        ..., ge=0, le=streaks_constants.DAYS_PER_WEEK, description="Days of the week with an activity that counts"
    )
    is_met: StrictBool = Field(..., description="Whether the week reached the weekly target")

    model_config = ConfigDict(extra="forbid")


class UserStreakRead(BaseModel):
    """A user's weekly streak.

    Attributes:
        current_streak_weeks: Weeks in a row that reached the target, up to now.
        current_streak_start_date: First day of the current streak, or None without one.
        longest_streak_weeks: The longest run of weeks that reached the target.
        longest_streak_start_date: First day of the longest streak's first week, or None without one.
        longest_streak_end_date: First day of the longest streak's last week, or None without one.
        current_week_start_date: First day of the current week.
        current_week_active_day_count: Days of the current week with an activity that counts.
        is_current_week_met: Whether the current week reached the target.
        is_at_risk: Whether a streak is running and the current week has not reached the target.
        min_active_days_per_week: The owner's weekly target.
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
    current_week_start_date: date = Field(..., description="First day of the current week, in the owner's calendar")
    current_week_active_day_count: StrictInt = Field(
        ...,
        ge=0,
        le=streaks_constants.DAYS_PER_WEEK,
        description="Days of the current week with an activity that counts",
    )
    is_current_week_met: StrictBool = Field(..., description="Whether the current week reached the weekly target")
    is_at_risk: StrictBool = Field(
        ..., description="Whether a streak is running and the current week has not reached the weekly target"
    )
    min_active_days_per_week: StrictInt = Field(
        ...,
        ge=1,
        le=streaks_constants.DAYS_PER_WEEK,
        description="Days a week that need at least one activity to keep the streak",
    )
    recent_weeks: list[UserStreakWeekRead] = Field(
        ...,
        max_length=streaks_constants.RECENT_WEEKS,
        description="The latest weeks, oldest first, ending with the current week",
    )

    model_config = ConfigDict(extra="forbid")
