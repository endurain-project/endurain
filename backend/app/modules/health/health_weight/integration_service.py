"""The operations other modules may call on health weight records.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from collections.abc import Collection, Iterable
from datetime import date, datetime

from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.crud as health_weight_crud
import modules.health.health_weight.schema as health_weight_schema
import modules.health.health_weight.service as health_weight_service
import modules.health.record_crud as health_record_crud
import modules.health.record_service as health_record_service
import modules.users.users_profile.contracts as users_profile_contracts


def get_latest_health_weight(
    user_id: uuid.UUID, on_or_before: date, db: Session
) -> health_weight_schema.HealthWeightRead | None:
    """Return the record that gives the value of a user's most recent day with a weight, or ``None``.

    Args:
        user_id: The record's owner.
        on_or_before: The last day a record may be dated, the user's today.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for that day; ``None`` without any.
    """
    return health_weight_service.get_latest_health_weight(user_id, on_or_before, db)


def list_health_weight(user_id: uuid.UUID, db: Session) -> list[health_weight_schema.HealthWeightRead]:
    """Return the record that gives the value of each of a user's days with a weight.

    Args:
        user_id: The records' owner.
        db: Database session.

    Returns:
        One record per day, of the first data source in the user's order that has one, oldest first.
    """
    return health_weight_service.list_resolved_health_weight(user_id, db)


def upsert_health_weight(
    user_id: uuid.UUID, health_weight: health_weight_contracts.HealthWeightImport, db: Session
) -> health_weight_schema.HealthWeightRead:
    """Stage a weight record of a user's manual or Garmin Connect source, or an update to that source's record.

    Args:
        user_id: The record's owner.
        health_weight: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_weight_service.stage_upsert_health_weight(user_id, health_weight, db)


def recalculate_bmi_for_user(user_id: uuid.UUID, height_cm: float | None, db: Session) -> None:
    """Stage a BMI recalculation for the weight records a user or their API keys wrote.

    Provider records keep the BMI the provider reported.

    Args:
        user_id: The records' owner.
        height_cm: The user's height in centimeters, or ``None`` if unknown.
        db: Database session.
    """
    health_weight_crud.recalculate_bmi_for_user(user_id, height_cm, db)


def fill_health_weight(
    user_id: uuid.UUID,
    kind: health_data_sources_constants.DataSourceKind,
    records: Iterable[health_weight_contracts.HealthWeightImport],
    db: Session,
) -> health_contracts.FilledRecords:
    """Stage weight records of many days, writing only what a day the source has already lacks.

    Args:
        user_id: The records' owner.
        kind: The kind of the data source that writes them, ``manual`` or ``garmin``.
        records: The records, one per day, each with its ``date``.
        db: Database session.

    Returns:
        What was created and updated.
    """
    return health_weight_service.stage_fill_health_weight(user_id, kind, records, db)


def list_stored_health_weight(
    record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, lock: bool
) -> list[health_contracts.StoredRecord]:
    """List the day of some of a user's weight records and whether each was changed, oldest day first.

    Args:
        record_ids: The records to look for.
        user_id: The records' owner.
        db: Database session.
        lock: Whether to keep other writers from the records until the transaction ends.

    Returns:
        The records that exist.
    """
    return health_weight_service.list_stored_health_weight(record_ids, user_id, db, lock=lock)


def delete_stored_health_weight(record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of some of a user's weight records; one the user does not have is ignored.

    Args:
        record_ids: The records to delete.
        user_id: The records' owner.
        db: Database session.
    """
    health_weight_service.stage_delete_stored_health_weight(record_ids, user_id, db)


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the weight records' section of a profile export and import.

    Returns:
        The section, which exports a user's weight records and stages the archived ones.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key="health_weight",
        export=health_weight_crud.get_all_health_weight_by_user_id,
        restore=health_weight_service.restore_profile_records,
    )


def list_changed_health_weight(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[health_weight_schema.HealthWeightRead]:
    """Return a user's weight records changed after a position, oldest change first.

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
    return health_weight_crud.list_changed(user_id, after, until, limit, since, db)


def list_health_weight_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Return a user's deleted weight records after a position, oldest deletion first.

    Args:
        user_id: The records' owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; ``None`` from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    return health_record_crud.list_deletions(health_weight_crud.SPEC.sync_type, user_id, after, until, limit, db)
