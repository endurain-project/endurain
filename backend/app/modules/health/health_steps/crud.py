"""CRUD operations for health steps records."""

import uuid
from collections.abc import Sequence
from datetime import date as date_type
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.computation as health_computation
import modules.health.constants as health_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_steps.models as health_steps_models
import modules.health.health_steps.schema as health_steps_schema
import modules.health.record_crud as health_record_crud
import modules.health.schema as health_schema

SPEC = health_record_crud.RecordSpec(
    model=health_steps_models.HealthSteps,
    read_schema=health_steps_schema.HealthStepsRead,
    not_found="Health steps not found",
    etag_label="steps record",
    sync_type="health_steps",
)


def get_health_steps_number_by_user_id(
    user_id: uuid.UUID, db: Session, since: date_type | None = None, until: date_type | None = None
) -> int:
    """Count a user's steps records.

    Args:
        user_id: The records' owner.
        db: Database session.
        since: Count only records on or after this date.
        until: Count only records on or before this date.

    Returns:
        The number of records.
    """
    return health_record_crud.count(SPEC, user_id, health_steps_models.HealthSteps.date, since, until, db)


def get_health_steps_by_user_id(
    user_id: uuid.UUID,
    db: Session,
    page_number: int | None = None,
    num_records: int | None = None,
    since: date_type | None = None,
    until: date_type | None = None,
) -> list[health_steps_schema.HealthStepsRead]:
    """Retrieve a user's steps records, optionally paginated and bounded.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page; paginates only together with ``num_records``.
        num_records: Records per page.
        since: Return only records on or after this date.
        until: Return only records on or before this date.

    Returns:
        The records ordered by date descending.
    """
    return health_record_crud.list_page(
        SPEC,
        user_id,
        health_steps_models.HealthSteps.date,
        health_steps_models.HealthSteps.date,
        since,
        until,
        page_number,
        num_records,
        db,
    )


def get_health_steps_by_date_and_source(
    user_id: uuid.UUID, date: str, data_source_id: uuid.UUID, db: Session
) -> health_steps_schema.HealthStepsRead | None:
    """Retrieve a data source's steps record for a date.

    Args:
        user_id: The record's owner.
        date: The record's date.
        data_source_id: The data source that wrote the record.
        db: Database session.

    Returns:
        The record, or ``None``.
    """
    return health_record_crud.find_by_date_and_source(SPEC, user_id, date, data_source_id, db)


def get_resolved_day(
    user_id: uuid.UUID, day: date_type, order: Sequence[uuid.UUID], db: Session
) -> health_steps_schema.HealthStepsRead | None:
    """Retrieve the steps record that gives a day's value.

    Args:
        user_id: The record's owner.
        day: The day.
        order: The user's data sources, first wins.
        db: Database session.

    Returns:
        The record of the first data source that has one, or ``None``.
    """
    return health_record_crud.find_resolved_day(SPEC, user_id, day, order, db)


def count_days(user_id: uuid.UUID, db: Session, since: date_type | None = None, until: date_type | None = None) -> int:
    """Count the days a user has a steps record for.

    Args:
        user_id: The records' owner.
        db: Database session.
        since: Count only days on or after this date.
        until: Count only days on or before this date.

    Returns:
        The number of days.
    """
    return health_record_crud.count_days(SPEC, user_id, since, until, db)


def list_days(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    page_number: int,
    num_records: int,
    db: Session,
    since: date_type | None = None,
    until: date_type | None = None,
) -> list[health_schema.HealthDayRead[health_steps_schema.HealthStepsRead]]:
    """Retrieve one page of a user's days, newest first, each with every data source's steps record.

    Args:
        user_id: The records' owner.
        order: The user's data sources, first wins.
        page_number: 1-based page.
        num_records: Days per page.
        db: Database session.
        since: Return only days on or after this date.
        until: Return only days on or before this date.

    Returns:
        The days; the first record of each gives its value.
    """
    days = health_record_crud.list_days(SPEC, user_id, order, since, until, page_number, num_records, db)
    return [
        health_schema.HealthDayRead[health_steps_schema.HealthStepsRead](date=day, records=records)
        for day, records in days
    ]


def create_health_steps(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_steps: health_steps_schema.HealthStepsCreate,
    db: Session,
) -> health_steps_schema.HealthStepsRead:
    """Stage a new steps record of one of a user's data sources.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_steps: The record to create.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the data source already has a record for that date.
    """
    return health_record_crud.create(
        SPEC,
        user_id,
        health_steps,
        db,
        conflict=health_record_crud.source_date_taken_message(health_steps.date),
        server_values={"source": data_source.kind.value, "data_source_id": data_source.id},
    )


def edit_health_steps(
    user_id: uuid.UUID,
    health_steps_id: uuid.UUID,
    health_steps: health_steps_schema.HealthStepsUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_steps_schema.HealthStepsRead:
    """Stage an update to a user's steps record.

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
        ConflictError: If the record's data source already has a record for the new date.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    return health_record_crud.edit(
        SPEC,
        health_steps_id,
        user_id,
        health_steps,
        db,
        if_match=if_match,
        conflict=health_record_crud.source_date_taken_message(health_steps.date),
    )


def delete_health_steps(user_id: uuid.UUID, health_steps_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's steps record.

    Args:
        user_id: The record's owner.
        health_steps_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    health_record_crud.delete(SPEC, health_steps_id, user_id, db, if_match=if_match)


def get_health_steps_chart(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a user's steps per chart bucket, each day counted once with its value.

    Args:
        user_id: The records' owner.
        order: The user's data sources; a day's value is the first one's that has a record.
        since: First day of the charted window.
        until: Last day of the charted window, or ``None`` for no upper bound.
        bucket: The span each point aggregates.
        db: Database session.

    Returns:
        The buckets that hold a value, oldest first.
    """
    resolved = health_computation.resolved_rows(
        health_steps_models.HealthSteps, user_id, order, since, until
    ).subquery()
    day = health_computation.chart_bucket_expression(resolved.c.date, bucket, since)
    stmt = select(day, func.avg(resolved.c.steps)).group_by(day).order_by(day)
    return [health_schema.HealthChartPoint(date=d, value=float(value)) for d, value in db.execute(stmt).all()]


def list_changed(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[health_steps_schema.HealthStepsRead]:
    """Retrieve a user's records changed after a position, oldest change first.

    Args:
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        db: Database session.

    Returns:
        The records, in ``(updated_at, id)`` order.
    """
    model = health_steps_models.HealthSteps
    return health_record_crud.list_changed(
        model, model.user_id, model.id, SPEC.read_schema, user_id, after, until, limit, db
    )
