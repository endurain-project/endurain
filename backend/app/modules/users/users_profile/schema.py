"""Pydantic response shapes for the profile import and export."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import core.job_status as core_job_status
import modules.activities.activity.schema as activity_schema
import modules.users.users.schema as users_schema
import modules.users.users_profile.constants as profile_constants
import modules.users.users_streaks.schema as users_streaks_schema


class UserProfileOverviewRead(BaseModel):
    """Public profile and summary metrics displayed on a user's profile page.

    Attributes:
        user: The profile's public user projection.
        week_stats: Visible per-sport activity totals for the current week.
        month_stats: Visible per-sport activity totals for the current month.
        month_activity_count: Visible activity count for the current month.
        followers_count: Accepted followers, or None when the viewer cannot see the network.
        following_count: Accepted followees, or None when the viewer cannot see the network.
        streak: The weekly streak, or None when the owner keeps none or does not share it with the viewer.
    """

    user: users_schema.UserPublicRead
    week_stats: activity_schema.ActivityStatsRead
    month_stats: activity_schema.ActivityStatsRead
    month_activity_count: int = Field(..., ge=0)
    followers_count: int | None = Field(default=None, ge=0)
    following_count: int | None = Field(default=None, ge=0)
    streak: users_streaks_schema.UserStreakRead | None = Field(
        default=None,
        description=(
            "The weekly streak over the activities the viewer may see; null when the owner keeps none or does not "
            "share it"
        ),
    )

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class AccountLimitsRead(BaseModel):
    """The limits that apply to the authenticated user.

    Attributes:
        activity_detail_days: Days back the detail of the user's activities is served, or None for no limit.
        health_detail_days: Days back the user's health data is served, or None for no limit.
        media_quota_bytes: Bytes the user's activity media may take, or None for no limit.
        media_used_bytes: Bytes the user's activity media takes now.
        bulk_import_allowed: Whether the user may import history in bulk.
    """

    activity_detail_days: int | None = Field(
        ..., description="Days back the detail of the user's activities is served; null for no limit"
    )
    health_detail_days: int | None = Field(
        ..., description="Days back the user's health data is served; null for no limit"
    )
    media_quota_bytes: int | None = Field(
        ..., description="Bytes the user's activity media may take; null for no limit"
    )
    media_used_bytes: int = Field(..., description="Bytes the user's activity media takes now")
    bulk_import_allowed: bool = Field(..., description="Whether the user may import history in bulk")

    model_config = ConfigDict(extra="forbid")


class ProfileImportStatus(core_job_status.JobStatus):
    """Where the authenticated user's profile import is.

    Attributes:
        error_code: Why the import failed; set only when it failed.
        imported: How many items of each kind were imported; set only when it succeeded.
    """

    kind: Literal["profile_import"]
    error_code: profile_constants.ImportFailure | None = Field(default=None, description="Reason the import failed")
    imported: dict[str, int] | None = Field(default=None, description="Items imported per kind, once it succeeded")


class ProfileExportStatus(core_job_status.JobStatus):
    """Where the authenticated user's profile export is.

    Attributes:
        error_code: Why the export failed; set only when it failed.
        size_bytes: Size of the archive; set only when it succeeded and can be downloaded.
        expires_at: When the download stops working; set only when it succeeded and can be downloaded.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["profile_export"]
    error_code: profile_constants.ExportFailure | None = Field(default=None, description="Reason the export failed")
    size_bytes: int | None = Field(default=None, description="Archive size in bytes, once it succeeded")
    expires_at: datetime | None = Field(
        default=None, description="Instant after which the download stops working, once it succeeded"
    )
