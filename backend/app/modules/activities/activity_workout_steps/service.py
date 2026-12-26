"""Application-layer orchestration for activity workout steps.

Declares *what* an activity's workout steps are — the parent flag that hides them,
the two CRUD calls that read them and the values the parent's other flags hide — and
delegates *how* the paged read runs to the shared
:mod:`modules.activities.activity.child_collection_service` seam, which owns the
access gate and the rule that a refusal and an empty collection answer alike.

Reads are paginated: a structured workout's step count has no domain ceiling,
so an unpaged read would put no bound on the work or the payload one request
could ask for.
"""

import uuid

from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_workout_steps.crud as activity_workout_steps_crud
import modules.activities.activity_workout_steps.schema as activity_workout_steps_schema
import modules.activities.contributor_registry as activities_contributor_registry

_HEART_RATE = ("hide_hr",)
_POWER = ("hide_power",)
_CADENCE = ("hide_cadence",)
_CALORIES = ("hide_calories",)
#: Speed answers to both flags because pace is its inverse: the one left visible would give the hidden one away.
_SPEED = ("hide_speed", "hide_pace")

#: The parent ``hide_*`` flags that each withhold ``target_value`` from a non-owner, by the ``target_type`` that says
#: what it measures. A type missing here measures nothing a flag covers.
_TARGET_HIDE_FLAGS: dict[str, tuple[str, ...]] = {
    "heart_rate": _HEART_RATE,
    "heart_rate_lap": _HEART_RATE,
    "power": _POWER,
    "power_3s": _POWER,
    "power_10s": _POWER,
    "power_30s": _POWER,
    "power_lap": _POWER,
    "cadence": _CADENCE,
    "speed": _SPEED,
    "speed_lap": _SPEED,
}

#: The same flags for ``duration_value``, by the ``duration_type`` of a step that ends on a metric.
_DURATION_HIDE_FLAGS: dict[str, tuple[str, ...]] = {
    "hr_less_than": _HEART_RATE,
    "hr_greater_than": _HEART_RATE,
    "power_less_than": _POWER,
    "power_greater_than": _POWER,
    "power_3s_less_than": _POWER,
    "power_3s_greater_than": _POWER,
    "power_10s_less_than": _POWER,
    "power_10s_greater_than": _POWER,
    "power_30s_less_than": _POWER,
    "power_30s_greater_than": _POWER,
    "power_lap_less_than": _POWER,
    "power_lap_greater_than": _POWER,
    "calories": _CALORIES,
}

#: The same flags for the ``target_value`` of a step that repeats earlier ones until a metric is reached: FIT puts the
#: threshold there, names the metric in ``duration_type`` and uses ``duration_value`` for the step to go back to.
_REPEAT_HIDE_FLAGS: dict[str, tuple[str, ...]] = {
    "repeat_until_hr_less_than": _HEART_RATE,
    "repeat_until_hr_greater_than": _HEART_RATE,
    "repeat_until_power_less_than": _POWER,
    "repeat_until_power_greater_than": _POWER,
    "repeat_until_power_last_lap_less_than": _POWER,
    "repeat_until_max_power_last_lap_less_than": _POWER,
    "repeat_until_calories": _CALORIES,
}


def _fields_by_hide_flag(
    step: activity_workout_steps_schema.ActivityWorkoutStepsRead,
) -> dict[str, tuple[str, ...]]:
    """Return the fields of a step each parent ``hide_*`` flag withholds from a non-owner.

    Args:
        step: The workout step.

    Returns:
        The fields to clear for each flag; empty when the step measures nothing a flag covers.
    """
    target_type = step.target_type or ""
    duration_type = step.duration_type or ""
    target_flags = {*_TARGET_HIDE_FLAGS.get(target_type, ()), *_REPEAT_HIDE_FLAGS.get(duration_type, ())}
    duration_flags = _DURATION_HIDE_FLAGS.get(duration_type, ())
    flags_by_field = {"target_value": target_flags, "duration_value": duration_flags}
    return {
        flag: tuple(name for name, flags in flags_by_field.items() if flag in flags)
        for flag in {*target_flags, *duration_flags}
    }


def _fetch_labelled(
    activity_id: uuid.UUID, db: Session, *, page_number: int, num_records: int
) -> list[activity_workout_steps_schema.ActivityWorkoutStepsRead]:
    """Read one page of an activity's steps, each with the canonical keys of its exercise codes.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of steps.
    """
    return [
        step.model_copy(
            update={
                "exercise_category_key": activities_contributor_registry.resolve_exercise_category_key(
                    step.exercise_category
                ),
                "exercise_name_key": activities_contributor_registry.resolve_exercise_key(
                    step.exercise_category, step.exercise_name
                ),
            }
        )
        for step in activity_workout_steps_crud.get_activity_workout_steps(
            activity_id, db, page_number=page_number, num_records=num_records
        )
    ]


_COLLECTION: activity_integration.ChildCollection[
    activity_workout_steps_schema.ActivityWorkoutStepsRead, activity_workout_steps_schema.ActivityWorkoutStepsPage
] = activity_integration.ChildCollection(
    name="workout steps",
    hide_attr="hide_workout_sets_steps",
    fetch=_fetch_labelled,
    count=activity_workout_steps_crud.count_activity_workout_steps,
    build=activity_workout_steps_schema.ActivityWorkoutStepsPage.build,
    row_fields_by_hide_flag=_fields_by_hide_flag,
)


def list_activity_workout_steps(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_workout_steps_schema.ActivityWorkoutStepsPage:
    """Return one page of activity workout steps for an authenticated caller.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its steps from the caller or has none.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller, indistinguishable on
            purpose so the endpoint cannot be used to probe which activities exist.
    """
    return _COLLECTION.list_for_requester(
        activity_id,
        requester_user_id,
        db,
        page_number=page_number,
        num_records=num_records,
    )


def list_public_activity_workout_steps(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_workout_steps_schema.ActivityWorkoutStepsPage:
    """Return one page of a publicly shared activity's steps for an anonymous caller.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its steps or has none.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable, indistinguishable on
            purpose since the route is unauthenticated.
    """
    return _COLLECTION.list_public(activity_id, db, page_number=page_number, num_records=num_records)


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_workout_steps_schema.ActivityWorkoutStepsPage:
    """Return the first page of an activity's workout steps for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the workout steps are hidden from this viewer or locked.
    """
    return _COLLECTION.list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=detail_locked,
        page_number=1,
        num_records=core_pagination.DEFAULT_CHILD_NUM_RECORDS,
    )
