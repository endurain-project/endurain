"""Public persistence operations for activity lengths."""

import uuid
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_lengths.crud as activity_lengths_crud
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_lengths.service as activity_lengths_service
import modules.activities.contributors as activities_contributors


def _list_lengths_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_lengths_schema.ActivityLengthsRead]:
    """Return lengths for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        The lengths of the activities, for IDs already scoped by the caller.
    """
    return activity_lengths_crud.get_activities_lengths(activity_ids, db)


#: The parsed lengths.
_PAYLOAD: TypeAdapter[list[activity_lengths_contracts.ActivityLengthsCreate]] = TypeAdapter(
    list[InstanceOf[activity_lengths_contracts.ActivityLengthsCreate]]
)


def _store_lengths(
    lengths: list[activity_lengths_contracts.ActivityLengthsCreate], activity_id: uuid.UUID, db: Session
) -> None:
    """Store the lengths of an activity.

    Args:
        lengths: The lengths to store.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_lengths_crud.create_activity_lengths(lengths, activity_id, db)


def _parse_profile_record(
    record: dict[str, Any], activity_id: uuid.UUID
) -> activity_lengths_contracts.ActivityLengthsCreate:
    """Validate one archived length.

    Args:
        record: The archived record, without its ``id``.
        activity_id: ID of the restored activity, which the store takes.

    Returns:
        The validated length.
    """
    return activity_lengths_contracts.ActivityLengthsCreate.model_validate(
        {field: value for field, value in record.items() if field != "activity_id"}
    )


def ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the activity-lengths ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_ingestion_contributor(
        key="lengths",
        payload=_PAYLOAD,
        store=_store_lengths,
        clear=activity_lengths_crud.delete_activity_lengths,
    )


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-lengths profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_profile_contributor(
        key="lengths",
        archive_path="data/activity_lengths.json",
        count_key="activity_lengths",
        split=True,
        export=_list_lengths_for_activities,
        store=_store_lengths,
        parse_record=_parse_profile_record,
    )


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_lengths_schema.ActivityLengthsPage:
    """Return the first page of an activity's lengths for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the lengths are hidden from this viewer or locked.
    """
    return activity_lengths_service.list_for_activity(activity, requester_user_id, db, detail_locked=detail_locked)
