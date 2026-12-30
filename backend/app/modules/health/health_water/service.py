"""Application logic for health water intake records.

Owns the ownership check, the interval-to-date resolution and the transaction
boundary. What other modules may consume lives in
:mod:`modules.health.health_water.integration_service`.
"""

import uuid
from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

import core.date_range as core_date_range
import core.logger as core_logger
import core.pagination as core_pagination
import modules.health.constants as health_constants
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.crud as health_water_crud
import modules.health.health_water.schema as health_water_schema
import modules.health.record_service as health_record_service
import modules.health.schema as health_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def _source_order(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the order the user's data sources are read in for water, first wins."""
    return health_data_sources_integration.effective_order(
        user_id, health_data_sources_constants.HealthMetric.WATER, db
    )


def list_health_water(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_water_schema.HealthWaterRead]:
    """List one page of a user's water records, from every data source, with their total.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page.
        num_records: Records per page.
        interval: Return only records within this interval, looking back from today; ignored when
            ``date_range`` is set.
        date_range: Return only records within these inclusive dates instead of the interval.

    Returns:
        The page of records; ``total`` counts every record within the window.
    """
    return health_record_service.list_page(
        user_id,
        interval,
        date_range,
        page_number,
        num_records,
        lambda since, until: health_water_crud.get_health_water_number_by_user_id(user_id, db, since, until),
        lambda since, until: health_water_crud.get_health_water_by_user_id(
            user_id, db, page_number, num_records, since, until
        ),
        db,
    )


def list_health_water_days(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_schema.HealthDayRead[health_water_schema.HealthWaterRead]]:
    """List one page of a user's days with water, each with every data source's record.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page.
        num_records: Days per page.
        interval: Return only days within this interval, looking back from today; ignored when
            ``date_range`` is set.
        date_range: Return only days within these inclusive dates instead of the interval.

    Returns:
        The page of days, newest first; ``total`` counts every day the window keeps.
    """
    order = _source_order(user_id, db)
    return health_record_service.list_page(
        user_id,
        interval,
        date_range,
        page_number,
        num_records,
        lambda since, until: health_water_crud.count_days(user_id, db, since, until),
        lambda since, until: health_water_crud.list_days(user_id, order, page_number, num_records, db, since, until),
        db,
    )


def get_resolved_health_water(user_id: uuid.UUID, day: date, db: Session) -> health_water_schema.HealthWaterRead | None:
    """Return the water record that gives a day's value.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one; ``None`` for a day without any.
    """
    return health_water_crud.get_resolved_day(user_id, day, _source_order(user_id, db), db)


def stage_edit_health_water(
    user_id: uuid.UUID,
    health_water_id: uuid.UUID,
    health_water: health_water_schema.HealthWaterUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_water_schema.HealthWaterRead:
    """Stage an update to a water intake record.

    Args:
        user_id: The record's owner.
        health_water_id: The record to change.
        health_water: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    return health_water_crud.edit_health_water(user_id, health_water_id, health_water, db, if_match=if_match)


def _stage_upsert(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_water: health_water_contracts.HealthWaterImport,
    db: Session,
) -> health_water_schema.HealthWaterRead:
    """Stage a data source's water record, or replace the amount of the record it has for the same date.

    The amount is stored as given, so writing the same record twice leaves the day unchanged.

    A writer that creates the date first, on this replica or another, is not an error: the
    record it created is updated instead.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_water: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_record_service.upsert_dated(
        user_id,
        health_water,
        health_water_schema.HealthWaterUpdate,
        lambda day: health_water_crud.get_health_water_by_date_and_source(user_id, day, data_source.id, db),
        lambda record: health_water_crud.create_health_water(user_id, data_source, record, db),
        lambda record_id, update: stage_edit_health_water(user_id, record_id, update, db, if_match="*"),
        db,
    )


def stage_store_health_water(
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
    days = {record.date: record for record in records if record.date is not None}
    return health_record_service.store_days(health_water_crud.SPEC, user_id, data_source, days, db, fill=fill)


def create_health_water(
    writer: health_data_sources_contracts.Writer, health_water: health_water_schema.HealthWaterCreate, db: Session
) -> health_water_schema.HealthWaterRead:
    """Create a water intake record of the writer's data source for a day, and commit.

    Args:
        writer: Who is writing.
        health_water: The record to create; a missing date is the user's local today.
        db: Database session.

    Returns:
        The created record.

    Raises:
        ConflictError: If the writer's data source already has a record for that date.
        InvalidInputError: If the date is after the user's local today.
    """
    user_id = writer.user_id
    if health_water.date is None:
        health_water.date = users_integration.local_today(user_id, db)
    else:
        health_record_service.require_not_future(user_id, health_water.date, db, what="A water intake")
    data_source = health_data_sources_integration.ensure_writer_source(writer, db)
    created = health_water_crud.create_health_water(user_id, data_source, health_water, db)
    db.commit()
    logger.info("Stored a water intake record", extra=core_logger.context(user_id=user_id))
    return created


def edit_health_water(
    writer: health_data_sources_contracts.Writer,
    health_water_id: uuid.UUID,
    health_water: health_water_schema.HealthWaterUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_water_schema.HealthWaterRead:
    """Update a water intake record and commit.

    Args:
        writer: Who is writing.
        health_water_id: The record to change.
        health_water: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
        PermissionDeniedError: If another data source wrote the record.
        InvalidInputError: If the new date is after the user's local today.
        PreconditionFailedError: If the record changed since the client read it.
        ConflictError: If the data source already has a record for the new date.
    """
    user_id = writer.user_id
    stored = get_health_water(user_id, health_water_id, db)
    health_record_service.require_own_source(writer, stored.id, stored.data_source_id, db, kind="health_water")
    health_record_service.require_not_future(user_id, health_water.date, db, what="A water intake")
    updated = health_record_service.commit_write(
        health_water_crud.SPEC,
        health_water_id,
        user_id,
        lambda: stage_edit_health_water(user_id, health_water_id, health_water, db, if_match=if_match),
        db,
        log_message="Edited a water intake record",
    )
    return updated


def get_health_water(
    user_id: uuid.UUID, health_water_id: uuid.UUID, db: Session
) -> health_water_schema.HealthWaterRead:
    """Return one of a user's water records.

    Args:
        user_id: The record's owner.
        health_water_id: The record to fetch.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
    """
    return health_record_service.get_open_record(health_water_crud.SPEC, health_water_id, user_id, db)


def delete_health_water(user_id: uuid.UUID, health_water_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a water intake record and commit.

    Args:
        user_id: The record's owner.
        health_water_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    health_record_service.commit_write(
        health_water_crud.SPEC,
        health_water_id,
        user_id,
        lambda: health_water_crud.delete_health_water(user_id, health_water_id, db, if_match=if_match),
        db,
        log_message="Deleted a water intake record",
    )


def get_health_water_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's water intake over an interval.

    Args:
        user_id: The records' owner.
        interval: The window to chart, looking back from today; ignored when ``date_range`` is set.
        date_range: The inclusive dates to chart instead of the interval.
        db: Database session.

    Returns:
        The interval's buckets, one point per bucket that holds a value.
    """
    order = _source_order(user_id, db)
    return health_record_service.chart(
        user_id,
        interval,
        date_range,
        lambda since, until, bucket: health_water_crud.get_health_water_chart(user_id, order, since, until, bucket, db),
        db,
    )


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the water records of a profile archive for a user, each with the data source it had.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the water records read those of the data sources.
        db: Database session.

    Returns:
        The number of records staged.
    """
    return health_record_service.restore_sourced_records(
        records, health_water_contracts.HealthWaterImport, _stage_upsert, user_id, ids, db, kind="health_water"
    )
