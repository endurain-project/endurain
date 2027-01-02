"""CRUD operations for the training effort of activities, and the training load settings and daily loads of users."""

import uuid
from collections.abc import Collection, Mapping
from datetime import date, datetime

from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.contracts as training_load_contracts
import modules.training.training_load.models as training_load_models
import modules.training.training_load.schema as training_load_schema

_Model = training_load_models.TrainingActivityEffort


def _to_effort(row: training_load_models.TrainingActivityEffort) -> activity_streams_contracts.TrainingEffort:
    """Return the effort a row stores."""
    return activity_streams_contracts.TrainingEffort(
        hr_min_bpm=row.hr_min_bpm,
        hr_seconds=None if row.hr_seconds is None else tuple(row.hr_seconds),
        normalized_graded_speed=row.normalized_graded_speed,
        moving_seconds=row.moving_seconds,
        hr_graded_meters=None if row.hr_graded_meters is None else tuple(row.hr_graded_meters),
        hr_moving_seconds=None if row.hr_moving_seconds is None else tuple(row.hr_moving_seconds),
        recorded_seconds=row.recorded_seconds,
        hr_rejected=row.hr_rejected,
        samples_stored_at=row.samples_stored_at,
    )


def get_efforts(
    activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.TrainingEffort]:
    """Return the stored efforts of several activities.

    Args:
        activity_ids: The activities to read.
        db: Database session.

    Returns:
        The effort of each activity that has one; an activity without a row is absent.
    """
    if not activity_ids:
        return {}
    rows = db.execute(select(_Model).where(_Model.activity_id.in_(activity_ids))).scalars().all()
    return {row.activity_id: _to_effort(row) for row in rows}


def get_current_efforts(
    activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.TrainingEffort]:
    """Return the stored efforts of several activities that the current ``EFFORT_VERSION`` or later computed.

    Args:
        activity_ids: The activities to read.
        db: Database session.

    Returns:
        The effort of each activity that has one; an activity without a row, or with one of an older version, is
        absent.
    """
    if not activity_ids:
        return {}
    stmt = select(_Model).where(
        _Model.activity_id.in_(activity_ids), _Model.effort_version >= training_load_constants.EFFORT_VERSION
    )
    return {row.activity_id: _to_effort(row) for row in db.execute(stmt).scalars()}


def upsert_effort(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    effort: activity_streams_contracts.TrainingEffort,
    db: Session,
) -> None:
    """Store an activity's effort, replacing the one it has, stamped with the current ``EFFORT_VERSION``.

    The effort's ``samples_stored_at`` is stored with it, so the row is known to be computed from those samples.

    Args:
        activity_id: The activity.
        user_id: Its owner.
        effort: The effort to store.
        db: Database session.
    """
    values = {
        "user_id": user_id,
        "hr_min_bpm": effort.hr_min_bpm,
        "hr_seconds": None if effort.hr_seconds is None else list(effort.hr_seconds),
        "normalized_graded_speed": effort.normalized_graded_speed,
        "moving_seconds": effort.moving_seconds,
        "hr_graded_meters": None if effort.hr_graded_meters is None else list(effort.hr_graded_meters),
        "hr_moving_seconds": None if effort.hr_moving_seconds is None else list(effort.hr_moving_seconds),
        "recorded_seconds": effort.recorded_seconds,
        "hr_rejected": effort.hr_rejected,
        "effort_version": training_load_constants.EFFORT_VERSION,
        "samples_stored_at": effort.samples_stored_at,
    }
    stmt = postgresql.insert(_Model).values(activity_id=activity_id, **values)
    db.execute(stmt.on_conflict_do_update(index_elements=[_Model.activity_id], set_=values))


def delete_effort(activity_id: uuid.UUID, db: Session) -> None:
    """Delete an activity's effort; nothing happens when it has none.

    Args:
        activity_id: The activity.
        db: Database session.
    """
    db.execute(delete(_Model).where(_Model.activity_id == activity_id))


def list_current_effort_ids(stamps: Mapping[uuid.UUID, datetime], db: Session) -> set[uuid.UUID]:
    """Return which activities have a current effort.

    An effort is current when the current ``EFFORT_VERSION`` or later computed it from the samples stored at the given
    time. An effort computed from samples that were replaced since, or one with no stamp, is not current.

    Args:
        stamps: When each activity's samples were stored, by activity.
        db: Database session.

    Returns:
        The activities whose effort is current.
    """
    if not stamps:
        return set()
    stmt = select(_Model.activity_id, _Model.samples_stored_at).where(
        _Model.activity_id.in_(stamps.keys()), _Model.effort_version >= training_load_constants.EFFORT_VERSION
    )
    return {activity_id for activity_id, stored_at in db.execute(stmt) if stored_at == stamps[activity_id]}


def _select_settings(user_id: uuid.UUID, db: Session) -> training_load_models.TrainingLoadSettings:
    """Select a user's training load settings as an ORM row.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The settings ORM row.

    Raises:
        NotFoundError: If the user has no settings.
    """
    settings = training_load_models.TrainingLoadSettings
    row = db.execute(select(settings).where(settings.user_id == user_id)).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError("Training load settings not found")
    return row


def get_settings(user_id: uuid.UUID, db: Session) -> training_load_schema.TrainingLoadSettingsRead:
    """Return a user's training load settings.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The settings.

    Raises:
        NotFoundError: If the user has no settings.
    """
    return training_load_schema.TrainingLoadSettingsRead.model_validate(_select_settings(user_id, db))


def settings_exist(user_id: uuid.UUID, db: Session) -> bool:
    """Report whether a user has training load settings.

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        True when the user has settings.
    """
    settings = training_load_models.TrainingLoadSettings
    return bool(db.execute(select(select(settings.id).where(settings.user_id == user_id).exists())).scalar())


def create_settings(user_id: uuid.UUID, db: Session) -> training_load_schema.TrainingLoadSettingsRead:
    """Stage the default training load settings of a user (flushed, not committed).

    Args:
        user_id: The ID of the user.
        db: Database session.

    Returns:
        The staged settings, with no sport measured by heart rate first.
    """
    row = training_load_models.TrainingLoadSettings(user_id=user_id)
    db.add(row)
    db.flush()
    db.refresh(row)
    return training_load_schema.TrainingLoadSettingsRead.model_validate(row)


def update_settings(
    user_id: uuid.UUID, data: training_load_schema.TrainingLoadSettingsUpdate, db: Session, *, if_match: str
) -> training_load_schema.TrainingLoadSettingsRead:
    """Stage the replacement of a user's training load settings (flushed, not committed).

    Args:
        user_id: The ID of the user.
        data: The new settings.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings.

    Raises:
        NotFoundError: If the user has no settings.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = _select_settings(user_id, db)
    core_etag.require_if_match(if_match, row.version, "training load settings")
    row.heart_rate_first_sports = [sport.value for sport in data.heart_rate_first_sports]
    db.flush()
    db.refresh(row)
    return training_load_schema.TrainingLoadSettingsRead.model_validate(row)


_Day = training_load_models.TrainingLoadDay
_DayType = training_load_models.TrainingLoadDayType
_Computation = training_load_models.TrainingLoadComputation


def create_computation(user_id: uuid.UUID, db: Session) -> None:
    """Stage the computation row of a new user, current since a user without activities has no load.

    Args:
        user_id: The new user.
        db: The session the row is staged in.
    """
    db.add(_Computation(user_id=user_id, requested_version=1, computed_version=1, computed_at=func.now()))


def get_computation(user_id: uuid.UUID, db: Session) -> training_load_contracts.LoadComputation | None:
    """Return whether a user's stored daily loads are current.

    Args:
        user_id: The user.
        db: The database session.

    Returns:
        The computation, or ``None`` for a user without a row.
    """
    row = db.get(_Computation, user_id, populate_existing=True)
    if row is None:
        return None
    return training_load_contracts.LoadComputation(
        requested_version=row.requested_version, computed_version=row.computed_version, computed_at=row.computed_at
    )


def request_recompute(user_id: uuid.UUID, db: Session) -> None:
    """Stage a change of what a user's loads read, so their stored daily loads are pending.

    Every user has a row from their creation on; a user without one is gone, and nothing is staged.

    Args:
        user_id: The user whose loads changed.
        db: The session the request is staged in.
    """
    db.execute(
        update(_Computation)
        .where(_Computation.user_id == user_id)
        .values(requested_version=_Computation.requested_version + 1)
        .execution_options(synchronize_session=False)
    )


def mark_computed(user_id: uuid.UUID, version: int, db: Session) -> bool:
    """Stage that a user's stored daily loads were computed at a version, unless a newer one is stored already.

    Takes the row's lock, so it runs before the days are written: of two recomputes, the one with the older version
    writes nothing.

    Args:
        user_id: The user.
        version: The ``requested_version`` read before the inputs were.
        db: The session the change is staged in.

    Returns:
        Whether the version was marked; False when the stored days are of a newer one, or the user has no row.
    """
    stmt = (
        update(_Computation)
        .where(
            _Computation.user_id == user_id,
            or_(_Computation.computed_version.is_(None), _Computation.computed_version <= version),
        )
        .values(computed_version=version, computed_at=func.now())
        .execution_options(synchronize_session=False)
    )
    return core_database.rowcount(db, stmt) == 1


def replace_days(
    user_id: uuid.UUID,
    loads: Mapping[date, float],
    by_type: Mapping[date, Mapping[activity_constants.ActivityType, float]],
    db: Session,
) -> None:
    """Stage a user's daily loads: the changed ones are written and the days and types not given are dropped.

    A stored load that is the one given is not written, so a recompute that changes nothing writes nothing. The types of
    a day are compared on their own, as they can change while its load does not.

    Args:
        user_id: The user.
        loads: The load of every day that has one.
        by_type: The load of each activity type of those days.
        db: The session the change is staged in.
    """
    stored = get_daily_loads(user_id, None, db)
    gone = [day for day in stored if day not in loads]
    if gone:
        db.execute(delete(_Day).where(_Day.user_id == user_id, _Day.date.in_(gone)))
    changed = [
        {"user_id": user_id, "date": day, "load": load} for day, load in loads.items() if stored.get(day) != load
    ]
    if changed:
        stmt = postgresql.insert(_Day).values(changed)
        db.execute(
            stmt.on_conflict_do_update(index_elements=[_Day.user_id, _Day.date], set_={"load": stmt.excluded.load})
        )
    stored_types = get_loads_by_type(user_id, None, None, db)
    gone_types = [
        (day, activity_type.stored)
        for day, types in stored_types.items()
        for activity_type in types
        if activity_type not in by_type.get(day, {})
    ]
    if gone_types:
        db.execute(
            delete(_DayType).where(
                _DayType.user_id == user_id, tuple_(_DayType.date, _DayType.activity_type).in_(gone_types)
            )
        )
    changed_types = [
        {"user_id": user_id, "date": day, "activity_type": activity_type.stored, "load": load}
        for day, types in by_type.items()
        for activity_type, load in types.items()
        if stored_types.get(day, {}).get(activity_type) != load
    ]
    if changed_types:
        type_stmt = postgresql.insert(_DayType)
        # The rows are passed beside the statement: as its values, a long history would exceed the 65535 parameters
        # PostgreSQL takes in one.
        db.execute(
            type_stmt.on_conflict_do_update(
                index_elements=[_DayType.user_id, _DayType.date, _DayType.activity_type],
                set_={"load": type_stmt.excluded.load},
            ),
            changed_types,
        )


def get_daily_loads(user_id: uuid.UUID, end: date | None, db: Session) -> dict[date, float]:
    """Return a user's stored daily loads up to a day.

    Args:
        user_id: The user.
        end: The last day read, or ``None`` for every day.
        db: The database session.

    Returns:
        The load of each stored day.
    """
    stmt = select(_Day.date, _Day.load).where(_Day.user_id == user_id)
    if end is not None:
        stmt = stmt.where(_Day.date <= end)
    return {day: load for day, load in db.execute(stmt)}


def get_loads_by_type(
    user_id: uuid.UUID, start: date | None, end: date | None, db: Session
) -> dict[date, dict[activity_constants.ActivityType, float]]:
    """Return the stored load of each activity type of a user's days.

    Args:
        user_id: The user.
        start: The first day read, or ``None`` for no first day.
        end: The last day read, or ``None`` for no last day.
        db: The database session.

    Returns:
        The load of each type of each stored day; a day without any is absent.
    """
    stmt = select(_DayType.date, _DayType.activity_type, _DayType.load).where(_DayType.user_id == user_id)
    if start is not None:
        stmt = stmt.where(_DayType.date >= start)
    if end is not None:
        stmt = stmt.where(_DayType.date <= end)
    by_type: dict[date, dict[activity_constants.ActivityType, float]] = {}
    for day, activity_type, load in db.execute(stmt):
        by_type.setdefault(day, {})[activity_constants.ActivityType.from_stored(activity_type)] = load
    return by_type


def list_due_user_ids(refreshed_before: datetime, limit: int, db: Session) -> list[uuid.UUID]:
    """List the users whose stored daily loads are pending, then those last computed before a time.

    Args:
        refreshed_before: The users computed before it are listed after the pending ones.
        limit: The most users listed.
        db: The database session.

    Returns:
        The user ids, pending ones first, each group oldest computed first.
    """
    pending = or_(
        _Computation.computed_version.is_(None), _Computation.computed_version < _Computation.requested_version
    )
    stmt = (
        select(_Computation.user_id)
        .where(or_(pending, _Computation.computed_at < refreshed_before))
        .order_by(pending.desc(), _Computation.computed_at.asc().nulls_first(), _Computation.user_id)
        .limit(limit)
    )
    return list(db.scalars(stmt))
