"""Contributor surface for activity laps."""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_laps.crud as activity_laps_crud
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_laps.service as activity_laps_service
import modules.activities.contributors as activities_contributors


def _list_laps_for_activities(
    activity_ids: list[uuid.UUID],
    db: Session,
) -> list[activity_laps_schema.ActivityLapsRead]:
    """Return laps for activity IDs already scoped by the caller.

    Args:
        activity_ids: IDs of the activities to read.
        db: Database session.

    Returns:
        Laps for activity IDs already scoped by the caller.
    """
    return activity_laps_crud.get_activities_laps(activity_ids, db)


#: The parsed laps: one row of lap fields per lap, in recorded order.
_PAYLOAD: TypeAdapter[list[dict[str, object]]] = TypeAdapter(list[dict[str, object]])


def _store_laps(
    laps: list[dict[str, object]],
    activity_id: uuid.UUID,
    db: Session,
) -> None:
    """Store parsed laps for an activity.

    Args:
        laps: Laps to store.
        activity_id: ID of the parent activity.
        db: Database session.
    """
    activity_laps_crud.create_activity_laps(laps, activity_id, db)


def _parse_profile_record(record: dict[str, Any], _activity_id: uuid.UUID) -> dict[str, object]:
    """Validate one archived lap record.

    Laps are stored from plain dicts and carry no parent id of their own, so the
    archived ``activity_id`` is dropped rather than re-keyed.

    Args:
        record: The archived record, without its ``id``.
        _activity_id: ID of the restored activity (unused: the store re-keys laps).

    Returns:
        The validated lap as a dict.
    """
    data = {key: value for key, value in record.items() if key != "activity_id"}
    return activity_laps_schema.ActivityLapsCreate.model_validate(data).model_dump()


def ingestion_contributor() -> activities_contributors.ActivityIngestionContributor:
    """Return the activity-laps ingestion contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_ingestion_contributor(
        key="laps",
        payload=_PAYLOAD,
        store=_store_laps,
        clear=activity_laps_crud.delete_activity_laps,
    )


def stage_replace_laps(activity_id: uuid.UUID, laps: Sequence[Mapping[str, object]], db: Session) -> None:
    """Stage a new set of laps in place of an activity's own; the caller commits.

    A caller that recomputed what an activity did has the laps that go with it: the ones the recording wrote describe
    stretches the caller no longer counts, and no lap of them can be edited into a different activity. They are dropped
    and the new rows written in one go, so an activity is never without the laps that match its totals.

    Args:
        activity_id: The activity whose laps are being replaced.
        laps: The rows to store, in the order they are to be read back.
        db: Database session.
    """
    activity_laps_crud.delete_activity_laps(activity_id, db)
    activity_laps_crud.create_activity_laps(laps, activity_id, db)


def profile_contributor() -> activities_contributors.ProfileActivityContributor:
    """Return the activity-laps profile contribution.

    Returns:
        The contributor.
    """
    return activities_contributors.child_profile_contributor(
        key="laps",
        archive_path="data/activity_laps.json",
        count_key="activity_laps",
        split=True,
        export=_list_laps_for_activities,
        store=_store_laps,
        parse_record=_parse_profile_record,
    )


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_laps_schema.ActivityLapsPage:
    """Return the first page of an activity's laps for a viewer who may already see the activity.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the laps are hidden from this viewer or locked.
    """
    return activity_laps_service.list_for_activity(activity, requester_user_id, db, detail_locked=detail_locked)


def list_laps(activity_id: uuid.UUID, db: Session) -> list[activity_laps_schema.ActivityLapsRead]:
    """Return every lap of an activity, for a caller that has already decided the requester owns it.

    Args:
        activity_id: ID of the activity.
        db: Database session.

    Returns:
        The laps in recorded order, empty when the activity has none.
    """
    return activity_laps_crud.get_activity_laps(activity_id, db, num_records=None)
