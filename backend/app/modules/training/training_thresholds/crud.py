"""CRUD operations for training thresholds."""

import uuid
from datetime import date

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.models as training_thresholds_models
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_thresholds.serializers as training_thresholds_serializers

_Model = training_thresholds_models.TrainingThreshold


def _flush_threshold(db: Session) -> None:
    """Flush a staged threshold, turning a clash with another value of the user's into a conflict.

    The database enforces one value per user, metric, sport and date, so two concurrent requests cannot both
    succeed.

    Args:
        db: Database session holding the staged threshold.

    Raises:
        ConflictError: If the user already has a value for this threshold, sport and date.
    """
    try:
        db.flush()
    except IntegrityError as err:
        raise core_exceptions.ConflictError("A value for this threshold, sport and date already exists") from err


def _select_threshold(user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session) -> _Model:
    """Select one of a user's threshold values as an ORM row.

    Args:
        user_id: The ID of the user.
        threshold_id: The ID of the value.
        db: Database session.

    Returns:
        The threshold ORM row.

    Raises:
        NotFoundError: If the user has no such value.
    """
    stmt = select(_Model).where(_Model.user_id == user_id, _Model.id == threshold_id)
    row = db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError("Training threshold not found")

    return row


def _ordered[*Ts](stmt: Select[*Ts]) -> Select[*Ts]:
    """Order a thresholds statement by metric, then sport (all sports first), then newest date first.

    Args:
        stmt: The statement to order.

    Returns:
        The ordered statement.
    """
    return stmt.order_by(_Model.metric, _Model.sport.nulls_first(), _Model.effective_from.desc(), _Model.id)


def get_thresholds_page(
    user_id: uuid.UUID,
    db: Session,
    metric: training_thresholds_constants.ThresholdMetric | None = None,
    *,
    limit: int,
    offset: int,
) -> list[training_thresholds_schema.TrainingThresholdRead]:
    """Retrieve one window of a user's threshold values.

    Args:
        user_id: The ID of the user.
        db: Database session.
        metric: Optional filter by metric.
        limit: The most values to return.
        offset: How many matching values to skip.

    Returns:
        The values in the window.
    """
    stmt = select(_Model).where(_Model.user_id == user_id)
    if metric is not None:
        stmt = stmt.where(_Model.metric == metric)
    stmt = _ordered(stmt).limit(limit).offset(offset)
    return [training_thresholds_serializers.to_read_schema(row) for row in db.execute(stmt).scalars().all()]


def count_thresholds(
    user_id: uuid.UUID, db: Session, metric: training_thresholds_constants.ThresholdMetric | None = None
) -> int:
    """Count a user's threshold values, optionally of one metric.

    Args:
        user_id: The ID of the user.
        db: Database session.
        metric: Optional filter by metric.

    Returns:
        The number of matching values.
    """
    stmt = select(func.count(_Model.id)).where(_Model.user_id == user_id)
    if metric is not None:
        stmt = stmt.where(_Model.metric == metric)
    return db.execute(stmt).scalar_one()


def list_thresholds(user_id: uuid.UUID, db: Session) -> list[training_thresholds_schema.TrainingThresholdRead]:
    """Retrieve every threshold value of a user, for the profile export.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        All the user's values.
    """
    stmt = _ordered(select(_Model).where(_Model.user_id == user_id))
    return [training_thresholds_serializers.to_read_schema(row) for row in db.execute(stmt).scalars().all()]


def get_threshold(
    user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session
) -> training_thresholds_schema.TrainingThresholdRead:
    """Retrieve one of a user's threshold values.

    Args:
        user_id: The ID of the user.
        threshold_id: The ID of the value.
        db: Database session.

    Returns:
        The value.

    Raises:
        NotFoundError: If the user has no such value.
    """
    return training_thresholds_serializers.to_read_schema(_select_threshold(user_id, threshold_id, db))


def create_threshold(
    user_id: uuid.UUID, data: training_thresholds_schema.TrainingThresholdCreate, db: Session
) -> training_thresholds_schema.TrainingThresholdRead:
    """Stage a new threshold value (flushed, not committed).

    Args:
        user_id: The ID of the user.
        data: The value to create.
        db: Database session.

    Returns:
        The created value.

    Raises:
        ConflictError: If the user already has a value for this threshold, sport and date.
    """
    row = _Model(
        user_id=user_id,
        metric=data.metric,
        sport=data.sport,
        value=data.value,
        effective_from=data.effective_from,
    )
    db.add(row)
    _flush_threshold(db)
    db.refresh(row)

    return training_thresholds_serializers.to_read_schema(row)


def update_threshold(
    user_id: uuid.UUID,
    threshold_id: uuid.UUID,
    data: training_thresholds_schema.TrainingThresholdUpdate,
    db: Session,
    *,
    if_match: str,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Stage a partial update of a user's threshold value (flushed, not committed).

    Args:
        user_id: The ID of the user who owns the value.
        threshold_id: The value to update.
        data: The fields to change; the ones left out keep their stored value.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated value.

    Raises:
        NotFoundError: If the user has no such value.
        ConflictError: If the new date matches another of the user's values for the threshold and sport.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_threshold(user_id, threshold_id, db)
    core_etag.require_if_match(if_match, row.version, "training threshold")

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(row, field, value)

    _flush_threshold(db)
    db.refresh(row)

    return training_thresholds_serializers.to_read_schema(row)


def delete_threshold(user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's threshold value (flushed, not committed).

    Args:
        user_id: The ID of the user who owns the value.
        threshold_id: The ID of the value to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition, checked against the very row that is deleted.

    Raises:
        NotFoundError: If the user has no such value.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_threshold(user_id, threshold_id, db)
    core_etag.require_if_match(if_match, row.version, "training threshold")
    db.delete(row)
    db.flush()


def threshold_exists(user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session) -> bool:
    """Report whether a user has a threshold value.

    Args:
        user_id: The ID of the user.
        threshold_id: The ID of the value.
        db: Database session.

    Returns:
        True when the user has such a value.
    """
    stmt = select(select(_Model.id).where(_Model.user_id == user_id, _Model.id == threshold_id).exists())
    return bool(db.execute(stmt).scalar())


def resolve_entered(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date,
    db: Session,
) -> training_thresholds_schema.TrainingThresholdRead | None:
    """Return the recorded value of a threshold in force on a date.

    The first of these that has a value wins:

    1. the latest value for the sport that took effect on or before the date;
    2. the latest value for all sports that took effect on or before the date;
    3. the earliest value for the sport;
    4. the earliest value for all sports.

    A value for a sport therefore never changes the value in force on dates before it. A date earlier than every
    value takes the earliest one, so a value recorded today still covers older activities. For ``None`` only the
    values for all sports count.

    Args:
        user_id: The athlete.
        metric: The threshold.
        sport: The sport, or ``None`` for the value for all sports.
        on_date: The local date.
        db: Database session.

    Returns:
        The value in force, or ``None`` when the athlete recorded none in scope.
    """
    in_force = _Model.effective_from <= on_date
    scope = _Model.sport.is_(None) if sport is None else or_(_Model.sport.is_(None), _Model.sport == sport)
    stmt = (
        select(_Model)
        .where(_Model.user_id == user_id, _Model.metric == metric, scope)
        .order_by(
            case((in_force, 0), else_=1),
            case((_Model.sport.is_(None), 1), else_=0),
            case((in_force, _Model.effective_from)).desc().nulls_last(),
            _Model.effective_from,
        )
        .limit(1)
    )
    row = db.execute(stmt).scalar_one_or_none()
    return training_thresholds_serializers.to_read_schema(row) if row else None
