"""Package-owned internal data shapes for activity climbs."""

from datetime import datetime

from pydantic import Field, StrictInt

import modules.activities.activity_climbs.schema as activity_climbs_schema


class ActivityClimbsCreate(activity_climbs_schema.ActivityClimbsBase):
    """A parsed or archived climb to persist; the parent id is passed to the store.

    Attributes:
        start_time: When the climb started, timezone-aware.
        grade_code: The FIT code of the grade within its scale.
    """

    start_time: datetime
    grade_code: StrictInt | None = Field(default=None, ge=0, le=2**15 - 1)
