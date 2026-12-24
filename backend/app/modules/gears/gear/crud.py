"""CRUD operations for gear."""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import Select, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.pagination as core_pagination
import core.sanitization as core_sanitization
import core.sync as core_sync
import modules.gears.gear.models as gears_models
import modules.gears.gear.schema as gears_schema
import modules.gears.gear.serializers as gears_serializers

_DUPLICATE_EXTERNAL_ID = "A gear with this Strava or Garmin Connect ID already exists"

_COLLATION = core_sanitization.CASE_INSENSITIVE_COLLATION

#: The unique index on ``(user_id, nickname COLLATE case_insensitive)``.
_UNIQUE_NICKNAME_INDEX = "uq_gear_user_nickname"


def _is_nickname_violation(err: IntegrityError) -> bool:
    """Whether an integrity error is the per-user nickname unique index.

    Args:
        err: The integrity error raised by the flush.

    Returns:
        True for the nickname index; False for a provider gear ID or anything else.
    """
    constraint = core_database.violated_constraint(err)
    return constraint == _UNIQUE_NICKNAME_INDEX or (constraint is None and "nickname" in str(err.orig).lower())


def _conflict(err: IntegrityError) -> core_exceptions.ConflictError:
    """Translate a unique-key violation on the gear table into a conflict.

    Args:
        err: The integrity error raised by the flush.

    Returns:
        The conflict to raise, naming the nickname or the provider gear ID as the cause.
    """
    if _is_nickname_violation(err):
        return core_exceptions.ConflictError("A gear with this nickname already exists")
    return core_exceptions.ConflictError(_DUPLICATE_EXTERNAL_ID)


def _find_gear_model(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> gears_models.Gear | None:
    """Load a user's gear row.

    Args:
        gear_id: Gear ID to fetch.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The mapped Gear ORM instance, or None if the user has no such gear.
    """
    stmt = select(gears_models.Gear).where(
        gears_models.Gear.id == gear_id,
        gears_models.Gear.user_id == user_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def _get_gear_model_or_404(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> gears_models.Gear:
    """Load a user's gear row for a write.

    Args:
        gear_id: Gear ID to fetch.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The mapped Gear ORM instance.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    db_gear = _find_gear_model(gear_id, user_id, db)
    if db_gear is None:
        raise core_exceptions.NotFoundError("Gear not found")
    return db_gear


def lock_gear(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Lock a user's gear row until the transaction ends.

    Activities assigned to the gear take a shared lock on it, so this waits for in-flight
    assignments and makes later ones fail instead of being silently unassigned by a delete.

    Args:
        gear_id: Gear ID to lock.
        user_id: Owner user ID.
        db: Database session.

    Raises:
        NotFoundError: If the user has no such gear.
    """
    stmt = (
        select(gears_models.Gear.id)
        .where(gears_models.Gear.id == gear_id, gears_models.Gear.user_id == user_id)
        .with_for_update()
    )
    if db.execute(stmt).scalar_one_or_none() is None:
        raise core_exceptions.NotFoundError("Gear not found")


def get_gear_user_by_id(user_id: uuid.UUID, gear_id: uuid.UUID, db: Session) -> gears_schema.GearRead | None:
    """Retrieve a gear by ID for a specific user.

    Args:
        user_id: Owner user ID.
        gear_id: Gear ID to fetch.
        db: Database session.

    Returns:
        The gear, or None if the user has no such gear.
    """
    db_gear = _find_gear_model(gear_id, user_id, db)
    return gears_serializers.to_read_schema(db_gear) if db_gear is not None else None


def get_gear_types(
    user_id: uuid.UUID, gear_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, gears_schema.GearType]:
    """Return the type of each of a user's gears among some ids, holding each gear's type until the transaction ends.

    The rows are read ``FOR KEY SHARE``, in id order, as the writer that assigns the gear will hold them: a gear type
    change, which locks the gear ``FOR UPDATE``, waits for the assignment to commit and then counts it, or the
    assignment waits for the type change and reads the new type.

    Args:
        user_id: Owner user ID.
        gear_ids: The gear IDs to look up.
        db: Database session.

    Returns:
        The type of each gear the user owns, by gear id; an id the user does not own is left out.
    """
    if not gear_ids:
        return {}
    stmt = (
        select(gears_models.Gear.id, gears_models.Gear.gear_type)
        .where(gears_models.Gear.user_id == user_id, gears_models.Gear.id.in_(gear_ids))
        .order_by(gears_models.Gear.id)
        .with_for_update(read=True, key_share=True)
    )
    return {gear_id: gears_schema.GearType.from_stored(gear_type) for gear_id, gear_type in db.execute(stmt)}


def get_gear_ids_of_type(user_id: uuid.UUID, gear_type: gears_schema.GearType, db: Session) -> list[uuid.UUID]:
    """Return the ids of a user's gears of a type.

    Args:
        user_id: Owner user ID.
        gear_type: The gear type.
        db: Database session.

    Returns:
        The gear ids.
    """
    stmt = select(gears_models.Gear.id).where(
        gears_models.Gear.user_id == user_id, gears_models.Gear.gear_type == gear_type.stored
    )
    return list(db.scalars(stmt))


def _filter_gears[*Ts](
    stmt: Select[*Ts],
    user_id: uuid.UUID,
    *,
    active: bool | None,
    gear_type: gears_schema.GearType | None,
    nickname_contains: str | None,
) -> Select[*Ts]:
    """Scope a gear statement to a user and the list filters.

    Args:
        stmt: The statement to filter.
        user_id: Owner user ID.
        active: Keep only active (``True``) or inactive (``False``) gears; ``None`` keeps both.
        gear_type: Keep only gears of this type.
        nickname_contains: Keep only gears whose nickname contains this text, case-insensitively;
            ``%`` and ``_`` match literally.

    Returns:
        The filtered statement.
    """
    stmt = stmt.where(gears_models.Gear.user_id == user_id)
    if active is not None:
        stmt = stmt.where(gears_models.Gear.active.is_(active))
    if gear_type is not None:
        stmt = stmt.where(gears_models.Gear.gear_type == gear_type.stored)
    if nickname_contains:
        stmt = stmt.where(
            core_sanitization.contains_ignoring_case(gears_models.Gear.nickname, nickname_contains.strip())
        )
    return stmt


def get_gears_number(
    user_id: uuid.UUID,
    db: Session,
    *,
    active: bool | None = None,
    gear_type: gears_schema.GearType | None = None,
    nickname_contains: str | None = None,
) -> int:
    """Count a user's gears matching the list filters.

    Args:
        user_id: Owner user ID.
        db: Database session.
        active: Keep only active (``True``) or inactive (``False``) gears; ``None`` keeps both.
        gear_type: Keep only gears of this type.
        nickname_contains: Keep only gears whose nickname contains this text.

    Returns:
        Number of gears matching the filters.
    """
    stmt = _filter_gears(
        select(func.count(gears_models.Gear.id)),
        user_id,
        active=active,
        gear_type=gear_type,
        nickname_contains=nickname_contains,
    )
    return db.execute(stmt).scalar_one()


def get_gear_users_with_pagination(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    active: bool | None = None,
    gear_type: gears_schema.GearType | None = None,
    nickname_contains: str | None = None,
) -> list[gears_schema.GearRead]:
    """Retrieve one page of a user's gears matching the list filters, ordered by nickname.

    Args:
        user_id: Owner user ID.
        db: Database session.
        page_number: Page number (1-indexed).
        num_records: Records per page.
        active: Keep only active (``True``) or inactive (``False``) gears; ``None`` keeps both.
        gear_type: Keep only gears of this type.
        nickname_contains: Keep only gears whose nickname contains this text.

    Returns:
        The gears on the page.
    """
    stmt = _filter_gears(
        select(gears_models.Gear),
        user_id,
        active=active,
        gear_type=gear_type,
        nickname_contains=nickname_contains,
    )
    stmt = stmt.order_by(gears_models.Gear.nickname, gears_models.Gear.id)
    stmt = stmt.offset(core_pagination.page_offset(page_number, num_records)).limit(num_records)
    return [gears_serializers.to_read_schema(gear) for gear in db.execute(stmt).scalars().all()]


def get_gear_user(user_id: uuid.UUID, db: Session) -> list[gears_schema.GearRead]:
    """Retrieve all gears for a specific user.

    Args:
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The user's gears ordered by nickname (empty list if none).
    """
    stmt = (
        select(gears_models.Gear)
        .where(gears_models.Gear.user_id == user_id)
        .order_by(gears_models.Gear.nickname, gears_models.Gear.id)
    )
    return [gears_serializers.to_read_schema(gear) for gear in db.execute(stmt).scalars().all()]


def get_gear_user_by_nickname(user_id: uuid.UUID, nickname: str, db: Session) -> gears_schema.GearRead | None:
    """Retrieve a gear by exact, case-insensitive nickname for a user.

    Args:
        user_id: Owner user ID.
        nickname: Gear nickname to match.
        db: Database session.

    Returns:
        The gear, or None if there is no match.
    """
    stmt = select(gears_models.Gear).where(
        gears_models.Gear.nickname.collate(_COLLATION) == nickname.strip(),
        gears_models.Gear.user_id == user_id,
    )
    db_gear = db.execute(stmt).scalar_one_or_none()
    return gears_serializers.to_read_schema(db_gear) if db_gear else None


def get_gear_by_strava_id_from_user_id(
    gear_strava_id: str, user_id: uuid.UUID, db: Session
) -> gears_schema.GearRead | None:
    """Retrieve a gear by Strava ID for a user.

    Args:
        gear_strava_id: Strava gear identifier.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear, or None if there is no match.
    """
    stmt = select(gears_models.Gear).where(
        gears_models.Gear.user_id == user_id,
        gears_models.Gear.strava_gear_id == gear_strava_id,
    )
    db_gear = db.execute(stmt).scalar_one_or_none()
    return gears_serializers.to_read_schema(db_gear) if db_gear else None


def get_gear_by_garminconnect_id_from_user_id(
    gear_garminconnect_id: str, user_id: uuid.UUID, db: Session
) -> gears_schema.GearRead | None:
    """Retrieve a gear by Garmin Connect ID for a user.

    Args:
        gear_garminconnect_id: Garmin Connect gear ID.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear, or None if there is no match.
    """
    stmt = select(gears_models.Gear).where(
        gears_models.Gear.user_id == user_id,
        gears_models.Gear.garminconnect_gear_id == gear_garminconnect_id,
    )
    db_gear = db.execute(stmt).scalar_one_or_none()
    return gears_serializers.to_read_schema(db_gear) if db_gear else None


def create_gears(gears: list[gears_schema.GearCreate], user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Stage new gears for a user, leaving out nicknames the user already has.

    Each gear is one ``INSERT ... ON CONFLICT DO NOTHING`` on the unique nickname index, so PostgreSQL decides,
    atomically, which nicknames are taken: one the user already has (in any case) and one repeated in the batch are
    both skipped. A statement per gear, because each payload sets its own fields and a column it leaves out takes the
    column's default; one multi-row ``VALUES`` would need the same columns in every row.

    Args:
        gears: Gear payloads to create.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The ids of the gears staged, in the order given.

    Raises:
        ConflictError: If a Strava or Garmin Connect gear ID is already taken.
    """
    created: list[uuid.UUID] = []
    try:
        with db.begin_nested():
            for gear in gears:
                stmt = (
                    pg_insert(gears_models.Gear)
                    .values(gears_serializers.to_insert_values(gear, user_id))
                    .on_conflict_do_nothing(
                        index_elements=[gears_models.Gear.user_id, gears_models.Gear.nickname.collate(_COLLATION)]
                    )
                    .returning(gears_models.Gear.id)
                )
                created.extend(db.execute(stmt).scalars().all())
    except IntegrityError as err:
        raise _conflict(err) from err
    return created


def create_gear(
    gear: gears_schema.GearCreateRequest | gears_schema.GearCreate, user_id: uuid.UUID, db: Session
) -> gears_schema.GearRead:
    """Stage a new gear for a user.

    Args:
        gear: Gear payload to create.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The staged gear with its generated ID.

    Raises:
        ConflictError: If the user already has the nickname, or a Strava or Garmin Connect
            gear ID is already taken.
    """
    new_gear = gears_serializers.to_orm(gear, user_id)
    try:
        db.add(new_gear)
        db.flush()
    except IntegrityError as err:
        raise _conflict(err) from err
    db.refresh(new_gear)
    return gears_serializers.to_read_schema(new_gear)


def edit_gear(
    gear_id: uuid.UUID,
    gear: gears_schema.GearUpdate,
    user_id: uuid.UUID,
    db: Session,
    *,
    if_match: str,
) -> gears_schema.GearRead:
    """Stage a partial update to a user's gear.

    Args:
        gear_id: Gear ID to update.
        gear: Gear payload with the fields to change.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition. Checked against the row this
            function edits, so the flush's ``version_id_col`` guard holds the write to
            the same version.

    Returns:
        The updated gear.

    Raises:
        NotFoundError: If the user has no such gear.
        ConflictError: If the new nickname is already taken.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    db_gear = _get_gear_model_or_404(gear_id, user_id, db)
    core_etag.require_if_match(if_match, db_gear.version, "gear")
    for key, value in gears_serializers.to_update_values(gear).items():
        setattr(db_gear, key, value)
    try:
        db.flush()
    except IntegrityError as err:
        raise _conflict(err) from err
    db.refresh(db_gear)
    return gears_serializers.to_read_schema(db_gear)


def delete_gear(gear_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's gear.

    Args:
        gear_id: Gear ID to delete.
        user_id: Owner user ID.
        db: Database session.
        if_match: The ``If-Match`` precondition, checked against the very row that is deleted.

    Raises:
        NotFoundError: If the user has no such gear.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    db_gear = _get_gear_model_or_404(gear_id, user_id, db)
    core_etag.require_if_match(if_match, db_gear.version, "gear")
    core_sync.record_deletions(db, gears_models.GearDeletion, user_id, [db_gear.id])
    db.delete(db_gear)
    db.flush()


def lock_strava_gear_for_user(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Lock every Strava-linked gear a user has until the transaction ends, in id order.

    Args:
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear IDs, in order.
    """
    stmt = (
        select(gears_models.Gear.id)
        .where(gears_models.Gear.user_id == user_id, gears_models.Gear.strava_gear_id.isnot(None))
        .order_by(gears_models.Gear.id)
        .with_for_update()
    )
    return list(db.scalars(stmt))


def delete_all_strava_gear_for_user(user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of every Strava-linked gear a user has, recording each as deleted.

    Args:
        user_id: Owner user ID.
        db: Database session.
    """
    core_sync.record_deletions(db, gears_models.GearDeletion, user_id, lock_strava_gear_for_user(user_id, db))
    db.execute(
        delete(gears_models.Gear).where(
            gears_models.Gear.user_id == user_id,
            gears_models.Gear.strava_gear_id.isnot(None),
        )
    )
    db.flush()


def list_changed_gears(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[gears_schema.GearRead]:
    """Retrieve a page of a user's gears changed after a position, oldest change first.

    Args:
        user_id: Owner user ID.
        after: Return gears strictly after this ``(updated_at, id)``; None from the first.
        until: Return only gears changed before this instant.
        limit: The most gears to return.
        db: Database session.

    Returns:
        The gears, in ``(updated_at, id)`` order.
    """
    rows = core_sync.changed_rows(
        db, gears_models.Gear, gears_models.Gear.user_id, gears_models.Gear.id, user_id, after, until, limit
    )
    return [gears_serializers.to_read_schema(gear) for gear in rows]


def list_gear_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Retrieve a page of a user's deleted gears after a position, oldest deletion first.

    Args:
        user_id: Owner user ID.
        after: Return deletions strictly after this ``(deleted_at, id)``; None from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    rows = core_sync.deleted_rows(db, gears_models.GearDeletion, user_id, after, until, limit)
    return [core_sync.Deletion("gear", row.record_id, row.deleted_at, (row.deleted_at, row.id)) for row in rows]


def prune_gear_deletions(before: datetime, db: Session) -> int:
    """Delete the gear tombstones older than an instant.

    Args:
        before: Tombstones of deletions before this instant are removed.
        db: Database session; the caller commits.

    Returns:
        How many were removed.
    """
    return core_sync.prune_tombstones(db, gears_models.GearDeletion, before)
