"""Records and best efforts, as the API returns them."""

from datetime import datetime

from pydantic import BaseModel, Field

import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema


class BestEffortRead(activity_schema.RecordEffortFields):
    """One activity's effort for a record.

    Attributes:
        activity_start_at: When the activity started, or ``None`` when its owner hides that from this viewer.
        timezone: The IANA zone the activity was recorded in, or ``None`` when unknown or its owner hides the location.
    """

    activity_start_at: datetime | None = Field(
        ..., description="When the activity started; `null` when it hides its start time from you"
    )
    timezone: str | None = Field(
        ...,
        description=(
            "IANA timezone the activity was recorded in, to show its date in; `null` when unknown or when it hides its "
            "location from you"
        ),
    )


class ActivityBestEffortRead(BestEffortRead):
    """A best effort on the page of the activity that holds it.

    Attributes:
        start_offset_seconds: Where in the activity the effort starts.
        end_offset_seconds: Where in the activity it ends.
        rank_when_set: Its place among the efforts up to then that the viewer may see, when it is three or better.
    """

    start_offset_seconds: float | None = Field(
        default=None, description="Where the effort starts, in seconds from the start of the activity"
    )
    end_offset_seconds: float | None = Field(
        default=None, description="Where the effort ends, in seconds from the start of the activity"
    )
    rank_when_set: int | None = Field(
        default=None,
        description=(
            "The place, 1 to 3, the effort took among the ones for the record you may see from this activity and the "
            "ones that started before it; `null` for a place after third, on a hidden activity and, for anyone but "
            "the owner, when the activity hides its start time or what the record measures"
        ),
    )


#: One page of an activity's best efforts.
ActivityBestEffortsPage = activity_schema.ActivityChildPage[ActivityBestEffortRead]


class RecordRead(BaseModel):
    """One record and the efforts that hold its places.

    Attributes:
        record_type: The record.
        efforts: At most three efforts, best first.
    """

    record_type: activity_constants.RecordType = Field(..., description="The record")
    efforts: list[BestEffortRead] = Field(..., description="At most three efforts, best first")


class UserRecordsRead(BaseModel):
    """The records of one sport.

    Attributes:
        records: Every record of the sport, in catalogue order.
    """

    records: list[RecordRead] = Field(..., description="Every record of the sport, always in the same order")


class BestEffortHistoryPage(core_pagination.CursorPage[BestEffortRead]):
    """A keyset slice of the efforts of one record, newest activity first.

    Attributes:
        detail_days: How many days back the account sees detail, for its owner; ``None`` without a limit.
    """

    detail_days: int | None = Field(
        ...,
        description=(
            "How many days back your account sees activity detail, on your own history; `null` without a limit and "
            "for anyone else"
        ),
    )
