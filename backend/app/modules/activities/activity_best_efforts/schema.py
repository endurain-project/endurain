"""Records and best efforts, as the API returns them."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

import core.pagination as core_pagination
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.constants as activity_best_efforts_constants


class BestEffortRead(BaseModel):
    """One activity's effort for a record. Only the fields that the record measures are set.

    Attributes:
        record_type: The record.
        activity_id: The activity the effort is from.
        activity_start_at: When the activity started, or ``None`` when its owner hides that from this viewer.
        timezone: The IANA zone the activity was recorded in, or ``None`` when unknown or its owner hides the location.
        elapsed_seconds: The time over the distance of a fastest-distance record.
        distance_meters: The distance of a fastest-distance record, or that of the longest-distance one.
        average_power_watts: The mean power of a power record.
        duration_seconds: The window of a power record.
        elevation_gain_meters: The elevation gain of the most-elevation record.
    """

    record_type: activity_best_efforts_constants.RecordType = Field(..., description="The record")
    activity_id: uuid.UUID = Field(..., description="The activity the effort is from")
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
    elapsed_seconds: float | None = Field(
        default=None,
        description="Elapsed time over the distance in seconds, pauses included, for a fastest distance",
    )
    distance_meters: float | None = Field(
        default=None, description="Distance in meters, for a fastest distance and a longest distance"
    )
    average_power_watts: float | None = Field(default=None, description="Mean power in watts, for a best power")
    duration_seconds: int | None = Field(default=None, description="Length of the window in seconds, for a best power")
    elevation_gain_meters: int | None = Field(default=None, description="Elevation gain in meters, for the most")


class ActivityBestEffortRead(BestEffortRead):
    """A best effort on the page of the activity that holds it.

    Attributes:
        start_offset_seconds: Where in the activity the effort starts.
        end_offset_seconds: Where in the activity it ends.
        rank_when_set: Its place among the owner's efforts up to then, for the owner and a place of three or better.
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
            "The place, 1 to 3, the effort took among your efforts for the record from this activity and the ones "
            "that started before it; `null` for a place after third, on a hidden activity and for anyone but the owner"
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

    record_type: activity_best_efforts_constants.RecordType = Field(..., description="The record")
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
