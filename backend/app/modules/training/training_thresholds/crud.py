"""CRUD operations for training thresholds."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import Select, case, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.models as training_thresholds_models
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_thresholds.serializers as training_thresholds_serializers

_Model = training_thresholds_models.TrainingThreshold

#: Advisory-lock namespace of a user's threshold values. Writes of the user's entered values and the detection of
#: their detected ones take it, so neither stages a value from a read the other has since changed.
_THRESHOLDS_LOCK_NAMESPACE = 7307


def lock_user_thresholds(user_id: uuid.UUID, db: Session) -> None:
    """Lock a user's threshold values until the transaction ends.

    Args:
        user_id: The ID of the user.
        db: Database session.
    """
    core_database.lock_user_scope(_THRESHOLDS_LOCK_NAMESPACE, user_id, db)


#: The unique indexes that hold one value per user, metric, sport and date.
_ONE_VALUE_PER_DATE_INDEXES = frozenset({"uq_training_thresholds_sport", "uq_training_thresholds_all_sports"})


def _is_duplicate_value(err: IntegrityError) -> bool:
    """Whether an integrity error is a second value for the same threshold, sport and date.

    Args:
        err: The integrity error raised by the flush.

    Returns:
        True for a violation of one of the one-value-per-date indexes; False for anything else, such as the
        foreign key to an activity deleted since a detected value was computed from it.
    """
    constraint = core_database.violated_constraint(err)
    if constraint is not None:
        return constraint in _ONE_VALUE_PER_DATE_INDEXES
    return "unique" in str(err.orig).lower()


def _flush_threshold(db: Session) -> None:
    """Flush a staged threshold, turning a clash with another value of the user's into a conflict.

    The database enforces one value per user, metric, sport and date, so two concurrent requests cannot both
    succeed. Any other integrity error is raised as it is.

    Args:
        db: Database session holding the staged threshold.

    Raises:
        ConflictError: If the user already has a value for this threshold, sport and date.
    """
    try:
        db.flush()
    except IntegrityError as err:
        if _is_duplicate_value(err):
            raise core_exceptions.ConflictError("A value for this threshold, sport and date already exists") from err
        raise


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


def list_entered_thresholds(user_id: uuid.UUID, db: Session) -> list[training_thresholds_schema.TrainingThresholdRead]:
    """Retrieve every threshold value the user entered, leaving out the detected ones.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The user's entered values.
    """
    stmt = _ordered(
        select(_Model).where(
            _Model.user_id == user_id, _Model.source == training_thresholds_constants.ThresholdSource.ENTERED
        )
    )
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
        source=training_thresholds_constants.ThresholdSource.ENTERED,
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


def delete_detected_from(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: training_thresholds_constants.TrainingSport | None,
    from_date: date,
    db: Session,
) -> int:
    """Stage the deletion of the detected values of a threshold dated on or after a date (flushed, not committed).

    An entered value overrides the detected values it covers. For a sport only that sport's detected values are
    deleted, because the entered value takes precedence over them alone. For ``None`` an entered value for all
    sports covers every sport, so the detected values of every sport and for all sports are deleted.

    Args:
        user_id: The ID of the user.
        metric: The threshold.
        sport: The sport, or ``None`` for all sports.
        from_date: The first day whose detected values are deleted.
        db: Database session.

    Returns:
        How many values were deleted.
    """
    stmt = delete(_Model).where(
        _Model.user_id == user_id,
        _Model.metric == metric,
        _Model.source == training_thresholds_constants.ThresholdSource.DETECTED,
        _Model.effective_from >= from_date,
    )
    if sport is not None:
        stmt = stmt.where(_Model.sport == sport)
    return core_database.rowcount(db, stmt)


def replace_detected(
    user_id: uuid.UUID, detected: Sequence[training_thresholds_contracts.DetectedThreshold], db: Session
) -> int:
    """Stage the user's detected values so they are exactly the given ones (flushed, not committed).

    A value is identified by its metric, sport and date. A stored one that is not wanted is deleted, one whose
    value or activity differs is updated, and a wanted one that is not stored is inserted. Nothing is written when
    nothing differs. The stored detected values are locked until the transaction ends, so deleting an activity
    meanwhile waits instead of removing a value this replacement updates or deletes.

    Args:
        user_id: The ID of the user.
        detected: The detected values the user should have.
        db: Database session.

    Returns:
        How many values were inserted, updated or deleted.

    Raises:
        ConflictError: If a wanted value is on a date for which the user entered a value for the same threshold
            and sport.
    """
    wanted: dict[tuple[str, str | None, date], training_thresholds_contracts.DetectedThreshold] = {
        (row.metric, row.sport, row.effective_from): row for row in detected
    }
    stmt = (
        select(_Model)
        .where(_Model.user_id == user_id, _Model.source == training_thresholds_constants.ThresholdSource.DETECTED)
        .with_for_update()
    )
    stored = {(row.metric, row.sport, row.effective_from): row for row in db.execute(stmt).scalars().all()}
    changed = 0
    for key, row in stored.items():
        target = wanted.get(key)
        if target is None:
            db.delete(row)
            changed += 1
        elif (row.value, row.activity_id) != (target.value, target.activity_id):
            row.value = target.value
            row.activity_id = target.activity_id
            changed += 1
    for key, target in wanted.items():
        if key not in stored:
            db.add(
                _Model(
                    user_id=user_id,
                    metric=target.metric,
                    sport=target.sport,
                    value=target.value,
                    effective_from=target.effective_from,
                    source=training_thresholds_constants.ThresholdSource.DETECTED,
                    activity_id=target.activity_id,
                )
            )
            changed += 1
    if changed:
        _flush_threshold(db)
    return changed


def resolve_recorded(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date,
    db: Session,
) -> training_thresholds_schema.TrainingThresholdRead | None:
    """Return the recorded value of a threshold in force on a date, entered or detected.

    The first of these that has a value wins:

    1. the latest value for the sport that took effect on or before the date;
    2. the latest value for all sports that took effect on or before the date;
    3. the earliest value for the sport;
    4. the earliest value for all sports.

    A value for a sport therefore never changes the value in force on dates before it. A date earlier than every
    value takes the earliest one, so a value recorded today still covers older activities. For ``None`` only the
    values for all sports count.

    A detected value counts like an entered one, with one exception: for a sport, a detected value for that sport
    does not count once the athlete has entered a value for all sports that took effect on or before the date, so
    what the athlete entered wins from its date on, while the detected history before that date still applies.

    Args:
        user_id: The athlete.
        metric: The threshold.
        sport: The sport, or ``None`` for the value for all sports.
        on_date: The local date.
        db: Database session.

    Returns:
        The value in force, or ``None`` when the athlete has none in scope.
    """
    in_force = _Model.effective_from <= on_date
    scope = _Model.sport.is_(None) if sport is None else or_(_Model.sport.is_(None), _Model.sport == sport)
    stmt = select(_Model).where(_Model.user_id == user_id, _Model.metric == metric, scope)
    if sport is not None:
        entered_for_all = aliased(_Model)
        overridden = exists().where(
            entered_for_all.user_id == user_id,
            entered_for_all.metric == metric,
            entered_for_all.sport.is_(None),
            entered_for_all.source == training_thresholds_constants.ThresholdSource.ENTERED,
            entered_for_all.effective_from <= on_date,
        )
        stmt = stmt.where(
            or_(
                _Model.source != training_thresholds_constants.ThresholdSource.DETECTED,
                _Model.sport.is_(None),
                ~overridden,
            )
        )
    stmt = stmt.order_by(
        case((in_force, 0), else_=1),
        case((_Model.sport.is_(None), 1), else_=0),
        case((in_force, _Model.effective_from)).desc().nulls_last(),
        _Model.effective_from,
    ).limit(1)
    row = db.execute(stmt).scalar_one_or_none()
    return training_thresholds_serializers.to_read_schema(row) if row else None
