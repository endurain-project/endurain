"""CRUD operations for training zone sets."""

import uuid

from sqlalchemy import Select, case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.models as training_zones_models
import modules.training.training_zones.schema as training_zones_schema
import modules.training.training_zones.serializers as training_zones_serializers

_Model = training_zones_models.TrainingZoneSet

#: The unique indexes that hold one set per user, kind and sport.
_ONE_SET_PER_SPORT_INDEXES = frozenset({"uq_training_zone_sets_sport", "uq_training_zone_sets_all_sports"})


def _is_duplicate_set(err: IntegrityError) -> bool:
    """Whether an integrity error is a second set for the same kind and sport.

    Args:
        err: The integrity error raised by the flush.

    Returns:
        True for a violation of one of the one-set-per-sport indexes; False for anything else.
    """
    constraint = core_database.violated_constraint(err)
    if constraint is not None:
        return constraint in _ONE_SET_PER_SPORT_INDEXES
    return "unique" in str(err.orig).lower()


def _flush_zone_set(db: Session) -> None:
    """Flush a staged zone set, turning a clash with another set of the user's into a conflict.

    The database enforces one set per user, kind and sport, so two concurrent requests cannot both succeed. Any
    other integrity error is raised as it is.

    Args:
        db: Database session holding the staged zone set.

    Raises:
        ConflictError: If the user already has a set for this kind and sport.
    """
    try:
        db.flush()
    except IntegrityError as err:
        if _is_duplicate_set(err):
            raise core_exceptions.ConflictError("Zones for this kind and sport already exist") from err
        raise


def _select_zone_set(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session) -> _Model:
    """Select one of a user's zone sets as an ORM row.

    Args:
        user_id: The ID of the user.
        zone_set_id: The ID of the set.
        db: Database session.

    Returns:
        The zone set ORM row.

    Raises:
        NotFoundError: If the user has no such set.
    """
    stmt = select(_Model).where(_Model.user_id == user_id, _Model.id == zone_set_id)
    row = db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError("Training zone set not found")

    return row


def _ordered[*Ts](stmt: Select[*Ts]) -> Select[*Ts]:
    """Order a zone sets statement by kind, then sport (all sports first).

    Args:
        stmt: The statement to order.

    Returns:
        The ordered statement.
    """
    return stmt.order_by(_Model.kind, _Model.sport.nulls_first(), _Model.id)


def get_zone_sets_page(
    user_id: uuid.UUID,
    db: Session,
    kind: training_zones_constants.ZoneKind | None = None,
    *,
    limit: int,
    offset: int,
) -> list[training_zones_schema.TrainingZoneSetRead]:
    """Retrieve one window of a user's zone sets.

    Args:
        user_id: The ID of the user.
        db: Database session.
        kind: Optional filter by kind.
        limit: The most sets to return.
        offset: How many matching sets to skip.

    Returns:
        The sets in the window.
    """
    stmt = select(_Model).where(_Model.user_id == user_id)
    if kind is not None:
        stmt = stmt.where(_Model.kind == kind)
    stmt = _ordered(stmt).limit(limit).offset(offset)
    return [training_zones_serializers.to_read_schema(row) for row in db.execute(stmt).scalars().all()]


def count_zone_sets(user_id: uuid.UUID, db: Session, kind: training_zones_constants.ZoneKind | None = None) -> int:
    """Count a user's zone sets, optionally of one kind.

    Args:
        user_id: The ID of the user.
        db: Database session.
        kind: Optional filter by kind.

    Returns:
        The number of matching sets.
    """
    stmt = select(func.count(_Model.id)).where(_Model.user_id == user_id)
    if kind is not None:
        stmt = stmt.where(_Model.kind == kind)
    return db.execute(stmt).scalar_one()


def list_zone_sets(user_id: uuid.UUID, db: Session) -> list[training_zones_schema.TrainingZoneSetRead]:
    """Retrieve every zone set of a user, for the profile export.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        All the user's sets.
    """
    stmt = _ordered(select(_Model).where(_Model.user_id == user_id))
    return [training_zones_serializers.to_read_schema(row) for row in db.execute(stmt).scalars().all()]


def get_zone_set(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session) -> training_zones_schema.TrainingZoneSetRead:
    """Retrieve one of a user's zone sets.

    Args:
        user_id: The ID of the user.
        zone_set_id: The ID of the set.
        db: Database session.

    Returns:
        The set.

    Raises:
        NotFoundError: If the user has no such set.
    """
    return training_zones_serializers.to_read_schema(_select_zone_set(user_id, zone_set_id, db))


def create_zone_set(
    user_id: uuid.UUID, data: training_zones_schema.TrainingZoneSetCreate, db: Session
) -> training_zones_schema.TrainingZoneSetRead:
    """Stage a new zone set (flushed, not committed).

    Args:
        user_id: The ID of the user.
        data: The set to create.
        db: Database session.

    Returns:
        The created set.

    Raises:
        ConflictError: If the user already has a set for this kind and sport.
    """
    row = _Model(
        user_id=user_id,
        kind=data.kind,
        sport=data.sport,
        method=data.method,
        edges_percent=list(data.edges_percent),
    )
    db.add(row)
    _flush_zone_set(db)
    db.refresh(row)

    return training_zones_serializers.to_read_schema(row)


def replace_zone_set(
    user_id: uuid.UUID,
    zone_set_id: uuid.UUID,
    data: training_zones_schema.TrainingZoneSetReplace,
    db: Session,
    *,
    if_match: str,
) -> training_zones_schema.TrainingZoneSetRead:
    """Stage the replacement of a user's zone set method and edges (flushed, not committed).

    Args:
        user_id: The ID of the user who owns the set.
        zone_set_id: The set to replace.
        data: The method and edges the set takes.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The replaced set.

    Raises:
        NotFoundError: If the user has no such set.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_zone_set(user_id, zone_set_id, db)
    core_etag.require_if_match(if_match, row.version, "training zone set")

    row.method = data.method
    row.edges_percent = list(data.edges_percent)

    db.flush()
    db.refresh(row)

    return training_zones_serializers.to_read_schema(row)


def delete_zone_set(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's zone set (flushed, not committed).

    Args:
        user_id: The ID of the user who owns the set.
        zone_set_id: The ID of the set to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition, checked against the very row that is deleted.

    Raises:
        NotFoundError: If the user has no such set.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_zone_set(user_id, zone_set_id, db)
    core_etag.require_if_match(if_match, row.version, "training zone set")
    db.delete(row)
    db.flush()


def zone_set_exists(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session) -> bool:
    """Report whether a user has a zone set.

    Args:
        user_id: The ID of the user.
        zone_set_id: The ID of the set.
        db: Database session.

    Returns:
        True when the user has such a set.
    """
    stmt = select(select(_Model.id).where(_Model.user_id == user_id, _Model.id == zone_set_id).exists())
    return bool(db.execute(stmt).scalar())


def resolve_zone_set(
    user_id: uuid.UUID,
    kind: training_zones_constants.ZoneKind,
    sport: str | None,
    db: Session,
) -> training_zones_schema.TrainingZoneSetRead | None:
    """Return the zone set in force for a kind and sport.

    The set for the sport wins. Without one, heart-rate and power zones fall back to the set for all sports; pace
    zones never do, because a pace threshold is always for a sport. For ``None`` only the set for all sports counts.

    Args:
        user_id: The athlete.
        kind: What the zones divide.
        sport: The sport, or ``None`` for all sports.
        db: Database session.

    Returns:
        The set in force, or ``None`` when the athlete has none in scope.
    """
    stmt = select(_Model).where(_Model.user_id == user_id, _Model.kind == kind)
    if sport is None:
        stmt = stmt.where(_Model.sport.is_(None))
    elif kind is training_zones_constants.ZoneKind.PACE:
        stmt = stmt.where(_Model.sport == sport)
    else:
        stmt = stmt.where(_Model.sport.is_(None) | (_Model.sport == sport))
    stmt = stmt.order_by(case((_Model.sport.is_(None), 1), else_=0)).limit(1)
    row = db.execute(stmt).scalar_one_or_none()
    return training_zones_serializers.to_read_schema(row) if row else None
