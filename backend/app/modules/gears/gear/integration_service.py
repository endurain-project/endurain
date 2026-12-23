"""The gear surface other modules may call.

Provider sync (Strava, Garmin Connect), the profile export/import and the modules that
store a gear id on their own rows. Every function returns schemas, never an ORM row. The
writes stage and the caller commits.
"""

import uuid
from collections.abc import Collection, Iterable
from datetime import datetime
from typing import Any

from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.job_status as core_job_status
import core.sync as core_sync
import modules.gears.gear.crud as gears_crud
import modules.gears.gear.deletion_job_service as gears_deletion_job_service
import modules.gears.gear.deletion_state_store as gears_deletion_state_store
import modules.gears.gear.schema as gears_schema
import modules.gears.gear.service as gears_service
import modules.users.users_profile.contracts as users_profile_contracts


def get_gear_user(user_id: uuid.UUID, db: Session) -> list[gears_schema.GearRead]:
    """Return all of a user's gears.

    Args:
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The user's gears (empty list if none).
    """
    return gears_crud.get_gear_user(user_id, db)


def get_gear_user_by_id(user_id: uuid.UUID, gear_id: uuid.UUID, db: Session) -> gears_schema.GearRead | None:
    """Return a user's gear by ID.

    Args:
        user_id: Owner user ID.
        gear_id: Gear ID to fetch.
        db: Database session.

    Returns:
        The gear, or None if the user has no such gear.
    """
    return gears_crud.get_gear_user_by_id(user_id, gear_id, db)


def lock_gear(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Lock a user's gear row until the transaction ends.

    Args:
        gear_id: Gear ID to lock.
        user_id: Owner user ID.
        db: Database session.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    gears_crud.lock_gear(gear_id, user_id, db)


def get_gear_by_strava_id(strava_gear_id: str, user_id: uuid.UUID, db: Session) -> gears_schema.GearRead | None:
    """Return the user's gear imported from the given Strava gear.

    Args:
        strava_gear_id: Strava gear identifier.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear, or None if the user has no such import.
    """
    return gears_crud.get_gear_by_strava_id_from_user_id(strava_gear_id, user_id, db)


def get_gear_by_garminconnect_id(
    garminconnect_gear_id: str, user_id: uuid.UUID, db: Session
) -> gears_schema.GearRead | None:
    """Return the user's gear imported from the given Garmin Connect gear.

    Args:
        garminconnect_gear_id: Garmin Connect gear ID.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear, or None if the user has no such import.
    """
    return gears_crud.get_gear_by_garminconnect_id_from_user_id(garminconnect_gear_id, user_id, db)


def restore_profile_gears(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the gears of a profile archive; the caller commits.

    Args:
        records: The archived gears.
        user_id: The importing user.
        ids: The ids restored so far; receives the archived-to-stored gear ids under ``"gears"``.
        db: Database session.

    Returns:
        How many gears were restored or matched.
    """
    return gears_service.restore_profile_gears(records, user_id, ids, db)


def create_multiple_gears(
    gears: Iterable[gears_schema.GearCreate | None], user_id: uuid.UUID, db: Session
) -> list[uuid.UUID]:
    """Stage the gears a user does not have yet; the caller commits.

    Entries without a nickname and nicknames the user already has are skipped.

    Args:
        gears: Gear payloads to create.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The ids of the gears staged.

    Raises:
        ConflictError: If a provider gear ID is already taken.
    """
    return gears_service.stage_gears(gears, user_id, db)


def delete_unused_gear(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of a gear no activity carries, with its components; the caller commits.

    The caller has locked the gear (:func:`lock_gear`) and checked that no activity carries it.

    Args:
        gear_id: Gear ID to delete.
        user_id: Owner user ID.
        db: Database session.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    gears_service.stage_gear_deletion(gear_id, user_id, db, if_match=core_etag.WILDCARD)


def delete_all_strava_gear_for_user(user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of every Strava-linked gear a user has; the caller commits.

    Args:
        user_id: Owner user ID.
        db: Database session.
    """
    gears_service.delete_all_strava_gear_for_user(user_id, db)


def get_gear_types(
    user_id: uuid.UUID, gear_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, gears_schema.GearType]:
    """Return the type of each of a user's gears among some ids, locked against a type change until the commit.

    Args:
        user_id: Owner user ID.
        gear_ids: The gear IDs to look up.
        db: Database session.

    Returns:
        The type of each gear the user owns, by gear id; an id the user does not own is left out.
    """
    return gears_crud.get_gear_types(user_id, gear_ids, db)


def get_owned_gear_types(
    user_id: uuid.UUID, gear_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, gears_schema.GearType]:
    """Return the type of each given gear, locked against a type change until the commit, requiring it to be the user's.

    Args:
        user_id: The user who must own the gears.
        gear_ids: Client-supplied gear IDs.
        db: Database session.

    Returns:
        The type of each gear, by gear id.

    Raises:
        NotFoundError: If a gear does not exist or is not the user's.
    """
    return gears_service.get_owned_gear_types(user_id, gear_ids, db)


def list_changed_gears(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[gears_schema.GearDetailRead]:
    """Return a page of a user's gears changed after a position, oldest change first.

    Each gear carries its totals (distance, time, components cost). The totals are computed from activities
    and components, so a change to an activity does not stamp the gear: a client that needs fresh totals
    reads the gear again.

    Args:
        user_id: Owner user ID.
        after: Return gears strictly after this ``(updated_at, id)``; None from the first.
        until: Return only gears changed before this instant.
        limit: The most gears to return.
        db: Database session.

    Returns:
        The gears with totals, in ``(updated_at, id)`` order.
    """
    return gears_service.list_changed_gears(user_id, after, until, limit, db)


def list_gear_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a page of a user's deleted gears after a position, oldest deletion first.

    Args:
        user_id: Owner user ID.
        after: Return deletions strictly after this ``(deleted_at, id)``; None from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return gears_crud.list_gear_deletions(user_id, after, until, limit, db)


def shutdown_deletion_pool() -> None:
    """Stop the in-process pool gear deletions run on, without waiting for them."""
    gears_deletion_job_service.shutdown_pool()


def read_deletion_job(job: core_job_status.JobRef, state: StateProvider) -> gears_schema.GearDeletionStatus | None:
    """Read the gear deletion a job reference names.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The deletion's status, or ``None`` when its record has expired or belongs to a later deletion.
    """
    stored = gears_deletion_state_store.GearDeletionStateStore(state).read_job(job)
    if stored is None:
        return None
    current, deletion_state = stored
    return gears_schema.GearDeletionStatus.model_validate({**current.envelope(), "status": deletion_state.status})
