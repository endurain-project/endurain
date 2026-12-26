"""Activity workout steps schemas."""

import uuid

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
)

import modules.activities.activity.schema as activity_schema


class ActivityWorkoutStepsBase(BaseModel):
    """Fields that describe one workout step.

    Attributes:
        message_index: Workout step message index.
        duration_type: Workout step duration type, or None when the file names none.
        duration_value: Workout step duration value.
        target_type: Workout step target type.
        target_value: Workout step target value.
        intensity: Workout step intensity type.
        notes: Workout step notes.
        exercise_category: Workout step exercise
            category.
        exercise_name: Exercise name ID.
        exercise_weight: Workout step exercise weight.
        weight_display_unit: Workout step weight
            display unit.
        secondary_target_value: Workout step secondary
            target value.
    """

    message_index: StrictInt
    duration_type: StrictStr | None = None
    duration_value: StrictFloat | None = Field(
        default=None,
        description="Duration of the step, in the unit its duration_type names (seconds, meters and so on)",
    )
    target_type: StrictStr | None = None
    target_value: StrictInt | None = Field(
        default=None,
        description="Target of the step, in the unit its target_type names (beats per minute, watts and so on)",
    )
    intensity: StrictStr | None = None
    notes: StrictStr | None = None
    exercise_category: StrictInt | None = None
    exercise_name: StrictInt | None = None
    exercise_weight: StrictFloat | None = Field(default=None, description="Weight of the exercise in kilograms")
    weight_display_unit: StrictStr | None = None
    secondary_target_value: StrictStr | None = None

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )


class ActivityWorkoutStepsExport(ActivityWorkoutStepsBase):
    """A stored workout step as the owner's profile export carries it.

    Attributes:
        id: Primary key.
        activity_id: FK to activities table.
        name: Workout step name, plain text from the file.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    name: StrictStr | None = None


class ActivityWorkoutStepsRead(ActivityWorkoutStepsExport):
    """A stored workout step, as the API returns it: the stored fields and the labels of its exercise codes.

    The keys are the FIT profile's canonical names, resolved by the server; a client turns them into text.

    Attributes:
        exercise_category_key: Canonical key of ``exercise_category`` (``bench_press``), or None when the step has
            no category or the profile has no such category.
        exercise_name_key: Canonical key of ``exercise_name`` within its category (``barbell_bench_press``), or
            None when the step has no exercise or the profile has no such exercise.
    """

    exercise_category_key: StrictStr | None = None
    exercise_name_key: StrictStr | None = None


#: One page of an activity's planned workout steps. A structured workout's step
#: count has no domain ceiling, so the read is paginated.
ActivityWorkoutStepsPage = activity_schema.ActivityChildPage[ActivityWorkoutStepsRead]
