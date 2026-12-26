"""Application logic for health steps records.

Owns the ownership check, the interval-to-date resolution and the transaction
boundary. What other modules may consume lives in
:mod:`modules.health.health_steps.integration_service`.
"""

import uuid
from collections.abc import Collection, Iterable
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
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.schema as health_steps_schema
import modules.health.record_crud as health_record_crud
import modules.health.record_service as health_record_service
import modules.health.schema as health_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def _source_order(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the order the user's data sources are read in for steps, first wins."""
    return health_data_sources_integration.effective_order(
        user_id, health_data_sources_constants.HealthMetric.STEPS, db
    )


def list_health_steps(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_steps_schema.HealthStepsRead]:
    """List one page of a user's steps records, from every data source, with their total.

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
        lambda since, until: health_steps_crud.get_health_steps_number_by_user_id(user_id, db, since, until),
        lambda since, until: health_steps_crud.get_health_steps_by_user_id(
            user_id, db, page_number, num_records, since, until
        ),
        db,
    )


def list_health_step_days(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_schema.HealthDayRead[health_steps_schema.HealthStepsRead]]:
    """List one page of a user's days with steps, each with every data source's record.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page.
        num_records: Days per page.
        interval: Return only days within this interval, looking back from today; ignored when
            ``date_range`` is set.
        date_range: Return only days within these inclusive dates instead of the interval.

    Returns:
        The page of days, newest first; ``total`` counts every day within the window.
    """
    order = _source_order(user_id, db)
    return health_record_service.list_page(
        user_id,
        interval,
        date_range,
        page_number,
        num_records,
        lambda since, until: health_steps_crud.count_days(user_id, db, since, until),
        lambda since, until: health_steps_crud.list_days(user_id, order, page_number, num_records, db, since, until),
        db,
    )


def get_resolved_health_steps(user_id: uuid.UUID, day: date, db: Session) -> health_steps_schema.HealthStepsRead | None:
    """Return the steps record that gives a day's value.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one; ``None`` for a day without any.
    """
    return health_steps_crud.get_resolved_day(user_id, day, _source_order(user_id, db), db)


def stage_edit_health_steps(
    user_id: uuid.UUID,
    health_steps_id: uuid.UUID,
    health_steps: health_steps_schema.HealthStepsUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_steps_schema.HealthStepsRead:
    """Stage an update to a steps record.

    Args:
        user_id: The record's owner.
        health_steps_id: The record to change.
        health_steps: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    return health_steps_crud.edit_health_steps(user_id, health_steps_id, health_steps, db, if_match=if_match)


def _stage_upsert(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_steps: health_steps_contracts.HealthStepsImport,
    db: Session,
) -> health_steps_schema.HealthStepsRead:
    """Stage a data source's steps record, or an update to the record it has for the same date.

    A writer that creates the date first, on this replica or another, is not an error: the
    record it created is updated instead.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record; the record takes its kind as ``source``.
        health_steps: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    health_steps.source = data_source.kind
    return health_record_service.upsert_dated(
        user_id,
        health_steps,
        health_steps_contracts.HealthStepsImportUpdate,
        lambda day: health_steps_crud.get_health_steps_by_date_and_source(user_id, day, data_source.id, db),
        lambda record: health_steps_crud.create_health_steps(user_id, data_source, record, db),
        lambda record_id, update: stage_edit_health_steps(user_id, record_id, update, db, if_match="*"),
        db,
    )


def stage_upsert_health_steps(
    user_id: uuid.UUID, health_steps: health_steps_contracts.HealthStepsImport, db: Session
) -> health_steps_schema.HealthStepsRead:
    """Stage a steps record of the user's manual or Garmin Connect source, or an update to the one it has.

    Args:
        user_id: The record's owner.
        health_steps: The record to store; its ``source`` names the data source.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    data_source = health_data_sources_integration.ensure_kind_source(
        user_id, health_data_sources_constants.DataSourceKind(health_steps.source), db
    )
    return _stage_upsert(user_id, data_source, health_steps, db)


def stage_fill_health_steps(
    user_id: uuid.UUID,
    kind: health_data_sources_constants.DataSourceKind,
    records: Iterable[health_steps_contracts.HealthStepsImport],
    db: Session,
) -> health_contracts.FilledRecords:
    """Stage steps records of many days, writing only what a day the source has already lacks.

    Args:
        user_id: The records' owner.
        kind: The kind of the data source that writes them, ``manual`` or ``garmin``.
        records: The records, one per day, each with its ``date``.
        db: Database session.

    Returns:
        What was created and updated.
    """
    days = {record.date: record for record in records if record.date is not None}
    filled = health_record_service.fill_days(health_steps_crud.SPEC, user_id, kind, days, db)
    return filled


def list_stored_health_steps(
    record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, lock: bool
) -> list[health_contracts.StoredRecord]:
    """List the day of some of a user's steps records and whether each was changed, oldest day first.

    Args:
        record_ids: The records to look for.
        user_id: The records' owner.
        db: Database session.
        lock: Whether to keep other writers from the records until the transaction ends.

    Returns:
        The records that exist.
    """
    return health_record_crud.list_stored(health_steps_crud.SPEC, record_ids, user_id, db, lock=lock)


def stage_delete_stored_health_steps(record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of some of a user's steps records; one the user does not have is ignored.

    Args:
        record_ids: The records to delete.
        user_id: The records' owner.
        db: Database session.
    """
    health_record_crud.delete_stored(health_steps_crud.SPEC, record_ids, user_id, db)


def create_health_steps(
    writer: health_data_sources_contracts.Writer, health_steps: health_steps_schema.HealthStepsCreate, db: Session
) -> health_steps_schema.HealthStepsRead:
    """Create a steps record of the writer's data source for a day, and commit.

    Args:
        writer: Who is writing.
        health_steps: The record to create; a missing date is the user's local today.
        db: Database session.

    Returns:
        The created record.

    Raises:
        ConflictError: If the writer's data source already has a record for that date.
        InvalidInputError: If the date is after the user's local today.
    """
    user_id = writer.user_id
    if health_steps.date is None:
        health_steps.date = users_integration.local_today(user_id, db)
    else:
        health_record_service.require_not_future(user_id, health_steps.date, db, what="A steps record")
    data_source = health_data_sources_integration.ensure_writer_source(writer, db)
    created = health_steps_crud.create_health_steps(user_id, data_source, health_steps, db)
    db.commit()
    logger.info("Stored a steps record", extra=core_logger.context(user_id=user_id))
    return created


def edit_health_steps(
    writer: health_data_sources_contracts.Writer,
    health_steps_id: uuid.UUID,
    health_steps: health_steps_schema.HealthStepsUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_steps_schema.HealthStepsRead:
    """Update a steps record of the writer's own data source and commit.

    Args:
        writer: Who is writing.
        health_steps_id: The record to change.
        health_steps: The fields to change.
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
    stored = get_health_steps(user_id, health_steps_id, db)
    health_record_service.require_own_source(writer, stored.id, stored.data_source_id, db, kind="health_steps")
    health_record_service.require_not_future(user_id, health_steps.date, db, what="A steps record")
    updated = health_record_service.commit_write(
        health_steps_crud.SPEC,
        health_steps_id,
        user_id,
        lambda: stage_edit_health_steps(user_id, health_steps_id, health_steps, db, if_match=if_match),
        db,
        log_message="Edited a steps record",
    )
    return updated


def get_health_steps(
    user_id: uuid.UUID, health_steps_id: uuid.UUID, db: Session
) -> health_steps_schema.HealthStepsRead:
    """Return one of a user's steps records.

    Args:
        user_id: The record's owner.
        health_steps_id: The record to fetch.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
    """
    return health_record_service.get_open_record(health_steps_crud.SPEC, health_steps_id, user_id, db)


def delete_health_steps(user_id: uuid.UUID, health_steps_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a steps record and commit.

    Args:
        user_id: The record's owner.
        health_steps_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    health_record_service.commit_write(
        health_steps_crud.SPEC,
        health_steps_id,
        user_id,
        lambda: health_steps_crud.delete_health_steps(user_id, health_steps_id, db, if_match=if_match),
        db,
        log_message="Deleted a steps record",
    )


def get_health_steps_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's steps over an interval.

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
        lambda since, until, bucket: health_steps_crud.get_health_steps_chart(user_id, order, since, until, bucket, db),
        db,
    )


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the steps records of a profile archive for a user, each with the data source it had.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the steps records read those of the data sources.
        db: Database session.

    Returns:
        The number of records staged.
    """
    return health_record_service.restore_sourced_records(
        records, health_steps_contracts.HealthStepsImport, _stage_upsert, user_id, ids, db, kind="health_steps"
    )
