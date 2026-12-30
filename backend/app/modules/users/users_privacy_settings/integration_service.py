"""The user privacy settings surface other modules may call.

Writes stage; the caller owns the commit.
"""

import uuid
from collections.abc import Collection

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users_privacy_settings.crud as users_privacy_settings_crud
import modules.users.users_privacy_settings.schema as users_privacy_settings_schema


def get_privacy_settings(
    user_id: uuid.UUID, db: Session
) -> users_privacy_settings_schema.UserPrivacySettingsRead | None:
    """Return a user's privacy settings.

    Args:
        user_id: The user to read settings for.
        db: Database session.

    Returns:
        The privacy settings, or None if the user has none.
    """
    return users_privacy_settings_crud.get_user_privacy_settings_by_user_id(user_id, db)


def list_undiscoverable_user_ids(db: Session) -> list[uuid.UUID]:
    """Return the users who opted out of the username search.

    Args:
        db: Database session.

    Returns:
        The IDs of the users whose ``discoverable`` setting is off.
    """
    return users_privacy_settings_crud.list_undiscoverable_user_ids(db)


def list_user_ids_sharing_goal_completions(user_ids: Collection[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of some users show others the activities that completed a goal.

    Args:
        user_ids: The users to look up.
        db: Database session.

    Returns:
        The IDs of those whose ``goal_completions_shared`` setting is on.
    """
    return users_privacy_settings_crud.list_user_ids_sharing_goal_completions(user_ids, db)


def create_privacy_settings(user_id: uuid.UUID, db: Session) -> users_privacy_settings_schema.UserPrivacySettingsRead:
    """Stage the privacy settings of a new user: the defaults the administrator chose for new accounts.

    Args:
        user_id: The user to create settings for.
        db: Database session.

    Returns:
        The created privacy settings.

    Raises:
        ConflictError: If the user already has privacy settings.
        ServiceUnavailableError: If the server settings row does not exist.
    """
    defaults = server_settings_integration.get_server_settings(db)
    privacy_settings = users_privacy_settings_schema.UserPrivacySettingsCreate(
        default_activity_visibility=defaults.default_activity_visibility,
        hide_activity_start_time=defaults.default_hide_activity_start_time,
        hide_activity_location=defaults.default_hide_activity_location,
        hide_activity_map=defaults.default_hide_activity_map,
        hide_activity_hr=defaults.default_hide_activity_hr,
        hide_activity_calories=defaults.default_hide_activity_calories,
        hide_activity_power=defaults.default_hide_activity_power,
        hide_activity_cadence=defaults.default_hide_activity_cadence,
        hide_activity_elevation=defaults.default_hide_activity_elevation,
        hide_activity_speed=defaults.default_hide_activity_speed,
        hide_activity_pace=defaults.default_hide_activity_pace,
        hide_activity_laps=defaults.default_hide_activity_laps,
        hide_activity_workout_sets_steps=defaults.default_hide_activity_workout_sets_steps,
        hide_activity_gear=defaults.default_hide_activity_gear,
        hide_activity_photos=defaults.default_hide_activity_photos,
        discoverable=defaults.default_discoverable,
        goal_completions_shared=defaults.default_goal_completions_shared,
        streak_shared=defaults.default_streak_shared,
    )
    return users_privacy_settings_crud.create_user_privacy_settings(user_id, privacy_settings, db)


def edit_privacy_settings(
    user_id: uuid.UUID,
    privacy_settings: users_privacy_settings_schema.UserPrivacySettingsUpdate,
    db: Session,
    *,
    if_match: str,
) -> users_privacy_settings_schema.UserPrivacySettingsRead:
    """Stage an update of a user's privacy settings.

    Args:
        user_id: The user whose settings to update.
        privacy_settings: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition, or ``*`` to overwrite.

    Returns:
        The updated privacy settings.

    Raises:
        NotFoundError: If the user has no privacy settings.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    # The caller composes this into its own unit of work (the profile edit, the importer) and decides the
    # precondition: the profile edit names the version its client read, the importer overwrites.
    return users_privacy_settings_crud.edit_user_privacy_settings(user_id, privacy_settings, db, if_match=if_match)


def resolve_visibility(
    visibility: str | activity_constants.ActivityVisibility | None,
) -> activity_constants.ActivityVisibility:
    """Resolve a default-visibility setting to the visibility activities carry.

    Args:
        visibility: Visibility as string, enum, or None.

    Returns:
        The visibility. An unset or unrecognized value resolves to private, never to public.
    """
    return next(
        (level for level in activity_constants.ActivityVisibility if level == visibility),
        activity_constants.ActivityVisibility.PRIVATE,
    )
