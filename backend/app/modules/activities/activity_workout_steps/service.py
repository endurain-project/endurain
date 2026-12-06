"""Application-layer orchestration for activity workout steps.

Declares *what* an activity's workout steps are — the parent flag that hides them
and the two CRUD calls that read them — and delegates *how* the paged read runs
to the shared :mod:`modules.activities.activity.child_collection_service` seam, which
owns the access gate and the rule that a refusal and an empty collection answer
alike.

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
) -> activity_workout_steps_schema.ActivityWorkoutStepsPage:
    """Return the first page of an activity's workout steps for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.

    Returns:
        The page envelope, empty when the workout steps are hidden from this viewer.
    """
    return _COLLECTION.list_for_activity(
        activity,
        requester_user_id,
        db,
        page_number=1,
        num_records=core_pagination.DEFAULT_CHILD_NUM_RECORDS,
    )
