"""The status of a health sync."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

import core.job_status as core_job_status


class HealthSyncStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued health sync is. `error_code` is `too_many_requests` when it kept meeting the provider's limit.

    Attributes:
        kind: Always ``health_sync``.
        provider: The provider the data is read from.
        recent: Whether it is the scheduled pull of the recent days.
        retry_after: When a sync waiting for the provider's rate limit runs again.
        start_date: First day a range sync fetches.
        end_date: Last day a range sync fetches, inclusive.
    """

    kind: Literal["health_sync"]
    provider: str = Field(..., description="Provider the data is read from, such as `garmin`")
    recent: bool = Field(default=False, description="Whether this is the scheduled pull of the last days")
    retry_after: datetime | None = Field(
        default=None, description="When a sync waiting for the provider's rate limit runs again"
    )
    start_date: date | None = Field(
        default=None, description="First day a range sync fetches; null for the scheduled pull"
    )
    end_date: date | None = Field(
        default=None, description="Last day a range sync fetches, inclusive; null for the scheduled pull"
    )
