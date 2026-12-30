"""CRUD operations for user streak settings."""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.users.users_streaks.models as streaks_models
import modules.users.users_streaks.schema as streaks_schema
import modules.users.users_streaks.serializers as streaks_serializers


def _select_settings(user_id: uuid.UUID, db: Session) -> streaks_models.UsersStreakSettings | None:
    """Select a user's streak settings as an ORM row."""
    settings = streaks_models.UsersStreakSettings
    return db.execute(select(settings).where(settings.user_id == user_id)).scalar_one_or_none()


def get_by_user_id(user_id: uuid.UUID, db: Session) -> streaks_schema.UserStreakSettingsRead | None:
    """Return a user's streak settings.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The settings, or None if the user has none.
    """
    row = _select_settings(user_id, db)
    return streaks_serializers.to_read_schema(row) if row else None


def create_settings(user_id: uuid.UUID, db: Session) -> streaks_schema.UserStreakSettingsRead:
    """Stage the default streak settings of a user (flushed, not committed).

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The staged settings.

    Raises:
        ConflictError: If the user already has settings.
    """
    row = streaks_models.UsersStreakSettings(user_id=user_id)
    try:
        db.add(row)
        db.flush()
        db.refresh(row)
    except IntegrityError as err:
        raise core_exceptions.ConflictError("Streak settings already exist for this user") from err
    return streaks_serializers.to_read_schema(row)


def edit_settings(
    user_id: uuid.UUID, settings: streaks_schema.UserStreakSettingsUpdate, db: Session, *, if_match: str
) -> streaks_schema.UserStreakSettingsRead:
    """Stage the replacement of a user's streak settings (flushed, not committed).

    Args:
        user_id: The ID of the user.
        settings: The new settings.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings.

    Raises:
        NotFoundError: If the user has no settings.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_settings(user_id, db)
    if row is None:
        raise core_exceptions.NotFoundError("Streak settings not found")
    core_etag.require_if_match(if_match, row.version, "streak settings")
    row.enabled = settings.enabled
    row.target_unit = settings.target_unit.value
    row.min_per_week = settings.min_per_week
    row.activity_types = [activity_type.stored for activity_type in settings.activity_types]
    db.flush()
    db.refresh(row)
    return streaks_serializers.to_read_schema(row)
