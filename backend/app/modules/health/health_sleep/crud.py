"""CRUD operations for health sleep records."""

import uuid
from collections.abc import Sequence
from datetime import date as date_type
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import ColumnElement, Float, FromClause, select
from sqlalchemy.orm import Session, aliased

import core.sync as core_sync
import modules.health.computation as health_computation
import modules.health.constants as health_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.models as health_sleep_models
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.record_crud as health_record_crud
import modules.health.schema as health_schema

SPEC = health_record_crud.RecordSpec(
    model=health_sleep_models.HealthSleep,
    read_schema=health_sleep_schema.HealthSleepRead,
    not_found="Health sleep not found",
    etag_label="sleep record",
    sync_type="health_sleep",
)

LIST_SPEC = health_record_crud.RecordSpec(
    model=health_sleep_models.HealthSleep,
    read_schema=health_sleep_schema.HealthSleepListItem,
    not_found="Health sleep not found",
    etag_label="sleep record",
    sync_type="health_sleep",
)


def _recorded_value_conditions(
    nights: FromClause, has_resting_heart_rate: bool | None, has_overnight_hrv: bool | None
) -> list[ColumnElement[bool]]:
    """Build the conditions that keep nights with, or without, a resting heart rate and an overnight HRV.

    Args:
        nights: The table or subquery whose nights are filtered.
        has_resting_heart_rate: ``True`` keeps nights that record one, ``False`` nights that do not, ``None``
            every night.
        has_overnight_hrv: ``True`` keeps nights that record one, ``False`` nights that do not, ``None`` every night.

    Returns:
        One condition per filter given.
    """
    filters = ((nights.c.resting_heart_rate, has_resting_heart_rate), (nights.c.overnight_hrv_ms, has_overnight_hrv))
    return [value.is_not(None) if kept else value.is_(None) for value, kept in filters if kept is not None]


def get_health_sleep_number_by_user_id(
    user_id: uuid.UUID,
    db: Session,
    since: date_type | None = None,
    until: date_type | None = None,
    *,
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> int:
    """Count a user's sleep records.

    Args:
        user_id: The records' owner.
        db: Database session.
        since: Count only records on or after this date.
        until: Count only records on or before this date.
        has_resting_heart_rate: Count only nights with (``True``) or without (``False``) a resting heart rate.
        has_overnight_hrv: Count only nights with (``True``) or without (``False``) an overnight HRV.

    Returns:
        The number of records.
    """
    return health_record_crud.count(
        SPEC,
        user_id,
        health_sleep_models.HealthSleep.date,
        since,
        until,
        db,
        _recorded_value_conditions(
            health_sleep_models.HealthSleep.__table__, has_resting_heart_rate, has_overnight_hrv
        ),
    )


def _list_page[ModelT: health_record_crud.Row, ReadT: BaseModel](
    spec: health_record_crud.RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    page_number: int | None,
    num_records: int | None,
    since: date_type | None,
    until: date_type | None,
    db: Session,
    *,
    has_resting_heart_rate: bool | None,
    has_overnight_hrv: bool | None,
) -> list[ReadT]:
    """Retrieve a user's sleep records as a spec's read schema.

    Args:
        spec: The record type and the schema each row is returned as.
        user_id: The records' owner.
        page_number: 1-based page; paginates only together with ``num_records``.
        num_records: Records per page.
        since: Return only records on or after this date.
        until: Return only records on or before this date.
        db: Database session.
        has_resting_heart_rate: Return only nights with (``True``) or without (``False``) a resting heart rate.
        has_overnight_hrv: Return only nights with (``True``) or without (``False``) an overnight HRV.

    Returns:
        The records ordered by date descending.
    """
    return health_record_crud.list_page(
        spec,
        user_id,
        health_sleep_models.HealthSleep.date,
        health_sleep_models.HealthSleep.date,
        since,
        until,
        page_number,
        num_records,
        db,
        _recorded_value_conditions(
            health_sleep_models.HealthSleep.__table__, has_resting_heart_rate, has_overnight_hrv
        ),
    )


def get_health_sleep_by_user_id(
    user_id: uuid.UUID,
    db: Session,
    page_number: int | None = None,
    num_records: int | None = None,
    since: date_type | None = None,
    until: date_type | None = None,
    *,
    has_resting_heart_rate: bool | None = None,
) -> list[health_sleep_schema.HealthSleepRead]:
    """Retrieve a user's sleep records with their stages, optionally paginated and bounded.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page; paginates only together with ``num_records``.
        num_records: Records per page.
        since: Return only records on or after this date.
        until: Return only records on or before this date.
        has_resting_heart_rate: Return only nights with (``True``) or without (``False``) a resting heart rate.

    Returns:
        The records ordered by date descending.
    """
    return _list_page(
        SPEC,
        user_id,
        page_number,
        num_records,
        since,
        until,
        db,
        has_resting_heart_rate=has_resting_heart_rate,
        has_overnight_hrv=None,
    )


def get_health_sleep_list_items_by_user_id(
    user_id: uuid.UUID,
    db: Session,
    page_number: int | None = None,
    num_records: int | None = None,
    since: date_type | None = None,
    until: date_type | None = None,
    *,
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> list[health_sleep_schema.HealthSleepListItem]:
    """Retrieve a user's sleep records without their stages, optionally paginated and bounded.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page; paginates only together with ``num_records``.
        num_records: Records per page.
        since: Return only records on or after this date.
        until: Return only records on or before this date.
        has_resting_heart_rate: Return only nights with (``True``) or without (``False``) a resting heart rate.
        has_overnight_hrv: Return only nights with (``True``) or without (``False``) an overnight HRV.

    Returns:
        The records ordered by date descending, each with whether it has stages.
    """
    return _list_page(
        LIST_SPEC,
        user_id,
        page_number,
        num_records,
        since,
        until,
        db,
        has_resting_heart_rate=has_resting_heart_rate,
        has_overnight_hrv=has_overnight_hrv,
    )


def get_health_sleep_by_id(
    user_id: uuid.UUID, health_sleep_id: uuid.UUID, db: Session
) -> health_sleep_schema.HealthSleepRead:
    """Retrieve a user's sleep record by id.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record to fetch.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
    """
    row = health_record_crud.get_owned(SPEC, health_sleep_id, user_id, db)
    return health_computation.to_read_schema(SPEC.read_schema, row)


def get_health_sleep_by_date_and_source(
    user_id: uuid.UUID, date: str, data_source_id: uuid.UUID, db: Session
) -> health_sleep_schema.HealthSleepRead | None:
    """Retrieve a data source's sleep record for a date.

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
) -> health_sleep_schema.HealthSleepRead | None:
    """Retrieve the sleep record that gives a day's value.

    Args:
        user_id: The record's owner.
        day: The day.
        order: The user's data sources, first wins.
        db: Database session.

    Returns:
        The record of the first data source that has one, or ``None``.
    """
    return health_record_crud.find_resolved_day(SPEC, user_id, day, order, db)


def _resolved_value_conditions(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type | None,
    until: date_type | None,
    has_resting_heart_rate: bool | None,
    has_overnight_hrv: bool | None,
) -> list[ColumnElement[bool]]:
    """Build the condition that keeps the days whose value is a night with, or without, the filtered values.

    Args:
        user_id: The nights' owner.
        order: The user's data sources, first wins.
        since: First day of the window, or ``None`` for no lower bound.
        until: Last day of the window, or ``None`` for no upper bound.
        has_resting_heart_rate: ``True`` keeps days whose night records one, ``False`` days whose night does not,
            ``None`` every day.
        has_overnight_hrv: ``True`` keeps days whose night records one, ``False`` days whose night does not,
            ``None`` every day.

    Returns:
        The condition, or none.
    """
    model = health_sleep_models.HealthSleep
    resolved = health_computation.resolved_rows(model, user_id, order, since, until).subquery()
    conditions = _recorded_value_conditions(resolved, has_resting_heart_rate, has_overnight_hrv)
    return [model.date.in_(select(resolved.c.date).where(*conditions))] if conditions else []


def count_days(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    db: Session,
    since: date_type | None = None,
    until: date_type | None = None,
    *,
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> int:
    """Count the days a user has a sleep record for.

    Args:
        user_id: The records' owner.
        order: The user's data sources, first wins.
        db: Database session.
        since: Count only days on or after this date.
        until: Count only days on or before this date.
        has_resting_heart_rate: Count only days whose value is a night with (``True``) or without (``False``) a
            resting heart rate.
        has_overnight_hrv: Count only days whose value is a night with (``True``) or without (``False``) an
            overnight HRV.

    Returns:
        The number of days.
    """
    return health_record_crud.count_days(
        SPEC,
        user_id,
        since,
        until,
        db,
        _resolved_value_conditions(user_id, order, since, until, has_resting_heart_rate, has_overnight_hrv),
    )


def list_days(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    page_number: int,
    num_records: int,
    db: Session,
    since: date_type | None = None,
    until: date_type | None = None,
    *,
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> list[health_schema.HealthDayRead[health_sleep_schema.HealthSleepListItem]]:
    """Retrieve one page of a user's days, newest first, each with every data source's sleep record.

    Args:
        user_id: The records' owner.
        order: The user's data sources, first wins.
        page_number: 1-based page.
        num_records: Days per page.
        db: Database session.
        since: Return only days on or after this date.
        until: Return only days on or before this date.
        has_resting_heart_rate: Return only days whose value is a night with (``True``) or without (``False``) a
            resting heart rate.
        has_overnight_hrv: Return only days whose value is a night with (``True``) or without (``False``) an
            overnight HRV.

    Returns:
        The days; the first record of each gives its value.
    """
    days = health_record_crud.list_days(
        LIST_SPEC,
        user_id,
        order,
        since,
        until,
        page_number,
        num_records,
        db,
        _resolved_value_conditions(user_id, order, since, until, has_resting_heart_rate, has_overnight_hrv),
    )
    return [
        health_schema.HealthDayRead[health_sleep_schema.HealthSleepListItem](date=day, records=records)
        for day, records in days
    ]


def create_health_sleep(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_sleep: health_sleep_contracts.HealthSleepImport,
    db: Session,
) -> health_sleep_schema.HealthSleepRead:
    """Stage a new sleep record of one of a user's data sources.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_sleep: The record to create.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the data source already has a record for that date.
    """
    return health_record_crud.create_for_source(SPEC, user_id, data_source, health_sleep, db, day=health_sleep.date)


def edit_health_sleep(
    user_id: uuid.UUID,
    health_sleep_id: uuid.UUID,
    health_sleep: health_sleep_contracts.HealthSleepImportUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_sleep_schema.HealthSleepRead:
    """Stage an update to a user's sleep record.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record to change.
        health_sleep: The fields to change.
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
        health_sleep_id,
        user_id,
        health_sleep,
        db,
        if_match=if_match,
        conflict=health_record_crud.source_date_taken_message(health_sleep.date),
    )


def delete_health_sleep(user_id: uuid.UUID, health_sleep_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's sleep record.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    health_record_crud.delete(SPEC, health_sleep_id, user_id, db, if_match=if_match)


def list_resting_heart_rates(
    user_id: uuid.UUID, order: Sequence[uuid.UUID], start_date: date_type | None, end_date: date_type, db: Session
) -> list[tuple[date_type, float]]:
    """List the resting heart rate of a user's nights in a date range, oldest first.

    Args:
        user_id: The records' owner.
        order: The user's data sources; a date's night is the first one's that has any.
        start_date: The first night listed, or ``None`` for no lower bound.
        end_date: The last night listed.
        db: Database session.

    Returns:
        One ``(date, resting heart rate)`` pair per date in the range whose night has a resting heart rate.
    """
    resolved = health_computation.resolved_rows(
        health_sleep_models.HealthSleep, user_id, order, start_date, end_date
    ).subquery()
    night = aliased(health_sleep_models.HealthSleep, resolved)
    stmt = (
        select(night.date, night.resting_heart_rate.cast(Float))
        .where(night.resting_heart_rate.is_not(None))
        .order_by(night.date)
    )
    return [(day, rate) for day, rate in db.execute(stmt)]


def get_health_sleep_chart(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a user's total sleep seconds per chart bucket, each day counted once with its value.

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
    return health_record_crud.resolved_average_chart(
        SPEC, health_sleep_models.HealthSleep.total_sleep_seconds, user_id, order, since, until, bucket, db
    )


def get_health_sleep_resting_heart_rate_chart(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a user's resting heart rate per chart bucket, each day counted once with its value.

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
    return health_record_crud.resolved_average_chart(
        SPEC, health_sleep_models.HealthSleep.resting_heart_rate, user_id, order, since, until, bucket, db
    )


def get_health_sleep_overnight_hrv_chart(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a user's overnight HRV per chart bucket, each day counted once with its value.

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
    return health_record_crud.resolved_average_chart(
        SPEC, health_sleep_models.HealthSleep.overnight_hrv_ms, user_id, order, since, until, bucket, db
    )


def list_changed(
    user_id: uuid.UUID,
    after: core_sync.Position | None,
    until: datetime,
    limit: int,
    since: date_type | None,
    db: Session,
) -> list[health_sleep_schema.HealthSleepRead]:
    """Retrieve a user's records changed after a position, oldest change first.

    Args:
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        since: Return only records dated on or after this day; ``None`` for all.
        db: Database session.

    Returns:
        The records, in ``(updated_at, id)`` order.
    """
    model = health_sleep_models.HealthSleep
    conditions = health_computation.date_bounds(model.date, since, None)
    return health_record_crud.list_changed(
        model, model.user_id, model.id, SPEC.read_schema, user_id, after, until, limit, db, conditions
    )
