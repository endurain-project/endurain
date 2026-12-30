"""Activity lengths schemas."""

import uuid

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema


class ActivityLengthsBase(BaseModel):
    """What was recorded of one pool length: the fields a stored length and a read length share.

    Attributes:
        number: The length's place in the swim, from 1.
        lap_number: The place of its lap in the activity's laps, from 1.
        duration: Timed seconds of the length.
        strokes: Strokes of the length.
        swim_stroke: The stroke swum.
    """

    number: StrictInt = Field(
        ..., ge=1, description="The place of the length in the swim, from 1; rests are not counted"
    )
    lap_number: StrictInt | None = Field(
        default=None,
        ge=1,
        description="The place of its lap in the activity's laps, from 1; `null` when the device recorded no laps",
    )
    duration: StrictFloat | None = Field(
        default=None,
        ge=0,
        description="Duration of the length in seconds; `null` when not recorded or hidden from you with pace or speed",
    )
    strokes: StrictInt | None = Field(
        default=None,
        ge=0,
        le=activity_constants.MAX_WHOLE,
        description=(
            "Strokes the device counted; `null` when not recorded, as in a drill, or hidden from you with cadence. "
            "The SWOLF of the length is `duration` plus `strokes`"
        ),
    )
    swim_stroke: activity_schema.StoredSwimStroke | None = Field(
        default=None, description="The stroke swum; `null` when not recorded"
    )

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ActivityLengthsRead(ActivityLengthsBase):
    """A stored pool length, as the API and the owner's profile export carry it.

    Attributes:
        id: Primary key.
        activity_id: Parent activity ID.
    """

    id: uuid.UUID
    activity_id: uuid.UUID


#: One page of an activity's pool lengths. A swim's length count has no domain ceiling, so the read is paginated.
ActivityLengthsPage = activity_schema.ActivityChildPage[ActivityLengthsRead]
