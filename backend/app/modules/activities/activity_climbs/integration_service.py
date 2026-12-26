"""Public persistence operations for activity climbs."""

import uuid
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_climbs.crud as activity_climbs_crud
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_climbs.service as activity_climbs_service
import modules.activities.contributors as activities_contributors


def _list_climbs_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_climbs_schema.ActivityClimbsExport]:
    """Return climbs for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        The climbs of the activities, for IDs already scoped by the caller.
    """
    return activity_climbs_crud.get_activities_climbs(activity_ids, db)


#: The parsed climbs.
_PAYLOAD: TypeAdapter[list[activity_climbs_contracts.ActivityClimbsCreate]] = TypeAdapter(
    list[InstanceOf[activity_climbs_contracts.ActivityClimbsCreate]]
)


def _store_climbs(
    climbs: list[activity_climbs_contracts.ActivityClimbsCreate], activity_id: uuid.UUID, db: Session
) -> None:
    """Store the climbs of an activity.

    Args:
        climbs: The climbs to store.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_climbs_crud.create_activity_climbs(climbs, activity_id, db)


def _parse_profile_record(
    record: dict[str, Any], activity_id: uuid.UUID
) -> activity_climbs_contracts.ActivityClimbsCreate:
    """Validate one archived climb.

    Args:
        record: The archived record, without its ``id``.
        activity_id: ID of the restored activity, which the store takes.

    Returns:
        The validated climb.
    """
    return activity_climbs_contracts.ActivityClimbsCreate.model_validate(
        {field: value for field, value in record.items() if field != "activity_id"}
    )


def ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the activity-climbs ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_ingestion_contributor(
        key="climbs",
        payload=_PAYLOAD,
        store=_store_climbs,
        clear=activity_climbs_crud.delete_activity_climbs,
    )


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-climbs profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_profile_contributor(
        key="climbs",
        archive_path="data/activity_climbs.json",
        count_key="activity_climbs",
        split=False,
        export=_list_climbs_for_activities,
        store=_store_climbs,
        parse_record=_parse_profile_record,
    )


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_climbs_schema.ActivityClimbsPage:
    """Return the first page of an activity's climbs for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the climbs are hidden from this viewer or locked.
    """
    return activity_climbs_service.list_for_activity(activity, requester_user_id, db, detail_locked=detail_locked)
