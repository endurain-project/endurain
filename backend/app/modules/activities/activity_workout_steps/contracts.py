"""Inter-module shapes for activity workout steps."""

from pydantic import Field, StrictStr

import modules.activities.activity_workout_steps.schema as activity_workout_steps_schema


class ActivityWorkoutStepsCreate(activity_workout_steps_schema.ActivityWorkoutStepsBase):
    """A parsed or archived workout step to persist; the parent id is passed to the store.

    Attributes:
        name: Workout step name, plain text from the file, at most 250 characters.
    """

    name: StrictStr | None = Field(default=None, max_length=250)
