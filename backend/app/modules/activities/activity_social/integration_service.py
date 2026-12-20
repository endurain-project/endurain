"""Public operations of the activity-social package for other modules."""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_social.crud as activity_social_crud
import modules.activities.activity_social.service as activity_social_service
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts


def lock_like_activity_id(like_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Read the activity a like is on now and keep the like from moving or going until the transaction ends.

    Args:
        like_id: The like ID.
        db: Database session.

    Returns:
        The activity the like is on, or None when the like is gone.
    """
    return activity_social_crud.lock_like_activity_id(like_id, db)


def lock_comment_activity_id(comment_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Read the activity a comment is on now and keep the comment from moving or going until the transaction ends.

    Args:
        comment_id: The comment ID.
        db: Database session.

    Returns:
        The activity the comment is on, or None when the comment is gone.
    """
    return activity_social_crud.lock_comment_activity_id(comment_id, db)


def profile_comments_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the section of a profile export that holds the comments the user wrote.

    Returns:
        An export-only section: the comments are on other users' activities, so an import skips them.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="activity_comments", export=activity_social_crud.list_user_comments
    )


def profile_likes_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the section of a profile export that holds the likes the user gave.

    Returns:
        An export-only section: the likes are on other users' activities, so an import skips them.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="activity_likes", export=activity_social_crud.list_user_likes
    )


def delete_interactions_between(user_a_id: uuid.UUID, user_b_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of the likes and comments either user left on the other's activities.

    Only stages; the caller commits.

    Args:
        user_a_id: One user.
        user_b_id: The other user.
        db: Database session.
    """
    activity_social_crud.delete_between(user_a_id, user_b_id, db)


def move_to(absorbed_ids: Collection[uuid.UUID], into_id: uuid.UUID, db: Session) -> None:
    """Stage moving the likes and comments of absorbed activities onto the activity that absorbed them.

    Only stages; the regroup or merge that absorbed them commits. A user who liked several of them keeps their
    earliest like.

    Args:
        absorbed_ids: The activities that became legs of the survivor or are merged into it.
        into_id: The surviving activity.
        db: Database session.
    """
    activity_social_crud.move_to(absorbed_ids, into_id, db)


def social_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, activity_schema.ActivitySocialSummary]:
    """Summarise the likes and comments of several activities for one viewer, in a constant number of queries.

    The counts include every stored row, so they also count the likes and comments of accounts that are inactive or
    awaiting approval, which the lists leave out, for as long as those accounts stay so. The recent likers leave
    those accounts out too, and are named only for an activity whose likers the requester may list.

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
    like_counts, comment_counts = activity_social_crud.count_for_activities(activity_ids, db)
    viewer_likes = activity_social_crud.viewer_likes_for_activities(activity_ids, requester_user_id, db)
    listable = {
        activity.id
        for activity in activities
        if activity.user_id is not None
        and activity_social_service.may_list_likers(activity.user_id, requester_user_id, db)
    }
    liker_ids = (
        activity_social_crud.recent_likers_for_activities(listable, activity_constants.MAX_RECENT_LIKERS, db)
        if listable
        else {}
    )
    profiles = users_integration.list_public_profiles({user_id for ids in liker_ids.values() for user_id in ids}, db)
    return {
        activity.id: activity_schema.ActivitySocialSummary(
            like_count=like_counts.get(activity.id, 0),
            comment_count=comment_counts.get(activity.id, 0),
            viewer_like_id=viewer_likes.get(activity.id),
            is_like_list_visible=activity.id in listable,
            recent_likers=[profiles[user_id] for user_id in liker_ids.get(activity.id, []) if user_id in profiles],
        )
        for activity in activities
    }
