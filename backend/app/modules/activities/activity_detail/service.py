"""Application logic for the combined activity detail.

Resolves the activity once, as the viewer may see it, and reads each child collection for that
activity, instead of every collection re-resolving the parent to decide the same access question.
What each child declares (its hide flag, its rows) stays in its own package.
"""

import uuid
from typing import Any

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_detail.schema as activity_detail_schema
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_sets.integration_service as activity_sets_integration
import modules.activities.activity_social.integration_service as activity_social_integration
import modules.activities.activity_workout_steps.integration_service as activity_workout_steps_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema


def get_activity_detail(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_detail_schema.ActivityDetailRead:
    """Return an activity with its child collections for an authenticated viewer.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, the first page of each child collection, and for its owner the format of its original file.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller.
    """
    activity = activity_integration.get_readable_activity(activity_id, requester_user_id, db)
    activity = activity_integration.with_media(activity, requester_user_id, db)
    if activity.parent_activity_id is None:
        # A leg of a multisport activity takes no likes or comments, so it keeps a null ``social``.
        activity.social = activity_social_integration.social_for_activities([activity], requester_user_id, db)[
            activity.id
        ]
    owner = (
        users_integration.list_public_profiles({activity.user_id}, db).get(activity.user_id)
        if activity.user_id
        else None
    )
    original_file_format = None
    if activity.user_id == requester_user_id:
        original = activity_file_storage_integration.get_activity_file_ref(activity.id, db)
        original_file_format = None if original is None else original.extension.removeprefix(".")
    return activity_detail_schema.ActivityDetailRead(
        **_children(activity, requester_user_id, db), owner=owner, original_file_format=original_file_format
    )


def get_public_activity_detail(activity_id: uuid.UUID, db: Session) -> activity_detail_schema.PublicActivityDetailRead:
    """Return a publicly shared activity with its child collections for an anonymous viewer.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity and the first page of each child collection.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable.
    """
    activity = activity_integration.get_public_activity(activity_id, db)
    return activity_detail_schema.PublicActivityDetailRead(
        **_children(activity, None, db), owner=_public_owner(activity.user_id, db) if activity.user_id else None
    )


def _public_owner(owner_id: uuid.UUID, db: Session) -> users_schema.UserSharedLinkRead | None:
    """Return the owner an anonymous viewer may see, or ``None`` when the server does not show them.

    Args:
        owner_id: The owner of a publicly shared activity.
        db: Database session.

    Returns:
        The owner's name and photo, or ``None`` when public user info is not shared or the owner is
        inactive or awaiting approval.
    """
    try:
        return users_integration.get_public_user(owner_id, db)
    except core_exceptions.NotFoundError:
        return None


def _children(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID | None, db: Session
) -> dict[str, Any]:
    """Read each child collection for an activity the viewer may see.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.

    Returns:
        The activity and its collections, as the fields both detail responses share.
    """
    return {
        "activity": activity,
        "laps": activity_laps_integration.list_for_activity(activity, requester_user_id, db),
        "sets": activity_sets_integration.list_for_activity(activity, requester_user_id, db),
        "workout_steps": activity_workout_steps_integration.list_for_activity(activity, requester_user_id, db),
        "legs": activity_integration.list_legs_for_activity(activity, requester_user_id, db),
    }
