"""Public operations of the activity-social package for other modules."""

import uuid

from sqlalchemy.orm import Session

import modules.activities.activity_social.crud as activity_social_crud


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
