"""Application-layer orchestration for activity lengths.

Declares *what* an activity's lengths are and delegates *how* the paged read runs to the shared
:mod:`modules.activities.activity.child_collection_service` seam, which owns the access gate, the owner's detail window
and the rule that a refusal and an empty collection answer alike.
"""

import uuid

from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_lengths.crud as activity_lengths_crud
import modules.activities.activity_lengths.schema as activity_lengths_schema

#: The time of a length, which gives its speed and pace as every length is as long as the pool.
_DURATION = ("duration",)

#: The length fields each parent ``hide_*`` flag withholds from a non-owner, matching what the flag clears on the
#: activity itself and its laps.
_FIELDS_BY_HIDE_FLAG: dict[str, tuple[str, ...]] = {
    "hide_cadence": ("strokes",),
    "hide_speed": _DURATION,
    "hide_pace": _DURATION,
}


_COLLECTION: activity_integration.ChildCollection[
    activity_lengths_schema.ActivityLengthsRead, activity_lengths_schema.ActivityLengthsPage
] = activity_integration.ChildCollection(
    name="lengths",
    hide_attr="hide_laps",
    fetch=activity_lengths_crud.get_activity_lengths,
    count=activity_lengths_crud.count_activity_lengths,
    build=activity_lengths_schema.ActivityLengthsPage.build,
    fields_by_hide_flag=_FIELDS_BY_HIDE_FLAG,
)


def list_activity_lengths(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_lengths_schema.ActivityLengthsPage:
    """Return one page of an activity's lengths for an authenticated caller.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its lengths from the caller or has none.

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


def list_public_activity_lengths(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_lengths_schema.ActivityLengthsPage:
    """Return one page of a publicly shared activity's lengths for an anonymous caller.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its lengths or has none.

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
    return _COLLECTION.list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=detail_locked,
        page_number=1,
        num_records=core_pagination.DEFAULT_CHILD_NUM_RECORDS,
    )
