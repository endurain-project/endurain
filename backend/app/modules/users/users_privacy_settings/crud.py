"""CRUD operations for user privacy settings."""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.users.users_privacy_settings.models as users_privacy_settings_models
import modules.users.users_privacy_settings.schema as users_privacy_settings_schema
import modules.users.users_privacy_settings.serializers as users_privacy_settings_serializers


def get_user_privacy_settings_by_user_id(
    user_id: uuid.UUID, db: Session
) -> users_privacy_settings_schema.UserPrivacySettingsRead | None:
    """Retrieve privacy settings for a specific user.

    Args:
        user_id: The ID of the user to fetch settings for.
        db: Database session.

    Returns:
        The privacy settings if found, None otherwise.
    """
    stmt = select(users_privacy_settings_models.UsersPrivacySettings).where(
        users_privacy_settings_models.UsersPrivacySettings.user_id == user_id
    )
    db_privacy_settings = db.execute(stmt).scalar_one_or_none()
    return users_privacy_settings_serializers.to_read_schema(db_privacy_settings) if db_privacy_settings else None


def list_undiscoverable_user_ids(db: Session) -> list[uuid.UUID]:
    """Retrieve the IDs of the users who opted out of the username search.

    Args:
        db: Database session.

    Returns:
        The IDs of the users whose ``discoverable`` setting is off.
    """
    stmt = select(users_privacy_settings_models.UsersPrivacySettings.user_id).where(
        users_privacy_settings_models.UsersPrivacySettings.discoverable.is_(False)
    )
    return list(db.execute(stmt).scalars().all())


def list_user_ids_sharing_goal_completions(user_ids: Collection[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Retrieve which of some users show others the activities that completed a goal.

    Args:
        user_ids: The users to look up.
        db: Database session.

    Returns:
        The IDs of those whose ``goal_completions_shared`` setting is on.
    """
    stmt = select(users_privacy_settings_models.UsersPrivacySettings.user_id).where(
        users_privacy_settings_models.UsersPrivacySettings.user_id.in_(user_ids),
        users_privacy_settings_models.UsersPrivacySettings.goal_completions_shared.is_(True),
    )
    return set(db.execute(stmt).scalars().all())


def create_user_privacy_settings(
    user_id: uuid.UUID, privacy_settings: users_privacy_settings_schema.UserPrivacySettingsCreate, db: Session
) -> users_privacy_settings_schema.UserPrivacySettingsRead:
    """Stage privacy settings for a user (flushed, not committed).

    Args:
        user_id: The ID of the user to create settings for.
        privacy_settings: The settings to store.
        db: Database session.

    Returns:
        The created privacy settings.

    Raises:
        ConflictError: If settings already exist for the user.
    """
    db_privacy_settings = users_privacy_settings_models.UsersPrivacySettings(
        user_id=user_id, **privacy_settings.model_dump()
    )
    try:
        db.add(db_privacy_settings)
        db.flush()
        db.refresh(db_privacy_settings)
    except IntegrityError as err:
        raise core_exceptions.ConflictError("Privacy settings already exist for this user") from err

    return users_privacy_settings_serializers.to_read_schema(db_privacy_settings)


def edit_user_privacy_settings(
    user_id: uuid.UUID,
    user_privacy_settings_data: users_privacy_settings_schema.UserPrivacySettingsUpdate,
    db: Session,
    *,
    if_match: str,
) -> users_privacy_settings_schema.UserPrivacySettingsRead:
    """Stage an update of a user's privacy settings (flushed, not committed).

    Args:
        user_id: The ID of the user to update settings for.
        user_privacy_settings_data: Schema with fields to update.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated privacy settings.

    Raises:
        NotFoundError: If the user has no privacy settings.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    stmt = select(users_privacy_settings_models.UsersPrivacySettings).where(
        users_privacy_settings_models.UsersPrivacySettings.user_id == user_id
    )
    db_privacy_settings = db.execute(stmt).scalar_one_or_none()
    if db_privacy_settings is None:
        raise core_exceptions.NotFoundError("User privacy settings not found")
    core_etag.require_if_match(if_match, db_privacy_settings.version, "privacy settings")

    changes = user_privacy_settings_data.model_dump(exclude_unset=True, exclude={"user_id", "id"})
    for key, value in changes.items():
        setattr(db_privacy_settings, key, value)

    db.flush()
    db.refresh(db_privacy_settings)

    return users_privacy_settings_serializers.to_read_schema(db_privacy_settings)
