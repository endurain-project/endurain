"""The operations other modules may call on health sleep records.

The writes stage; the caller owns the unit of work and commits. Records arrive
already scored by their provider, so nothing here scores them.
"""

import uuid
from datetime import date, datetime

from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_sleep.service as health_sleep_service
import modules.health.record_crud as health_record_crud
import modules.users.users_profile.contracts as users_profile_contracts


def get_resolved_health_sleep(user_id: uuid.UUID, day: date, db: Session) -> health_sleep_schema.HealthSleepRead | None:
    """Return the sleep record that gives a day's value, or ``None``.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for the day.
    """
    return health_sleep_service.get_resolved_health_sleep(user_id, day, db)


def upsert_health_sleep(
    user_id: uuid.UUID, health_sleep: health_sleep_contracts.HealthSleepImport, db: Session
) -> health_sleep_schema.HealthSleepRead:
    """Stage a sleep record of a user's manual or Garmin Connect source, or an update to that source's record.

    Args:
        user_id: The record's owner.
        health_sleep: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_sleep_service.stage_upsert_health_sleep(user_id, health_sleep, db)


def list_resting_heart_rates(
    user_id: uuid.UUID, start_date: date | None, end_date: date, db: Session
) -> list[tuple[date, float]]:
    """List the resting heart rate of a user's nights in a date range, oldest first, for the training thresholds.

    Args:
        user_id: The records' owner.
        start_date: The first night listed, or ``None`` for no lower bound.
        end_date: The last night listed.
        db: Database session.

    Returns:
        One ``(date, resting heart rate)`` pair per date in the range whose night, the one of the first data source
        in the user's order, has a resting heart rate.
    """
    return health_sleep_service.list_resting_heart_rates(user_id, start_date, end_date, db)


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the sleep records' section of a profile export and import.

    Returns:
        The section, which exports a user's sleep records and stages the archived ones.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="health_sleep",
        export=health_sleep_crud.get_health_sleep_by_user_id,
        restore=health_sleep_service.restore_profile_records,
    )


def list_changed_health_sleep(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[health_sleep_schema.HealthSleepRead]:
    """Return a user's sleep records (with their stages) changed after a position, oldest change first.

    Args:
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        db: Database session.

    Returns:
        The records, in ``(updated_at, id)`` order.
    """
    return health_sleep_crud.list_changed(user_id, after, until, limit, db)


def list_health_sleep_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a user's deleted sleep records (with their stages) after a position, oldest deletion first.

    Args:
        user_id: The records' owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; ``None`` from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return health_record_crud.list_deletions(health_sleep_crud.SPEC.sync_type, user_id, after, until, limit, db)
