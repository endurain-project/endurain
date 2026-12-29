"""The operations other modules may call on health water intake records.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.crud as health_water_crud
import modules.health.health_water.schema as health_water_schema
import modules.health.health_water.service as health_water_service
import modules.health.record_crud as health_record_crud
import modules.health.record_service as health_record_service
import modules.users.users_profile.contracts as users_profile_contracts


def get_resolved_health_water(user_id: uuid.UUID, day: date, db: Session) -> health_water_schema.HealthWaterRead | None:
    """Return the water record that gives a day's value, or ``None``.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for the day.
    """
    return health_water_service.get_resolved_health_water(user_id, day, db)


def store_health_water(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    records: Iterable[health_water_contracts.HealthWaterImport],
    db: Session,
    *,
    fill: bool = False,
) -> health_contracts.StoredDays:
    """Stage a data source's water records of many days, creating a day's record or changing the fields given.

    Args:
        user_id: The records' owner.
        data_source: The data source that writes them.
        records: The records, one per day, each with its ``date``.
        db: Database session.
        fill: Whether to write only what a day the source has already lacks.

    Returns:
        What was created and updated.
    """
    return health_water_service.stage_store_health_water(user_id, data_source, records, db, fill=fill)


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the water records' section of a profile export and import.

    Returns:
        The section, which exports a user's water records and stages the archived ones.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="health_water",
        export=health_water_crud.get_health_water_by_user_id,
        restore=health_water_service.restore_profile_records,
    )


def list_changed_health_water(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[health_water_schema.HealthWaterRead]:
    """Return a user's water records changed after a position, oldest change first.

    Records older than the days the account sees are left out.

    Args:
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        db: Database session.

    Returns:
        The records, in ``(updated_at, id)`` order.
    """
    since = health_record_service.first_open_day(user_id, db)
    return health_water_crud.list_changed(user_id, after, until, limit, since, db)


def list_health_water_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a user's deleted water records after a position, oldest deletion first.

    Args:
        user_id: The records' owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; ``None`` from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return health_record_crud.list_deletions(health_water_crud.SPEC.sync_type, user_id, after, until, limit, db)
