"""Application-layer orchestration for activity climbs.

Declares *what* an activity's climbs are and delegates *how* the paged read runs to the shared
:mod:`modules.activities.activity.child_collection_service` seam, which owns the access gate, the owner's detail window
and the rule that a refusal and an empty collection answer alike.
"""

import uuid

from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_climbs.crud as activity_climbs_crud
import modules.activities.activity_climbs.schema as activity_climbs_schema

#: The climb fields each parent ``hide_*`` flag withholds from a non-owner, matching what the flag
#: clears on the activity itself. A climb carries its own start instant, which places the activity in
#: time as precisely as the activity's own start, so serving it whole would undo ``hide_start_time``.
_FIELDS_BY_HIDE_FLAG: dict[str, tuple[str, ...]] = {
    "hide_start_time": ("start_time",),
}


_COLLECTION: activity_integration.ChildCollection[
    activity_climbs_schema.ActivityClimbsRead, activity_climbs_schema.ActivityClimbsPage
] = activity_integration.ChildCollection(
    name="climbs",
    hide_attr="hide_workout_sets_steps",
    fetch=activity_climbs_crud.get_activity_climbs,
    count=activity_climbs_crud.count_activity_climbs,
    build=activity_climbs_schema.ActivityClimbsPage.build,
    fields_by_hide_flag=_FIELDS_BY_HIDE_FLAG,
)


def list_activity_climbs(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_climbs_schema.ActivityClimbsPage:
    """Return one page of an activity's climbs for an authenticated caller.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its climbs from the caller or has none.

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


def list_public_activity_climbs(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_climbs_schema.ActivityClimbsPage:
    """Return one page of a publicly shared activity's climbs for an anonymous caller.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its climbs or has none.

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
    return _COLLECTION.list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=detail_locked,
        page_number=1,
        num_records=core_pagination.DEFAULT_CHILD_NUM_RECORDS,
    )
