"""The operations other modules may call on the weekly streak.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

import modules.users.users_streaks.crud as streaks_crud
import modules.users.users_streaks.schema as streaks_schema
import modules.users.users_streaks.service as streaks_service


def create_settings(user_id: uuid.UUID, db: Session) -> streaks_schema.UserStreakSettingsRead:
    """Stage the default streak settings of a new user.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The staged settings.

    Raises:
        ConflictError: If the user already has settings.
    """
    return streaks_crud.create_settings(user_id, db)


def read_streak(
    user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session, *, now: datetime
) -> streaks_schema.UserStreakRead | None:
    """Return a user's weekly streak as a viewer of their profile may see it.

    Does not check that the owner's account is active: the caller reads the public profile first, which does.

    Args:
        user_id: The streak's owner.
        requester_user_id: The authenticated viewer.
        db: Database session.
        now: The current time; an activity that starts later does not count.

    Returns:
        The streak over the activities the viewer may see, or None when the owner keeps no streak or does not share
        it.

    Raises:
        NotFoundError: If the owner has no streak settings.
    """
    return streaks_service.read_streak(user_id, requester_user_id, db, now=now)


def export_settings(user_id: uuid.UUID, db: Session) -> list[streaks_schema.UserStreakSettingsRead]:
    """Return a user's streak settings as the one-record list a profile archive carries.

    Args:
        user_id: The exporting user.
        db: Database session.

    Returns:
        The settings.

    Raises:
        NotFoundError: If the user has no streak settings.
    """
    return [streaks_service.get_settings(user_id, db)]


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: dict[str, dict[uuid.UUID, uuid.UUID]], db: Session
) -> int:
    """Stage the streak settings of a profile archive over the ones the account has.

    Args:
        records: The archived rows; an invalid one is skipped.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        The number of settings staged.
    """
    return streaks_service.restore_profile_records(records, user_id, ids, db)
