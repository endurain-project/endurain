"""Module surface for activity workout steps: ingestion and profile contributors."""

import uuid
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_workout_steps.contracts as activity_workout_steps_contracts
import modules.activities.activity_workout_steps.crud as activity_workout_steps_crud
import modules.activities.activity_workout_steps.schema as activity_workout_steps_schema
import modules.activities.activity_workout_steps.service as activity_workout_steps_service
import modules.activities.contributors as activities_contributors


def _list_workout_steps_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_workout_steps_schema.ActivityWorkoutStepsExport]:
    """Return workout steps for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        Workout steps for activity IDs already scoped by the caller.
    """
    return activity_workout_steps_crud.get_activities_workout_steps(activity_ids, db)


#: The parsed workout steps.
_PAYLOAD: TypeAdapter[list[activity_workout_steps_contracts.ActivityWorkoutStepsCreate]] = TypeAdapter(
    list[InstanceOf[activity_workout_steps_contracts.ActivityWorkoutStepsCreate]]
)


def _store_workout_steps(
    steps: list[activity_workout_steps_contracts.ActivityWorkoutStepsCreate],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Store parsed workout steps for an activity.

    Args:
        steps: Workout steps to store.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_workout_steps_crud.create_activity_workout_steps(steps, activity_id, db)


def _parse_profile_record(
    record: dict[str, Any], _activity_id: uuid.UUID
) -> activity_workout_steps_contracts.ActivityWorkoutStepsCreate:
    """Validate one archived workout step.

    Steps are stored from a parent-less shape, so the archived ``activity_id`` is
    dropped rather than re-keyed.

    Args:
        record: The archived record, without its ``id``.
        _activity_id: ID of the restored activity (unused: the store re-keys steps).

    Returns:
        The validated step.
    """
    data = {key: value for key, value in record.items() if key != "activity_id"}
    return activity_workout_steps_contracts.ActivityWorkoutStepsCreate.model_validate(data)


def ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the workout-step ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_ingestion_contributor(
        key="workout_steps",
        payload=_PAYLOAD,
        store=_store_workout_steps,
        clear=activity_workout_steps_crud.delete_activity_workout_steps,
    )


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the workout-step profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_profile_contributor(
        key="workout_steps",
        archive_path="data/activity_workout_steps.json",
        count_key="activity_workout_steps",
        split=False,
        export=_list_workout_steps_for_activities,
        store=_store_workout_steps,
        parse_record=_parse_profile_record,
    )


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
    return activity_workout_steps_service.list_for_activity(
        activity, requester_user_id, db, detail_locked=detail_locked
    )


def count_for_activity(activity_id: uuid.UUID, db: Session) -> int:
    """Return how many workout steps an activity has, whatever a viewer may see.

    For a caller deciding whether an activity holds steps at all, rather than showing them.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The number of steps.
    """
    return activity_workout_steps_crud.count_activity_workout_steps(activity_id, db)
