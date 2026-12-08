"""Public operations of the activity-social package for other modules."""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_social.crud as activity_social_crud
import modules.activities.activity_social.service as activity_social_service


def kudos_exists(kudos_id: uuid.UUID, db: Session) -> bool:
    """Tell whether a kudos still exists.

    Args:
        kudos_id: The kudos ID.
        db: Database session.

    Returns:
        True when the kudos exists.
    """
    return activity_social_crud.kudos_exists(kudos_id, db)


def comment_exists(comment_id: uuid.UUID, db: Session) -> bool:
    """Tell whether a comment still exists.

    Args:
        comment_id: The comment ID.
        db: Database session.

    Returns:
        True when the comment exists.
    """
    return activity_social_crud.comment_exists(comment_id, db)


def delete_interactions_between(user_a_id: uuid.UUID, user_b_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of the kudos and comments either user gave on the other's activities.

    Only stages; the caller commits.

    Args:
        user_a_id: One user.
        user_b_id: The other user.
        db: Database session.
    """
    activity_social_crud.delete_between(user_a_id, user_b_id, db)


def social_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, activity_schema.ActivitySocialSummary]:
    """Summarise the kudos and comments of several activities for one viewer, in a constant number of queries.

    The counts include every stored row, so they can briefly exceed what the lists show while an author's account
    is inactive or being deleted.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The summary keyed by activity ID, with an entry for every activity passed; empty when none is passed.
    """
    if not activities:
        return {}
    activity_ids = [activity.id for activity in activities]
    kudos_counts, comment_counts = activity_social_crud.count_for_activities(activity_ids, db)
    viewer_kudos = activity_social_crud.viewer_kudos_for_activities(activity_ids, requester_user_id, db)
    return {
        activity.id: activity_schema.ActivitySocialSummary(
            kudos_count=kudos_counts.get(activity.id, 0),
            comment_count=comment_counts.get(activity.id, 0),
            viewer_kudos_id=viewer_kudos.get(activity.id),
            is_kudos_list_visible=activity.user_id is not None
            and activity_social_service.may_list_givers(activity.user_id, requester_user_id, db),
        )
        for activity in activities
    }
