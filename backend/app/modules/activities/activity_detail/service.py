"""Application logic for the combined activity detail.

Resolves the activity once, as the viewer may see it, and reads each child collection for that
activity, instead of every collection re-resolving the parent to decide the same access question.
What each child declares (its hide flag, its rows) stays in its own package.
"""

import uuid
from typing import Any

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.integration_service as activity_best_efforts_integration
import modules.activities.activity_climbs.integration_service as activity_climbs_integration
import modules.activities.activity_detail.schema as activity_detail_schema
import modules.activities.activity_detail.signing as activity_detail_signing
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_lengths.integration_service as activity_lengths_integration
import modules.activities.activity_sets.integration_service as activity_sets_integration
import modules.activities.activity_social.integration_service as activity_social_integration
import modules.activities.activity_workout_steps.integration_service as activity_workout_steps_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
import modules.users.users_goals.integration_service as users_goals_integration

logger = core_logger.get_logger(__name__)


def get_activity_detail(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_detail_schema.ActivityDetailRead:
    """Return an activity with its child collections for an authenticated viewer.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, the first page of each child collection and of its best efforts, whether its detail is locked,
        and for its owner the format of its original file and the days of detail their account sees.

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
    activity.records = activity_best_efforts_integration.records_for_activities([activity], requester_user_id, db).get(
        activity.id, []
    )
    activity.completed_goals = users_goals_integration.completed_goals_for_activities(
        [activity], requester_user_id, db
    ).get(activity.id, [])
    owner = (
        users_integration.list_public_profiles({activity.user_id}, db).get(activity.user_id)
        if activity.user_id
        else None
    )
    is_owner = activity.user_id == requester_user_id
    locked_days = activity_integration.get_locked_detail_days(activity.id, db)
    original_file_format = None
    if is_owner and locked_days is None:
        original = activity_file_storage_integration.get_activity_file_ref(activity.id, db)
        original_file_format = None if original is None else original.extension.removeprefix(".")
    return activity_detail_schema.ActivityDetailRead(
        **_children(activity, requester_user_id, db, detail_locked=locked_days is not None),
        best_efforts=activity_best_efforts_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=locked_days is not None
        ),
        owner=owner,
        original_file_format=original_file_format,
        detail_locked=locked_days is not None,
        detail_days=locked_days if is_owner else None,
    )


def get_public_activity_detail(activity_id: uuid.UUID, db: Session) -> activity_detail_schema.PublicActivityDetailRead:
    """Return a publicly shared activity with its child collections for an anonymous viewer.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity, the first page of each child collection and whether its detail is locked.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable.
    """
    activity = activity_integration.with_media(activity_integration.get_public_activity(activity_id, db), None, db)
    owner = _public_owner(activity, db)
    detail_locked = activity_integration.get_locked_detail_days(activity.id, db) is not None
    children = _children(activity, None, db, detail_locked=detail_locked)
    children["activity"] = activity_integration.for_anonymous_viewer(activity)
    return activity_detail_schema.PublicActivityDetailRead(**children, owner=owner, detail_locked=detail_locked)


def _public_owner(activity: activity_schema.ActivityRead, db: Session) -> users_schema.UserSharedLinkRead | None:
    """Return the owner an anonymous viewer may see, or ``None`` when the server does not show them.

    Args:
        activity: The publicly shared activity, still naming its owner.
        db: Database session.

    Returns:
        The owner's name and a photo address bound to the activity, or ``None`` when public user info is not shared
        or the owner is inactive or awaiting approval.
    """
    if activity.user_id is None:
        return None
    try:
        return users_integration.get_public_user(
            activity.user_id, db, photo_url=activity_detail_signing.owner_photo_url(activity.id)
        )
    except core_exceptions.NotFoundError:
        return None


def read_public_owner_photo(
    activity_id: uuid.UUID, token: str, storage: platform_providers.StorageProvider, db: Session
) -> tuple[bytes, str]:
    """Serve the owner's photo through a shared activity, while the activity is shared with its owner's info.

    Sharing is checked again on every read, so a link stops serving the photo as soon as the activity stops being
    public, public links are switched off or the server stops sharing user info.

    Args:
        activity_id: The shared activity the request names.
        token: The signed token of the photo URL the detail answered.
        storage: The platform storage provider.
        db: Database session.

    Returns:
        The image bytes and their content type.

    Raises:
        NotFoundError: When the token is invalid, the activity is not shared, user info is not shared, or the owner
            has no photo, all alike so the answer confirms nothing.
    """
    if not activity_detail_signing.verify_owner_photo_token(activity_id, token):
        logger.warning(
            "Rejected a shared owner photo request with an invalid signed token",
            extra=core_logger.context(activity_id=activity_id),
        )
        raise core_exceptions.AccessConcealedError("Photo not found")
    activity = activity_integration.get_public_activity(activity_id, db)
    owner = _public_owner(activity, db)
    if activity.user_id is None or owner is None or owner.photo_path is None:
        raise core_exceptions.NotFoundError("Photo not found")
    return users_integration.read_user_photo(activity.user_id, storage, db)


def _children(
    activity: activity_schema.ActivityRead, requester_user_id: uuid.UUID | None, db: Session, *, detail_locked: bool
) -> dict[str, Any]:
    """Read each child collection for an activity the viewer may see.

    Args:
        activity: The activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        detail_locked: Whether the activity is outside its owner's detail window.

    Returns:
        The activity and its collections, as the fields both detail responses share.
    """
    return {
        "activity": activity,
        "laps": activity_laps_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=detail_locked
        ),
        "lengths": activity_lengths_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=detail_locked
        ),
        "sets": activity_sets_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=detail_locked
        ),
        "climbs": activity_climbs_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=detail_locked
        ),
        "workout_steps": activity_workout_steps_integration.list_for_activity(
            activity, requester_user_id, db, detail_locked=detail_locked
        ),
        "legs": activity_integration.list_legs_for_activity(activity, requester_user_id, db),
    }
