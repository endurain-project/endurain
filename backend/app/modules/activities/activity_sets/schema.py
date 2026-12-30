"""Activity sets schemas."""

import uuid
from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
)

import modules.activities.activity.schema as activity_schema


class ActivitySetsBase(BaseModel):
    """Base schema for activity workout sets: the fields a stored set and a read set share.

    Attributes:
        duration: Set duration.
        repetitions: Repetitions count.
        weight: Exercise weight.
        set_type: Workout set type string.
        category: Category identifier.
        category_subtype: Category sub type.
    """

    duration: StrictFloat = Field(description="Duration of the set in seconds")
    repetitions: StrictInt | None = None
    weight: StrictFloat | None = Field(default=None, description="Weight used in the set in kilograms")
    set_type: StrictStr
    category: StrictInt | None = None
    category_subtype: StrictInt | None = None

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
    )


class ActivitySetsExport(ActivitySetsBase):
    """A stored workout set as the owner's profile export carries it.

    ``start_time`` crosses the API as a timezone-aware UTC instant, matching the
    parent activity. Clients localize it for display using that activity's
    ``timezone``; a pre-formatted wall clock would carry no offset and so could
    not be converted or round-tripped.

    Attributes:
        id: Activity set primary key.
        activity_id: Parent activity ID.
        start_time: Set start as a timezone-aware UTC instant, or None when the
            parent hides its start time from this viewer.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    start_time: datetime | None

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
    )


class ActivitySetsRead(ActivitySetsExport):
    """A stored workout set, as the API returns it: the stored fields and the labels of its exercise codes.

    The keys are the FIT profile's canonical names, resolved by the server; a client turns them into text.

    Attributes:
        category_key: Canonical key of ``category``, the FIT exercise category (``bench_press``), or None when the
            set has no category or the profile has no such category.
        category_subtype_key: Canonical key of ``category_subtype``, the exercise within that category
            (``barbell_bench_press``), or None when the set has no exercise or the profile has no such exercise.
    """

    category_key: StrictStr | None = None
    category_subtype_key: StrictStr | None = None


#: One page of an activity's workout sets. A strength session's set count has no
#: domain ceiling, so the read is paginated rather than returning the whole set.
ActivitySetsPage = activity_schema.ActivityChildPage[ActivitySetsRead]
