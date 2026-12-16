"""CRUD operations for the training effort of activities."""

import uuid
from collections.abc import Collection, Mapping
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.models as training_load_models

_Model = training_load_models.TrainingActivityEffort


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
    return {
        row.activity_id: activity_streams_contracts.TrainingEffort(
            hr_min_bpm=row.hr_min_bpm,
            hr_seconds=None if row.hr_seconds is None else tuple(row.hr_seconds),
            graded_speed=row.graded_speed,
            samples_stored_at=row.samples_stored_at,
        )
        for row in rows
    }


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
        "graded_speed": effort.graded_speed,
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
