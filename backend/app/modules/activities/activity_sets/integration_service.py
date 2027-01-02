"""Public persistence operations for activity workout sets."""

import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import InstanceOf, TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_sets.contracts as activity_sets_contracts
import modules.activities.activity_sets.crud as activity_sets_crud
import modules.activities.activity_sets.schema as activity_sets_schema
import modules.activities.activity_sets.service as activity_sets_service
import modules.activities.contributors as activities_contributors


def _list_sets_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_sets_schema.ActivitySetsExport]:
    """Return workout sets for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        Workout sets for activity IDs already scoped by the caller.
    """
    return activity_sets_crud.get_activities_sets(activity_ids, db)


#: The parsed sets: schemas, or the raw rows the FIT parser emits.
_PAYLOAD: TypeAdapter[list[activity_sets_contracts.ActivitySetsCreate | list[object]]] = TypeAdapter(
    list[InstanceOf[activity_sets_contracts.ActivitySetsCreate] | list[object]]
)


def _store_sets(
    sets: Sequence[activity_sets_contracts.ActivitySetsCreate | list[object]],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Store parsed workout sets for an activity.

    Args:
        sets: Sets to store.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_sets_crud.create_activity_sets(list(sets), activity_id, db)


def _parse_profile_record(record: dict[str, Any], activity_id: uuid.UUID) -> activity_sets_contracts.ActivitySetsCreate:
    """Validate one archived set record onto the restored activity.

    Args:
        record: The archived record, without its ``id``.
        activity_id: ID of the activity the set is restored onto.

    Returns:
        The validated set.
    """
    return activity_sets_contracts.ActivitySetsCreate.model_validate({**record, "activity_id": activity_id})


def ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the activity-sets ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_ingestion_contributor(
        key="sets",
        payload=_PAYLOAD,
        store=_store_sets,
        clear=activity_sets_crud.delete_activity_sets,
    )


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-sets profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_profile_contributor(
        key="sets",
        archive_path="data/activity_sets.json",
        count_key="activity_sets",
        split=True,
        export=_list_sets_for_activities,
        store=_store_sets,
        parse_record=_parse_profile_record,
    )


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_sets_schema.ActivitySetsPage:
    """Return the first page of an activity's sets for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the sets are hidden from this viewer or locked.
    """
    return activity_sets_service.list_for_activity(activity, requester_user_id, db, detail_locked=detail_locked)


def count_for_activity(activity_id: uuid.UUID, db: Session) -> int:
    """Return how many sets an activity has, whatever a viewer may see.

    For a caller deciding whether an activity holds sets at all, rather than showing them.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The number of sets.
    """
    return activity_sets_crud.count_activity_sets(activity_id, db)
