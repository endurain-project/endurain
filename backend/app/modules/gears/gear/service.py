"""Application logic for gear.

Owns the transaction for every write the router makes, and stages the writes that
other modules compose into their own unit of work. What other modules may consume
lives in :mod:`modules.gears.gear.integration_service`.
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync as core_sync
import modules.gears.contributor_registry as gears_contributor_registry
import modules.gears.gear.constants as gears_constants
import modules.gears.gear.crud as gears_crud
import modules.gears.gear.schema as gears_schema
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def list_gears(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    active: bool | None = None,
    gear_type: gears_schema.GearType | None = None,
    nickname_contains: str | None = None,
) -> core_pagination.Page[gears_schema.GearRead]:
    """Return one page of a user's gears with the matching total.

    Args:
        user_id: Owner user ID.
        db: Database session.
        page_number: Page number (1-indexed).
        num_records: Records per page.
        active: Keep only active (``True``) or inactive (``False``) gears; ``None`` keeps both.
        gear_type: Keep only gears of this type.
        nickname_contains: Keep only gears whose nickname contains this text.

    Returns:
        The gears on the page. ``total`` counts every gear matching the filters.
    """
    total = gears_crud.get_gears_number(
        user_id, db, active=active, gear_type=gear_type, nickname_contains=nickname_contains
    )
    records = gears_crud.get_gear_users_with_pagination(
        user_id,
        db,
        page_number=page_number,
        num_records=num_records,
        active=active,
        gear_type=gear_type,
        nickname_contains=nickname_contains,
    )
    return core_pagination.Page.build(records, total, page_number, num_records)


def read_gear_detail(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> gears_schema.GearDetailRead:
    """Return a user's gear with its recorded usage and component cost.

    Args:
        gear_id: Gear ID to read.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear with totals.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    gear = gears_crud.get_gear_user_by_id(user_id, gear_id, db)
    if gear is None:
        raise core_exceptions.NotFoundError("Gear not found")
    [detail] = _with_totals([gear], user_id, db)
    return detail


def _with_totals(
    gears: Sequence[gears_schema.GearRead], user_id: uuid.UUID, db: Session
) -> list[gears_schema.GearDetailRead]:
    """Add the recorded usage and component cost to gears, reading each total for all of them at once.

    Args:
        gears: The gears to extend.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gears with totals, in the order given.
    """
    if not gears:
        return []
    readers = gears_contributor_registry.readers()
    gear_ids = [gear.id for gear in gears]
    usage = readers.usage(gear_ids, user_id, db)
    components_cost = readers.components_cost(gear_ids, user_id, db)
    return [
        gears_schema.GearDetailRead(
            **gear.model_dump(),
            total_distance=usage[gear.id].distance + (gear.initial_distance or 0.0),
            total_time=usage[gear.id].time,
            total_components_cost=f"{components_cost[gear.id]:.2f}",
        )
        for gear in gears
    ]


def list_changed_gears(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[gears_schema.GearDetailRead]:
    """Return a page of a user's gears changed after a position, each with its totals.

    Args:
        user_id: Owner user ID.
        after: Return gears strictly after this ``(updated_at, id)``; None from the first.
        until: Return only gears changed before this instant.
        limit: The most gears to return.
        db: Database session.

    Returns:
        The gears with totals, in ``(updated_at, id)`` order.
    """
    return _with_totals(gears_crud.list_changed_gears(user_id, after, until, limit, db), user_id, db)


def create_gear(gear: gears_schema.GearCreateRequest, user_id: uuid.UUID, db: Session) -> gears_schema.GearRead:
    """Create a gear for a user.

    Args:
        gear: Gear payload to create.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The created gear.

    Raises:
        ConflictError: If the user already has a gear with that nickname.
    """
    created = gears_crud.create_gear(gear, user_id, db)
    db.commit()
    logger.info("Created a gear", extra=core_logger.context(user_id=user_id, gear_id=created.id))
    return created


def stage_gears(gears: Iterable[gears_schema.GearCreate | None], user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Stage new gears for a user; the caller commits.

    Drops entries without a nickname; the database skips repeated nicknames and nicknames the user
    already has, whatever their case, so a re-sync from a provider adds only what is new.

    Args:
        gears: Gear payloads to create.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The ids of the gears staged.

    Raises:
        ConflictError: If a Strava or Garmin Connect gear ID is already taken.
    """
    new_gears = [gear for gear in gears if gear is not None and gear.nickname.strip()]
    created = gears_crud.create_gears(new_gears, user_id, db)
    if skipped := len(new_gears) - len(created):
        logger.debug(
            "Skipped gears whose nickname the user already has",
            extra=core_logger.context(user_id=user_id, count=skipped),
        )
    return created


def restore_profile_gears(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the gears of a profile archive; the caller commits.

    A gear whose nickname the user already has maps onto that gear. A provider gear ID the user already
    holds on another gear is dropped, so the archive cannot make the import fail. The archived ids
    (UUIDs) are mapped to the stored UUIDs, which are published under ``ids["gears"]``, even when the archive
    lists none.

    Args:
        records: The archived gears.
        user_id: The importing user.
        ids: The ids restored so far; receives this section's.
        db: Database session.

    Returns:
        How many gears were restored or matched.
    """
    mapping: dict[uuid.UUID, uuid.UUID] = {}
    ids[gears_constants.PROFILE_ARCHIVE_KEY] = mapping
    restored = 0
    for record in records:
        original_id = users_profile_contracts.archived_id(record.get("id"))
        fields: dict[str, Any] = {**users_profile_contracts.without_row_identity(record), "user_id": user_id}

        try:
            gear = gears_schema.GearCreate(**fields)
        except ValidationError:
            logger.warning("Skipped an invalid gear")
            continue
        new_id = _restore_gear(gear, user_id, db)
        # Only an archived id can be named by the archive's components and default gear.
        if original_id is not None:
            mapping[original_id] = new_id
        restored += 1

    logger.debug("Imported gears", extra=core_logger.context(count=restored))
    return restored


def _restore_gear(gear: gears_schema.GearCreate, user_id: uuid.UUID, db: Session) -> uuid.UUID:
    """Stage one archived gear, tolerating what the user already has.

    Args:
        gear: The gear from the archive.
        user_id: The importing user.
        db: Database session.

    Returns:
        The ID of the gear the archived one maps to.
    """
    existing = gears_crud.get_gear_user_by_nickname(user_id, gear.nickname, db)
    if existing is not None:
        return existing.id
    try:
        with db.begin_nested():
            return gears_crud.create_gear(gear, user_id, db).id
    except core_exceptions.ConflictError:
        existing = gears_crud.get_gear_user_by_nickname(user_id, gear.nickname, db)
        if existing is not None:
            return existing.id
        logger.warning("Dropped the provider gear IDs of an imported gear that are already taken")
    without_ids = gear.model_copy(update={"strava_gear_id": None, "garminconnect_gear_id": None})
    with db.begin_nested():
        return gears_crud.create_gear(without_ids, user_id, db).id


def _require_type_change_fits(
    gear_id: uuid.UUID, new_type: gears_schema.GearType, user_id: uuid.UUID, db: Session, *, if_match: str
) -> None:
    """Refuse a gear type change that leaves components, activities or default gear the new type does not fit.

    The gear row is locked first, so a component create or a gear assignment, which lock it too, cannot add a
    component of the old type or a holder of the gear between this check and the commit. The ``If-Match`` precondition
    is checked against the locked row before anything is counted, so a stale edit answers 412, not 409.

    Args:
        gear_id: The gear being edited.
        new_type: The gear type the edit sets.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such gear.
        PreconditionFailedError: If the gear changed since the client read it.
        ComponentsOutsideGearTypeError: If the type changes and a component is not valid for the new type.
        GearTypeInUseError: If the type changes and an activity or default gear assignment holding the gear does not
            take the new type, or already holds another gear of it.
    """
    gears_crud.lock_gear(gear_id, user_id, db)
    current = gears_crud.get_gear_user_by_id(user_id, gear_id, db)
    if current is None:
        return
    core_etag.require_if_match(if_match, current.version, "gear")
    if current.gear_type == new_type:
        return
    readers = gears_contributor_registry.readers()
    if readers.count_components_outside_type(gear_id, user_id, new_type, db) > 0:
        raise core_exceptions.ComponentsOutsideGearTypeError()
    same_type_gear_ids = gears_crud.get_gear_ids_of_type(user_id, new_type, db)
    if (
        readers.count_activities_refusing_type(gear_id, user_id, new_type, same_type_gear_ids, db) > 0
        or readers.count_default_gear_refusing_type(gear_id, user_id, new_type, same_type_gear_ids, db) > 0
    ):
        raise core_exceptions.GearTypeInUseError()


def edit_gear(
    gear_id: uuid.UUID,
    gear: gears_schema.GearUpdate,
    user_id: uuid.UUID,
    db: Session,
    *,
    if_match: str,
) -> gears_schema.GearRead:
    """Update a user's gear.

    Changing the gear type locks the gear until the commit and is refused while the gear has components that are not
    valid for the new type, or is held by an activity or default gear assignment that would not take it as that type.

    Args:
        gear_id: Gear ID to update.
        gear: Gear payload with the fields to change.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated gear.

    Raises:
        NotFoundError: If the user has no such gear.
        ConflictError: If the new nickname is already taken.
        ComponentsOutsideGearTypeError: If the gear type changes while the gear has components that are
            not valid for the new type.
        GearTypeInUseError: If the gear type changes while an activity or default gear assignment holding the gear
            does not take the new type, or already holds another gear of it.
        PreconditionFailedError: If the gear changed since the client read it.
    """
    with core_etag.refuse_stale_write(
        db,
        "gear",
        lambda: gears_crud.get_gear_user_by_id(user_id, gear_id, db) is not None,
        "Gear not found",
    ):
        if gear.gear_type is not None:
            _require_type_change_fits(gear_id, gear.gear_type, user_id, db, if_match=if_match)
        updated = gears_crud.edit_gear(gear_id, gear, user_id, db, if_match=if_match)
        db.commit()
    logger.info("Edited a gear", extra=core_logger.context(user_id=user_id, gear_id=gear_id))
    return updated


def delete_gear(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a user's gear in one transaction, unassigning it from the activities that still carry it first.

    The deletion job calls this once it has unassigned the gear from most activities a batch at a time, so what is
    left to clear here is what was assigned meanwhile.

    Args:
        gear_id: Gear ID to delete.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such gear.
        PreconditionFailedError: If the gear changed since the client read it.
    """
    with core_etag.refuse_stale_write(
        db,
        "gear",
        lambda: gears_crud.get_gear_user_by_id(user_id, gear_id, db) is not None,
        "Gear not found",
    ):
        while not _unassign_and_lock(gear_id, user_id, db):
            db.rollback()
        stage_gear_deletion(gear_id, user_id, db, if_match=if_match)
        db.commit()
    logger.info("Deleted a gear", extra=core_logger.context(user_id=user_id, gear_id=gear_id))


def _unassign_and_lock(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> bool:
    """Stage unassigning a gear from every activity that carries it, then lock the gear so none can take it again.

    The activities are locked before the gear, the order an edit of an activity and an assignment of gear take them
    in, so neither deadlocks with a deletion.

    Args:
        gear_id: The gear being deleted.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        False when an activity was given the gear after the unassigning and before the lock. Unassigning it would lock
        that activity after the gear, so the caller rolls back and starts again.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    readers = gears_contributor_registry.readers()
    batch_size = gears_constants.DELETION_BATCH_SIZE
    while readers.clear_activities_gear(gear_id, user_id, batch_size, db) == batch_size:
        pass
    gears_crud.lock_gear(gear_id, user_id, db)
    return not readers.is_gear_on_activities(gear_id, user_id, db)


def stage_gear_deletion(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a gear no activity carries, with its components and its default gear settings.

    The caller commits, having locked the gear and checked that no activity carries it.

    Args:
        gear_id: Gear ID to delete.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such gear.
        PreconditionFailedError: If the gear changed since the client read it.
    """
    gears_contributor_registry.readers().clear_default_gear([gear_id], user_id, db)
    gears_contributor_registry.readers().record_component_deletions([gear_id], user_id, db)
    gears_crud.delete_gear(gear_id, user_id, db, if_match=if_match)


def delete_all_strava_gear_for_user(user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of every Strava-linked gear a user has, unassigning it from their default gear first.

    The components the deletion cascades away are recorded as deleted.

    Args:
        user_id: Owner user ID.
        db: Database session.
    """
    # Locked before the default gear settings, the order an edit of them takes the two in.
    gear_ids = gears_crud.lock_strava_gear_for_user(user_id, db)
    gears_contributor_registry.readers().clear_default_gear(gear_ids, user_id, db)
    gears_contributor_registry.readers().record_component_deletions(gear_ids, user_id, db)
    gears_crud.delete_all_strava_gear_for_user(user_id, db)


def get_owned_gear_types(
    user_id: uuid.UUID, gear_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, gears_schema.GearType]:
    """Return the type of each given gear, locked against a type change until the commit, requiring it to be the user's.

    Gear ids arrive from the client on several write paths, so each must be resolved
    through the owner-scoped lookup before it is stored.

    Args:
        user_id: The user who must own the gears.
        gear_ids: Client-supplied gear IDs.
        db: Database session.

    Returns:
        The type of each gear, by gear id.

    Raises:
        NotFoundError: If a gear does not exist or is not the user's.
    """
    gear_types = gears_crud.get_gear_types(user_id, gear_ids, db)
    if len(gear_types) != len(set(gear_ids)):
        raise core_exceptions.NotFoundError("Gear not found")
    return gear_types


def prune_gear_deletions(now: datetime, db: Session) -> int:
    """Delete the gear deletion records older than the retention period.

    Args:
        now: The current time.
        db: Database session.

    Returns:
        How many records were removed.
    """
    removed = gears_crud.prune_gear_deletions(now - core_sync.TOMBSTONE_RETENTION, db)
    db.commit()
    logger.info("Pruned gear deletion records", extra=core_logger.context(count=removed))
    return removed
