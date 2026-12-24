"""The gear components surface other modules may call.

The profile export and import, and the composition root that tells the gear package what
its components cost. The write stages and the caller commits.
"""

import uuid
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.gears.gear.schema as gears_schema
import modules.gears.gear_components.crud as gear_components_crud
import modules.gears.gear_components.schema as gear_components_schema
import modules.gears.gear_components.service as gear_components_service
import modules.users.users_profile.contracts as users_profile_contracts


def get_gear_components_user(user_id: uuid.UUID, db: Session) -> list[gear_components_schema.GearComponentRead]:
    """Return all of a user's gear components.

    Args:
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The user's components (empty list if none).
    """
    return gear_components_crud.get_gear_components_user(user_id, db)


def restore_profile_gear_components(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the gear components of a profile archive; the caller commits.

    Args:
        records: The archived components.
        user_id: The importing user.
        ids: The ids restored so far; the archived-to-stored gear ids are read from ``"gears"``.
        db: Database session.

    Returns:
        How many components were staged.
    """
    return gear_components_service.restore_profile_gear_components(records, user_id, ids, db)


def stage_imported_components(
    components: Sequence[gear_components_schema.GearComponentCreate], user_id: uuid.UUID, db: Session
) -> list[uuid.UUID]:
    """Stage components imported from a file, leaving out the ones a gear already has; the caller commits.

    A component is the same as one the gear already has when its type, brand and model match, whatever the case.

    Args:
        components: The components to create, each on one of the user's gears.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The ids of the components staged, in the order given.

    Raises:
        NotFoundError: If a gear is not the user's.
        InvalidInputError: If a component type does not fit its gear's type.
    """
    return gear_components_service.stage_imported_components(components, user_id, db)


def delete_gear_components(component_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> int:
    """Stage the deletion of some of a user's components, recording each as deleted; the caller commits.

    Args:
        component_ids: The components to delete; one that is another user's or gone is left out.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        How many components were deleted.
    """
    return gear_components_crud.delete_gear_components(component_ids, user_id, db)


def get_gear_components_total_cost(
    gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, float]:
    """Return the summed purchase value of the components of each of a set of gears.

    Args:
        gear_ids: Gears to sum costs for.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The total cost per gear id; every requested id is present, zero when no component of it has a value.
    """
    return gear_components_crud.get_gear_components_total_cost(gear_ids, user_id, db)


def count_components_outside_gear_type(
    gear_id: uuid.UUID, user_id: uuid.UUID, gear_type: gears_schema.GearType, db: Session
) -> int:
    """Return how many of a gear's components are not valid for a gear type.

    Args:
        gear_id: Gear to count components of.
        user_id: Owner user ID.
        gear_type: The gear type the components would have to fit.
        db: Database session.

    Returns:
        The number of components that do not fit; zero for a gear type that accepts any component.
    """
    return gear_components_service.count_components_outside_gear_type(gear_id, user_id, gear_type, db)


def record_gear_component_deletions(gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage a deletion record for every component of the given gears; the caller commits.

    Call it before deleting the gears, whose delete cascades the components away.

    Args:
        gear_ids: The gears about to be deleted.
        user_id: Owner user ID.
        db: Database session.
    """
    gear_components_crud.record_gear_component_deletions(gear_ids, user_id, db)


def list_changed_gear_components(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[gear_components_schema.GearComponentRead]:
    """Return a page of a user's components changed after a position, oldest change first.

    Args:
        user_id: Owner user ID.
        after: Return components strictly after this ``(updated_at, id)``; None from the first.
        until: Return only components changed before this instant.
        limit: The most components to return.
        db: Database session.

    Returns:
        The components, in ``(updated_at, id)`` order.
    """
    return gear_components_crud.list_changed_gear_components(user_id, after, until, limit, db)


def list_gear_component_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a page of a user's deleted components after a position, oldest deletion first.

    Args:
        user_id: Owner user ID.
        after: Return deletions strictly after this ``(deleted_at, id)``; None from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return gear_components_crud.list_gear_component_deletions(user_id, after, until, limit, db)
