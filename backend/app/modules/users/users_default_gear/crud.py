"""CRUD operations for user default gear."""

import uuid
from collections.abc import Collection

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.gears.gear.schema as gears_schema
import modules.users.users_default_gear.models as users_default_gear_models
import modules.users.users_default_gear.schema as users_default_gear_schema
import modules.users.users_default_gear.serializers as users_default_gear_serializers


def _select_by_user_id(
    user_id: uuid.UUID, db: Session, *, for_update: bool = False
) -> users_default_gear_models.UsersDefaultGear | None:
    """Select a user's default gear ORM row.

    Args:
        user_id: The ID of the user.
        db: Database session.
        for_update: Whether to lock the row for a write.

    Returns:
        The ORM row, or None if the user has none.
    """
    stmt = select(users_default_gear_models.UsersDefaultGear).where(
        users_default_gear_models.UsersDefaultGear.user_id == user_id
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.execute(stmt).scalar_one_or_none()


def _bump_version(default_gear_id: uuid.UUID, db: Session) -> None:
    """Stage moving the version of default gear settings whose assignments changed.

    A change of the assignments alone does not write the settings row, so the ORM would not move its version.

    Args:
        default_gear_id: The settings.
        db: Database session.
    """
    db.execute(
        sa_update(users_default_gear_models.UsersDefaultGear)
        .where(users_default_gear_models.UsersDefaultGear.id == default_gear_id)
        .values(version=users_default_gear_models.UsersDefaultGear.version + 1)
        .execution_options(synchronize_session=False)
    )


def get_user_default_gear_by_user_id(
    user_id: uuid.UUID,
    db: Session,
) -> users_default_gear_schema.UserDefaultGearRead | None:
    """Retrieve default gear settings for a specific user.

    Args:
        user_id: The ID of the user to fetch settings for.
        db: Database session.

    Returns:
        The default gear settings, or None if not found.
    """
    db_default_gear = _select_by_user_id(user_id, db)
    return users_default_gear_serializers.to_read_schema(db_default_gear) if db_default_gear else None


def get_user_default_gear_for_update(
    user_id: uuid.UUID,
    db: Session,
) -> users_default_gear_schema.UserDefaultGearRead | None:
    """Retrieve a user's default gear settings, locked against another write until the transaction ends.

    Args:
        user_id: The ID of the user to fetch settings for.
        db: Database session.

    Returns:
        The default gear settings, or None if not found.
    """
    db_default_gear = _select_by_user_id(user_id, db, for_update=True)
    return users_default_gear_serializers.to_read_schema(db_default_gear) if db_default_gear else None


def get_default_gear_ids(user_id: uuid.UUID, activity_type: int, db: Session) -> list[uuid.UUID]:
    """Return the gear a user's new activity of a type gets by default.

    Args:
        user_id: The user.
        activity_type: The stored activity type.
        db: Database session.

    Returns:
        The gear ids, in id order; empty when the type has no default gear.
    """
    stmt = (
        select(users_default_gear_models.UsersDefaultGearAssignment.gear_id)
        .join(
            users_default_gear_models.UsersDefaultGear,
            users_default_gear_models.UsersDefaultGear.id
            == users_default_gear_models.UsersDefaultGearAssignment.default_gear_id,
        )
        .where(
            users_default_gear_models.UsersDefaultGear.user_id == user_id,
            users_default_gear_models.UsersDefaultGearAssignment.activity_type == activity_type,
        )
        .order_by(users_default_gear_models.UsersDefaultGearAssignment.gear_id)
    )
    return list(db.scalars(stmt).all())


def create_user_default_gear(
    user_id: uuid.UUID,
    db: Session,
) -> users_default_gear_schema.UserDefaultGearRead:
    """Stage empty default gear settings for a user (flushed, not committed).

    Args:
        user_id: The ID of the user to create settings for.
        db: Database session.

    Returns:
        The created default gear settings.

    Raises:
        ConflictError: If settings already exist for the user.
    """
    db_default_gear = users_default_gear_models.UsersDefaultGear(user_id=user_id)
    try:
        db.add(db_default_gear)
        db.flush()
        db.refresh(db_default_gear)
    except IntegrityError as err:
        raise core_exceptions.ConflictError("Default gear settings already exist for this user") from err

    return users_default_gear_serializers.to_read_schema(db_default_gear)


def edit_user_default_gear(
    user_default_gear: users_default_gear_schema.UserDefaultGearUpdate,
    user_id: uuid.UUID,
    db: Session,
    *,
    if_match: str,
) -> users_default_gear_schema.UserDefaultGearRead:
    """Stage replacing the default gear of the listed activity types (flushed, not committed).

    Performs no check on the gears: that is decided by
    :mod:`modules.users.users_default_gear.service`. The version moves only when the gear changes.

    Args:
        user_default_gear: The new default gear of each listed activity type.
        user_id: The ID of the user.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated default gear settings.

    Raises:
        NotFoundError: If the user has no default gear settings.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    db_default_gear = _select_by_user_id(user_id, db, for_update=True)
    if db_default_gear is None:
        raise core_exceptions.NotFoundError("User default gear not found")
    core_etag.require_if_match(if_match, db_default_gear.version, "default gear")

    wanted = {
        (assignment.activity_type.stored, gear_id)
        for assignment in user_default_gear.assignments
        for gear_id in assignment.gear_ids
    }
    edited_types = {assignment.activity_type.stored for assignment in user_default_gear.assignments}
    current = {(row.activity_type, row.gear_id): row for row in db_default_gear.assignments}
    kept = {key: row for key, row in current.items() if key[0] not in edited_types or key in wanted}
    added = [
        users_default_gear_models.UsersDefaultGearAssignment(activity_type=activity_type, gear_id=gear_id)
        for activity_type, gear_id in sorted(wanted - kept.keys())
    ]
    if added or len(kept) != len(current):
        db_default_gear.assignments = [*kept.values(), *added]
        db.flush()
        _bump_version(db_default_gear.id, db)
    db.flush()
    db.refresh(db_default_gear)

    return users_default_gear_serializers.to_read_schema(db_default_gear)


def add_assignments(user_id: uuid.UUID, additions: Collection[tuple[int, uuid.UUID]], db: Session) -> None:
    """Stage adding gear to a user's default gear settings (flushed, not committed).

    Performs no check on the gears: that is decided by :mod:`modules.users.users_default_gear.service`. The version
    moves when anything is added, and only then.

    Args:
        user_id: The ID of the user.
        additions: The ``(activity type, gear id)`` pairs to add, none already assigned.
        db: Database session.

    Raises:
        NotFoundError: If the user has no default gear settings.
    """
    db_default_gear = _select_by_user_id(user_id, db, for_update=True)
    if db_default_gear is None:
        raise core_exceptions.NotFoundError("User default gear not found")
    if not additions:
        return
    db_default_gear.assignments = [
        *db_default_gear.assignments,
        *(
            users_default_gear_models.UsersDefaultGearAssignment(activity_type=activity_type, gear_id=gear_id)
            for activity_type, gear_id in additions
        ),
    ]
    db.flush()
    _bump_version(db_default_gear.id, db)
    db.flush()
    db.refresh(db_default_gear)


def count_assignments_refusing_gear_type(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    gear_type: gears_schema.GearType,
    same_type_gear_ids: Collection[uuid.UUID],
    db: Session,
) -> int:
    """Count a user's default gear assignments of a gear that would not take it as another gear type.

    Such an assignment's activity type does not take the gear type, or that activity type already has another default
    gear of that type.

    Args:
        gear_id: The gear.
        user_id: Owner user ID.
        gear_type: The gear type the gear would become.
        same_type_gear_ids: The user's other gears of that type.
        db: Database session.

    Returns:
        How many of the gear's default gear assignments would not take it.
    """
    assignment = users_default_gear_models.UsersDefaultGearAssignment
    taking = [activity_type.stored for activity_type in activity_constants.activity_types_taking_gear_type(gear_type)]
    other = aliased(assignment)
    holds_same_type = exists().where(
        other.default_gear_id == assignment.default_gear_id,
        other.activity_type == assignment.activity_type,
        other.gear_id.in_(same_type_gear_ids),
    )
    stmt = (
        select(func.count())
        .select_from(assignment)
        .join(
            users_default_gear_models.UsersDefaultGear,
            users_default_gear_models.UsersDefaultGear.id == assignment.default_gear_id,
        )
        .where(
            assignment.gear_id == gear_id,
            users_default_gear_models.UsersDefaultGear.user_id == user_id,
            or_(assignment.activity_type.not_in(taking), holds_same_type),
        )
    )
    return db.scalar(stmt) or 0


def clear_gears(gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage unassigning gears from a user's default gear settings.

    The gear foreign keys drop an assignment when the gear is deleted, but they do not touch ``version``, so this
    deletes the assignments and moves the version itself. It changes nothing, version included, when no assignment
    names one of the gears.

    Args:
        gear_ids: The gears being removed.
        user_id: The owning user ID.
        db: Database session.
    """
    if not gear_ids:
        return
    # The settings row is locked before its assignments, the order an edit of the default gear takes them in.
    default_gear_id = db.scalar(
        select(users_default_gear_models.UsersDefaultGear.id)
        .where(users_default_gear_models.UsersDefaultGear.user_id == user_id)
        .with_for_update()
    )
    if default_gear_id is None:
        return
    deleted = db.execute(
        delete(users_default_gear_models.UsersDefaultGearAssignment)
        .where(
            users_default_gear_models.UsersDefaultGearAssignment.default_gear_id == default_gear_id,
            users_default_gear_models.UsersDefaultGearAssignment.gear_id.in_(gear_ids),
        )
        .returning(users_default_gear_models.UsersDefaultGearAssignment.gear_id)
        .execution_options(synchronize_session=False)
    ).all()
    if deleted:
        _bump_version(default_gear_id, db)
    db.flush()
