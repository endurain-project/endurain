"""The operations other modules may call on health steps records.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from datetime import date, datetime

from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_steps.service as health_steps_service
import modules.health.record_crud as health_record_crud
import modules.users.users_profile.contracts as users_profile_contracts


def get_resolved_health_steps(user_id: uuid.UUID, day: date, db: Session) -> health_steps_schema.HealthStepsRead | None:
    """Return the steps record that gives a day's value, or ``None``.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for the day.
    """
    return health_steps_service.get_resolved_health_steps(user_id, day, db)


def get_health_steps_by_date(user_id: uuid.UUID, day: str, db: Session) -> health_steps_schema.HealthStepsRead | None:
    """Return the steps record that gives a day's value, or ``None``.

    Args:
        user_id: The record's owner.
        day: The day, as ``YYYY-MM-DD``.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for the day.
    """
    return health_steps_service.get_resolved_health_steps(user_id, date.fromisoformat(day), db)


def upsert_health_steps(
    user_id: uuid.UUID, health_steps: health_steps_contracts.HealthStepsImport, db: Session
) -> health_steps_schema.HealthStepsRead:
    """Stage a steps record of a user's manual or Garmin Connect source, or an update to that source's record.

    Args:
        user_id: The record's owner.
        health_steps: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_steps_service.stage_upsert_health_steps(user_id, health_steps, db)


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the steps records' section of a profile export and import.

    Returns:
        The section, which exports a user's steps records and stages the archived ones.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="health_steps",
        export=health_steps_crud.get_health_steps_by_user_id,
        restore=health_steps_service.restore_profile_records,
    )


def list_changed_health_steps(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[health_steps_schema.HealthStepsRead]:
    """Return a user's steps records changed after a position, oldest change first.

    Args:
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        db: Database session.

    Returns:
        The records, in ``(updated_at, id)`` order.
    """
    return health_steps_crud.list_changed(user_id, after, until, limit, db)


def list_health_steps_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a user's deleted steps records after a position, oldest deletion first.

    Args:
        user_id: The records' owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; ``None`` from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return health_record_crud.list_deletions(health_steps_crud.SPEC.sync_type, user_id, after, until, limit, db)
