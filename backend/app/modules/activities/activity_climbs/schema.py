"""Activity climbs schemas."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_climbs.constants as activity_climbs_constants


class ActivityClimbsBase(BaseModel):
    """What was recorded of one climb: the fields a stored climb and a read climb share.

    Attributes:
        duration: Timed seconds of the climb.
        grade_scale: The scale the grade is on.
        completed: Whether the climb was completed.
        sent: Whether the climb was sent.
        falls: Falls during the climb.
    """

    duration: StrictFloat | None = Field(default=None, description="Duration of the climb in seconds")
    grade_scale: (
        Annotated[
            activity_climbs_constants.ClimbGradeScale,
            BeforeValidator(activity_climbs_constants.ClimbGradeScale.accept_stored),
        ]
        | None
    ) = Field(default=None, description="The scale the grade is on; `null` when the climb is not graded")
    completed: StrictBool | None = Field(
        default=None, description="Whether the climb was completed; `null` when the device did not record it"
    )
    sent: StrictBool | None = Field(
        default=None, description="Whether the device marked the climb as sent; `null` when it did not record it"
    )
    falls: StrictInt | None = Field(default=None, description="Falls during the climb")

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ActivityClimbsExport(ActivityClimbsBase):
    """A stored climb as the owner's profile export carries it.

    Attributes:
        id: Primary key.
        activity_id: Parent activity ID.
        start_time: Climb start as a timezone-aware UTC instant.
        grade_code: The FIT code of the grade within its scale.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    start_time: datetime
    grade_code: StrictInt | None = Field(default=None, description="The FIT code of the grade within its scale")


class ActivityClimbsRead(ActivityClimbsBase):
    """A stored climb, as the API returns it, with its grade as climbers write it.

    Attributes:
        id: Primary key.
        activity_id: Parent activity ID.
        start_time: Climb start as a timezone-aware UTC instant, or None when the parent hides its start time from
            this viewer.
        grade: The grade, as climbers write it.
        grade_rank: The place of the grade within its scale, easiest first.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    start_time: datetime | None = Field(
        ..., description="When the climb started; `null` when the activity hides its start time from you"
    )
    grade: StrictStr | None = Field(
        default=None,
        description="The grade as climbers write it, such as `V5` or `6a+`; `null` when the climb is not graded",
    )
    grade_rank: StrictInt | None = Field(
        default=None,
        description=(
            "The place of the grade within its scale, higher for a harder grade, to order climbs graded on the same "
            "`grade_scale`; it says nothing across scales"
        ),
    )


#: One page of an activity's climbs. A session's climb count has no domain ceiling, so the read is paginated.
ActivityClimbsPage = activity_schema.ActivityChildPage[ActivityClimbsRead]
