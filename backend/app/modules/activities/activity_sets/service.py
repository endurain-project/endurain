"""Application-layer orchestration for activity workout sets.

Declares *what* an activity's sets are — the parent flag that hides them, the
two CRUD calls that read them and the fields the parent's other flags hide — and delegates *how* the paged read runs to
the
shared :mod:`modules.activities.activity.child_collection_service` seam, which owns the
access gate and the rule that a refusal and an empty collection answer alike.

Reads are paginated: a strength session's set count has no domain ceiling, so an
unpaged read would put no bound on the work or the payload one request could ask
for.
"""

import uuid

from sqlalchemy.orm import Session

import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_sets.crud as activity_sets_crud
import modules.activities.activity_sets.schema as activity_sets_schema
import modules.activities.contributor_registry as activities_contributor_registry

#: The set fields each parent ``hide_*`` flag withholds from a non-owner, matching what the flag
#: clears on the activity itself. A set carries its own start instant, which places the activity in
#: time as precisely as the activity's own start, so serving it whole would undo ``hide_start_time``.
_FIELDS_BY_HIDE_FLAG: dict[str, tuple[str, ...]] = {
    "hide_start_time": ("start_time",),
}


def _fetch_labelled(
    activity_id: uuid.UUID, db: Session, *, page_number: int, num_records: int
) -> list[activity_sets_schema.ActivitySetsRead]:
    """Read one page of an activity's sets, each with the canonical keys of its exercise codes.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of sets.
    """
    return [
        workout_set.model_copy(
            update={
                "category_key": activities_contributor_registry.resolve_exercise_category_key(workout_set.category),
                "category_subtype_key": activities_contributor_registry.resolve_exercise_key(
                    workout_set.category, workout_set.category_subtype
                ),
            }
        )
        for workout_set in activity_sets_crud.get_activity_sets(
            activity_id, db, page_number=page_number, num_records=num_records
        )
    ]


_COLLECTION: activity_integration.ChildCollection[
    activity_sets_schema.ActivitySetsRead, activity_sets_schema.ActivitySetsPage
] = activity_integration.ChildCollection(
    name="workout sets",
    hide_attr="hide_workout_sets_steps",
    fetch=_fetch_labelled,
    count=activity_sets_crud.count_activity_sets,
    build=activity_sets_schema.ActivitySetsPage.build,
    fields_by_hide_flag=_FIELDS_BY_HIDE_FLAG,
)


def list_activity_sets(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_sets_schema.ActivitySetsPage:
    """Return one page of activity workout sets for an authenticated caller.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its sets from the caller or has none.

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


def list_public_activity_sets(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_sets_schema.ActivitySetsPage:
    """Return one page of a publicly shared activity's sets for an anonymous caller.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty when the activity hides its sets or has none.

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
    return _COLLECTION.list_for_activity(
        activity,
        requester_user_id,
        db,
        detail_locked=detail_locked,
        page_number=1,
        num_records=core_pagination.DEFAULT_CHILD_NUM_RECORDS,
    )
