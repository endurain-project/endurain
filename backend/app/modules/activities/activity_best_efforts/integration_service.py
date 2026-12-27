"""Public operations on best efforts, for other modules."""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_best_efforts.service as activity_best_efforts_service


def list_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    detail_locked: bool,
) -> activity_best_efforts_schema.ActivityBestEffortsPage:
    """Return the first page of an activity's best efforts for a signed-in viewer who may already see the activity.

    There is no anonymous form: best efforts are served to signed-in users only.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The page envelope, empty when the activity has none for this viewer or its detail is locked.
    """
    return activity_best_efforts_service.list_for_activity(activity, requester_user_id, db, detail_locked=detail_locked)


def records_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, list[activity_schema.ActivityRecordEmbedded]]:
    """Return the places several activities took in their owners' records, in a constant number of queries.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        The places keyed by activity ID, best first, those of a multisport activity's legs under it; an activity that
        took none, or whose detail is locked, has no entry.
    """
    return activity_best_efforts_service.records_for_activities(activities, requester_user_id, db)


def list_newly_beaten_records(activity_id: uuid.UUID, db: Session) -> list[activity_constants.RecordType]:
    """Return the records of its owner that an activity stored just now beat.

    Args:
        activity_id: The activity; a multisport activity beat the records its legs did.
        db: Database session.

    Returns:
        The records, the one that says the most first; none for a first effort or an activity done some time ago.
    """
    return activity_best_efforts_service.list_newly_beaten_records(activity_id, db)
