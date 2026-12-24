"""The user default gear surface other modules may call.

Writes stage; the caller owns the commit.
"""

import uuid
from collections.abc import Collection, Iterable
from typing import Any

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.gears.gear.schema as gears_schema
import modules.users.users_default_gear.crud as users_default_gear_crud
import modules.users.users_default_gear.schema as users_default_gear_schema
import modules.users.users_default_gear.service as users_default_gear_service


def get_default_gear(user_id: uuid.UUID, db: Session) -> users_default_gear_schema.UserDefaultGearRead | None:
    """Return a user's default gear settings.

    Args:
        user_id: The user to read settings for.
        db: Database session.

    Returns:
        The default gear settings, or None if the user has none.
    """
    return users_default_gear_crud.get_user_default_gear_by_user_id(user_id, db)


def get_default_gear_for_activity_type(user_id: uuid.UUID, activity_type: int, db: Session) -> list[uuid.UUID]:
    """Return the gear a user's new activity of a type gets by default.

    Args:
        user_id: The owning user.
        activity_type: The numeric sport type.
        db: Database session.

    Returns:
        The gear ids, in id order; empty when the user has no default gear for this type.
    """
    return users_default_gear_crud.get_default_gear_ids(user_id, activity_type, db)


def create_default_gear(user_id: uuid.UUID, db: Session) -> users_default_gear_schema.UserDefaultGearRead:
    """Stage empty default gear settings for a new user.

    Args:
        user_id: The user to create settings for.
        db: Database session.

    Returns:
        The created default gear settings.

    Raises:
        ConflictError: If the user already has default gear settings.
    """
    return users_default_gear_crud.create_user_default_gear(user_id, db)


def fill_default_gear(
    proposed: Iterable[tuple[activity_constants.ActivityType, uuid.UUID]], user_id: uuid.UUID, db: Session
) -> int:
    """Stage the proposed default gear that fills an empty slot; the caller commits.

    A proposal is added only when the user owns the gear, the activity type takes its gear type, and the activity type
    has no default gear of that gear type yet; any other is left out. The user's settings are created when missing,
    and their version moves only when something is added.

    Args:
        proposed: The ``(activity type, gear id)`` pairs to add, the first of two for one slot winning.
        user_id: The user whose settings are filled.
        db: Database session.

    Returns:
        How many assignments were added.
    """
    return users_default_gear_service.stage_default_gear_fill(proposed, user_id, db)


def count_default_gear_refusing_gear_type(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    gear_type: gears_schema.GearType,
    same_type_gear_ids: Collection[uuid.UUID],
    db: Session,
) -> int:
    """Count a user's default gear assignments of a gear that would not take it as another gear type.

    Args:
        gear_id: The gear.
        user_id: Owner user ID.
        gear_type: The gear type the gear would become.
        same_type_gear_ids: The user's other gears of that type.
        db: Database session.

    Returns:
        How many of the gear's default gear assignments would not take it.
    """
    return users_default_gear_crud.count_assignments_refusing_gear_type(
        gear_id, user_id, gear_type, same_type_gear_ids, db
    )


def clear_default_gears(gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Unassign gears from the user's default-gear settings; the caller commits.

    Args:
        gear_ids: The gears being removed.
        user_id: The owning user ID.
        db: Database session.
    """
    users_default_gear_crud.clear_gears(gear_ids, user_id, db)


def restore_profile_default_gear(
    record: dict[str, Any], ids: dict[str, dict[uuid.UUID, uuid.UUID]], user_id: uuid.UUID, db: Session
) -> bool:
    """Stage the default gear of a profile archive, moved onto the restored gears; the caller commits.

    Args:
        record: The archived default gear settings.
        ids: The ids restored so far; the archived-to-stored gear ids are read from ``"gears"``.
        user_id: The importing user.
        db: Database session.

    Returns:
        True when the settings were staged; False when the archive's were invalid.
    """
    return users_default_gear_service.restore_profile_default_gear(record, ids, user_id, db)
