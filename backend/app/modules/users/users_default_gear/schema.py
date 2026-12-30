"""User default gear Pydantic schemas."""

import uuid

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

import modules.activities.activity.constants as activity_constants


class DefaultGearAssignment(BaseModel):
    """The gear a new activity of one type gets.

    Attributes:
        activity_type: The activity type.
        gear_ids: The gear, at most one of each gear type the activity type may use, in id order.
    """

    model_config = ConfigDict(extra="forbid")

    activity_type: activity_constants.ActivityType = Field(description="The activity type")
    gear_ids: list[uuid.UUID] = Field(
        max_length=activity_constants.MAX_GEARS_PER_ACTIVITY,
        description="The gear a new activity of the type gets, at most one of each gear type it may use; an empty "
        "list in an edit removes the type's default gear",
    )


class UserDefaultGearRead(BaseModel):
    """A user's default gear settings.

    Attributes:
        id: Unique identifier for the record.
        user_id: User ID reference.
        assignments: The default gear of each activity type that has some.
        version: Optimistic-concurrency counter, also sent as the ETag.
    """

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(..., description="Unique identifier")
    user_id: uuid.UUID = Field(..., description="User ID")
    assignments: list[DefaultGearAssignment] = Field(
        default_factory=list,
        max_length=len(activity_constants.GEAR_TYPES_BY_ACTIVITY_TYPE),
        description="The default gear of each activity type that has some",
    )
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter, also sent as the ETag")


class UserDefaultGearUpdate(BaseModel):
    """An edit of the user's default gear settings.

    Each listed activity type's default gear is replaced; an activity type left out keeps its own. The record is the
    authenticated user's own, so the body names neither the record nor the user.

    Attributes:
        assignments: The new default gear of each listed activity type, each type at most once.
    """

    model_config = ConfigDict(extra="forbid")

    assignments: list[DefaultGearAssignment] = Field(
        max_length=len(activity_constants.GEAR_TYPES_BY_ACTIVITY_TYPE),
        description="The new default gear of each listed activity type, each type at most once; a type left out "
        "keeps its default gear",
    )

    @field_validator("assignments")
    @classmethod
    def _one_per_activity_type(cls, value: list[DefaultGearAssignment]) -> list[DefaultGearAssignment]:
        """Refuse an activity type listed twice.

        Args:
            value: The assignments.

        Returns:
            The assignments, unchanged.

        Raises:
            ValueError: When an activity type is listed twice.
        """
        if len({assignment.activity_type for assignment in value}) != len(value):
            raise ValueError("Each activity type is listed at most once")
        return value
