"""Persistence steps the health packages run identically on their per-user records.

A package describes its record once with a :class:`RecordSpec` and its ``crud`` delegates the steps that
do not depend on the record type: load by id and owner, count, page, create, edit with the ``If-Match``
check, and delete. It owns no table: the model and the schemas are the caller's. Like every ``crud`` it
stages writes with ``flush`` and never commits.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from typing import Protocol

from pydantic import BaseModel
from sqlalchemy import ColumnElement, SQLColumnExpression, func, select
from sqlalchemy import delete as sql_delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Mapped, QueryableAttribute, Session, declared_attr

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.pagination as core_pagination
import core.stored_enum as core_stored_enum
import core.sync as core_sync
import modules.health.computation as health_computation
import modules.health.constants as health_constants
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.models as health_models
import modules.health.schema as health_schema


class Row(health_computation.OwnedRecord, Protocol):
    """The ORM class of a stored, versioned record that belongs to a user."""

    @declared_attr
    def version(cls) -> Mapped[int]:
        """The record's optimistic-concurrency counter."""
        ...

    def __init__(self, **kwargs: object) -> None:
        """Build a row from its column values."""
        ...


class SourcedRow(health_computation.SourcedRecord, Row, Protocol):
    """The ORM class of a record a user has at most one of per day and data source."""


@dataclass(frozen=True)
class RecordSpec[ModelT: Row, ReadT: BaseModel]:
    """What the shared steps need to know about one record type.

    Attributes:
        model: The record's ORM class.
        read_schema: The schema a row is returned as.
        not_found: The detail of the error for a record the user does not have.
        etag_label: How a stale ``If-Match`` names the record.
        sync_type: The record's sync type, which names its deletions.
    """

    model: type[ModelT]
    read_schema: type[ReadT]
    not_found: str
    etag_label: str
    sync_type: str


def source_date_taken_message(day: date_type | None) -> str:
    """Build the detail of the error for a data source's second record on a day.

    Args:
        day: The day the data source already has a record for.

    Returns:
        The error detail.
    """
    return f"This source already has a record for {day}"


def get_owned[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> ModelT:
    """Load a user's row by id.

    Args:
        spec: The record type.
        record_id: The record to load.
        user_id: The record's owner.
        db: Database session.

    Returns:
        The ORM row.

    Raises:
        NotFoundError: If the user has no such record.
    """
    row = db.execute(health_computation.owned_record_statement(spec.model, record_id, user_id)).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError(spec.not_found)
    return row


def exists[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> bool:
    """Report whether a user has a record.

    Args:
        spec: The record type.
        record_id: The record to look for.
        user_id: The record's owner.
        db: Database session.

    Returns:
        True when the user has such a record.
    """
    return bool(db.execute(health_computation.owned_record_exists_statement(spec.model, record_id, user_id)).scalar())


def find_by_id[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> ReadT | None:
    """Retrieve a user's record by id.

    Args:
        spec: The record type.
        record_id: The record to fetch.
        user_id: The record's owner.
        db: Database session.

    Returns:
        The record, or ``None``.
    """
    stmt = health_computation.owned_record_statement(spec.model, record_id, user_id)
    row = db.execute(stmt).scalar_one_or_none()
    return health_computation.to_read_schema(spec.read_schema, row) if row else None


def find_by_date_and_source[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], user_id: uuid.UUID, day: str, data_source_id: uuid.UUID, db: Session
) -> ReadT | None:
    """Retrieve a data source's record for a date, for a record type that has one per day and source.

    Args:
        spec: The record type.
        user_id: The record's owner.
        day: The record's date.
        data_source_id: The data source that wrote the record.
        db: Database session.

    Returns:
        The record, or ``None``.
    """
    stmt = select(spec.model).where(
        spec.model.date == func.date(day),
        spec.model.user_id == user_id,
        spec.model.data_source_id == data_source_id,
    )
    row = db.execute(stmt).scalar_one_or_none()
    return health_computation.to_read_schema(spec.read_schema, row) if row else None


def find_resolved_day[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], user_id: uuid.UUID, day: date_type, order: Sequence[uuid.UUID], db: Session
) -> ReadT | None:
    """Retrieve the record that gives a day's value.

    Args:
        spec: The record type.
        user_id: The record's owner.
        day: The day.
        order: The user's data sources, first wins.
        db: Database session.

    Returns:
        The record of the first data source that has one, or ``None``.
    """
    row = db.execute(health_computation.resolved_rows(spec.model, user_id, order, day, day)).scalar_one_or_none()
    return health_computation.to_read_schema(spec.read_schema, row) if row else None


def count_days[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    since: date_type | None,
    until: date_type | None,
    db: Session,
    conditions: Sequence[ColumnElement[bool]] = (),
) -> int:
    """Count the days a user has a record for, from any data source.

    Args:
        spec: The record type.
        user_id: The records' owner.
        since: Count only days on or after this date.
        until: Count only days on or before this date.
        db: Database session.
        conditions: Further conditions a record of a counted day must meet.

    Returns:
        The number of days.
    """
    stmt = select(func.count(spec.model.date.distinct())).where(
        spec.model.user_id == user_id, *health_computation.date_bounds(spec.model.date, since, until), *conditions
    )
    return db.execute(stmt).scalar_one()


def list_days[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type | None,
    until: date_type | None,
    page_number: int,
    num_records: int,
    db: Session,
    conditions: Sequence[ColumnElement[bool]] = (),
) -> list[tuple[date_type, list[ReadT]]]:
    """Retrieve one page of a user's days, newest first, each with every data source's record.

    Args:
        spec: The record type.
        user_id: The records' owner.
        order: The user's data sources, first wins.
        since: Return only days on or after this date.
        until: Return only days on or before this date.
        page_number: 1-based page.
        num_records: Days per page.
        db: Database session.
        conditions: Further conditions a record of a returned day must meet.

    Returns:
        Each day with its records in ``order``; the first gives the day's value.
    """
    model = spec.model
    days = (
        select(model.date)
        .where(model.user_id == user_id, *health_computation.date_bounds(model.date, since, until), *conditions)
        .distinct()
        .order_by(model.date.desc())
        .offset(core_pagination.page_offset(page_number, num_records))
        .limit(num_records)
    )
    stmt = (
        select(model)
        .where(model.user_id == user_id, model.date.in_(days))
        .order_by(model.date.desc(), health_computation.source_rank_expression(model, order), model.data_source_id)
    )
    return [
        (day, health_computation.to_read_schemas(spec.read_schema, list(rows)))
        for day, rows in groupby(db.execute(stmt).scalars(), key=lambda row: row.date)
    ]


def resolved_average_chart[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    column: QueryableAttribute[object],
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a column per chart bucket, each day counted once with the record that gives its value.

    Args:
        spec: The record type.
        column: The column to average; a day whose record has no value for it is left out.
        user_id: The records' owner.
        order: The user's data sources; a day's record is the first one's that has any.
        since: First day of the charted window.
        until: Last day of the charted window, or ``None`` for no upper bound.
        bucket: The span each point aggregates.
        db: Database session.

    Returns:
        The buckets that hold a value, oldest first.
    """
    resolved = health_computation.resolved_rows(spec.model, user_id, order, since, until).subquery()
    day = health_computation.chart_bucket_expression(resolved.c.date, bucket, since)
    value = resolved.c[column.key]
    stmt = select(day, func.avg(value)).where(value.is_not(None)).group_by(day).order_by(day)
    return [health_schema.HealthChartPoint(date=d, value=float(average)) for d, average in db.execute(stmt).all()]


def count[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    since_column: SQLColumnExpression[date_type],
    since: date_type | None,
    until: date_type | None,
    db: Session,
    conditions: Sequence[ColumnElement[bool]] = (),
) -> int:
    """Count a user's records.

    Args:
        spec: The record type.
        user_id: The records' owner.
        since_column: The column ``since`` and ``until`` are compared against.
        since: Count only records whose ``since_column`` is on or after this date.
        until: Count only records whose ``since_column`` is on or before this date.
        db: Database session.
        conditions: Further conditions a counted record must meet.

    Returns:
        The number of records.
    """
    stmt = health_computation.user_record_count_statement(spec.model, user_id, since_column, since, until, conditions)
    return db.execute(stmt).scalar_one()


def list_page[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    order_column: QueryableAttribute[date_type],
    since_column: SQLColumnExpression[date_type],
    since: date_type | None,
    until: date_type | None,
    page_number: int | None,
    num_records: int | None,
    db: Session,
    conditions: Sequence[ColumnElement[bool]] = (),
) -> list[ReadT]:
    """Retrieve a user's records, newest first, optionally paginated and bounded.

    Args:
        spec: The record type.
        user_id: The records' owner.
        order_column: The column the records are ordered by, descending.
        since_column: The column ``since`` and ``until`` are compared against.
        since: Return only records whose ``since_column`` is on or after this date.
        until: Return only records whose ``since_column`` is on or before this date.
        page_number: 1-based page; paginates only together with ``num_records``.
        num_records: Records per page.
        db: Database session.
        conditions: Further conditions a returned record must meet.

    Returns:
        The records as ``spec.read_schema``.
    """
    stmt = health_computation.user_records_statement(
        spec.model, user_id, order_column, since_column, since, until, page_number, num_records, conditions
    )
    return health_computation.to_read_schemas(spec.read_schema, list(db.execute(stmt).scalars().all()))


def save[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], row: ModelT, db: Session, *, conflict: str | None = None
) -> ReadT:
    """Flush a changed row and read it back.

    Args:
        spec: The record type.
        row: The row whose changes are staged.
        db: Database session.
        conflict: The detail of the ``ConflictError`` raised when the change violates a constraint;
            ``None`` lets the integrity error through.

    Returns:
        The row as ``spec.read_schema``, with the version the flush gave it.

    Raises:
        ConflictError: If ``conflict`` is given and the change violates a constraint.
    """
    try:
        db.flush()
    except IntegrityError as err:
        if conflict is None:
            raise
        raise core_exceptions.ConflictError(conflict) from err
    db.refresh(row)
    return health_computation.to_read_schema(spec.read_schema, row)


def create[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    record: BaseModel,
    db: Session,
    *,
    conflict: str,
    server_values: Mapping[str, object] | None = None,
) -> ReadT:
    """Stage a new record for a user.

    Args:
        spec: The record type.
        user_id: The record's owner.
        record: The record to create.
        db: Database session.
        conflict: The detail of the error raised when the insert violates a constraint.
        server_values: Column values the server sets, which replace the record's own.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the insert violates a constraint.
    """
    values = {**core_stored_enum.to_stored(record.model_dump(exclude_none=False)), **(server_values or {})}
    return add(spec, spec.model(**values, user_id=user_id), db, conflict=conflict)


def create_for_source[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    record: BaseModel,
    db: Session,
    *,
    day: date_type | None,
) -> ReadT:
    """Stage a data source's record for a day.

    Args:
        spec: The record type.
        user_id: The record's owner.
        data_source: The data source that writes the record.
        record: The record to create.
        db: Database session.
        day: The record's day.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the data source already has a record for that day.
    """
    return create(
        spec,
        user_id,
        record,
        db,
        conflict=source_date_taken_message(day),
        server_values={"source": data_source.source, "data_source_id": data_source.id},
    )


def add[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], row: ModelT, db: Session, *, conflict: str
) -> ReadT:
    """Stage a new row.

    Args:
        spec: The record type.
        row: The row to insert.
        db: Database session.
        conflict: The detail of the error raised when the insert violates a constraint.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the insert violates a constraint.
    """
    db.add(row)
    return save(spec, row, db, conflict=conflict)


def _is_stored_value(current: object, value: object) -> bool:
    """Tell whether a value to write is what a column already holds.

    A numeric column loads as a ``Decimal`` of fixed scale while the request carries a float, so the two never
    compare equal and a write that changes nothing would still bump the version. A number is compared at the
    scale the column stores, rounded as PostgreSQL rounds a ``numeric``: a half goes away from zero.

    Args:
        current: The value the row holds.
        value: The value to write.

    Returns:
        True when writing ``value`` leaves the stored value as it is.
    """
    if isinstance(current, Decimal) and isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        number = Decimal(str(value))
        return number.is_finite() and number.quantize(current, rounding=ROUND_HALF_UP) == current
    return current == value


def edit_row[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    row: ModelT,
    changes: BaseModel,
    db: Session,
    *,
    if_match: str,
    conflict: str | None = None,
) -> ReadT:
    """Stage the set fields of an update on a loaded row.

    Args:
        spec: The record type.
        row: The row to change.
        changes: The fields to change; fields that were not set are left alone.
        db: Database session.
        if_match: The ``If-Match`` precondition.
        conflict: The detail of the ``ConflictError`` raised when the change violates a constraint;
            ``None`` lets the integrity error through.

    Returns:
        The updated record.

    Raises:
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: If ``conflict`` is given and the change violates a constraint.
    """
    core_etag.require_if_match(if_match, row.version, spec.etag_label)
    for key, value in core_stored_enum.to_stored(changes.model_dump(exclude_unset=True)).items():
        if not _is_stored_value(getattr(row, key), value):
            setattr(row, key, value)
    return save(spec, row, db, conflict=conflict)


def edit[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    record_id: uuid.UUID,
    user_id: uuid.UUID,
    changes: BaseModel,
    db: Session,
    *,
    if_match: str,
    conflict: str | None = None,
) -> ReadT:
    """Stage an update to a user's record.

    Args:
        spec: The record type.
        record_id: The record to change.
        user_id: The record's owner.
        changes: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.
        conflict: The detail of the ``ConflictError`` raised when the change violates a constraint;
            ``None`` lets the integrity error through.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: If ``conflict`` is given and the change violates a constraint.
    """
    row = get_owned(spec, record_id, user_id, db)
    return edit_row(spec, row, changes, db, if_match=if_match, conflict=conflict)


def delete[ModelT: Row, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str
) -> None:
    """Stage the deletion of a user's record.

    Args:
        spec: The record type.
        record_id: The record to delete.
        user_id: The record's owner.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = get_owned(spec, record_id, user_id, db)
    core_etag.require_if_match(if_match, row.version, spec.etag_label)
    db.delete(row)
    core_sync.record_deletions(db, health_models.HealthRecordDeletion, user_id, [record_id], record_type=spec.sync_type)
    db.flush()


def store_days[ModelT: SourcedRow, ReadT: BaseModel, RecordT: BaseModel](
    spec: RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    records: Mapping[date_type, RecordT],
    db: Session,
    *,
    fill: bool,
    prepare: Callable[[date_type, ReadT | None, RecordT], RecordT] | None = None,
) -> health_contracts.StoredDays:
    """Stage a data source's records of many days, in one locked read and one write.

    The days the source has already are locked until the transaction ends. Such a day takes the fields its record was
    given and keeps the others; with ``fill`` it keeps every value it has and only gains the ones it lacks. A day that
    already holds what it is given is not written, so its ``version`` stays.

    Args:
        spec: The record type.
        user_id: The records' owner.
        data_source: The data source that writes the records.
        records: The record of each day.
        db: Database session.
        fill: Whether a stored value wins over the given one.
        prepare: Turns a day's record into what is written, from the day's stored record or ``None``.

    Returns:
        What was created and updated.

    Raises:
        IntegrityError: If another writer created one of the days first.
    """
    model = spec.model
    rows = db.scalars(
        select(model)
        .where(model.user_id == user_id, model.data_source_id == data_source.id, model.date.in_(records))
        .order_by(model.date)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    stored = {row.date: row for row in rows}
    created, updated = [], []
    for day in sorted(records):
        record = records[day]
        row = stored.get(day)
        if prepare is not None:
            record = prepare(day, health_computation.to_read_schema(spec.read_schema, row) if row else None, record)
        values = core_stored_enum.to_stored(record.model_dump(exclude_unset=True))
        if row is None:
            created.append(model(**values, user_id=user_id, source=data_source.source, data_source_id=data_source.id))
            continue
        if fill:
            changes = {
                name: value for name, value in values.items() if value is not None and getattr(row, name) is None
            }
        else:
            changes = {name: value for name, value in values.items() if not _is_stored_value(getattr(row, name), value)}
        for name, value in changes.items():
            setattr(row, name, value)
        if changes:
            updated.append(row)
    db.add_all(created)
    db.flush()
    return health_contracts.StoredDays(
        created=[row.id for row in created],
        updated=[row.id for row in updated],
        changed_days=[row.date for row in (*created, *updated)],
        unchanged=len(records) - len(created) - len(updated),
    )


def list_stored[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, lock: bool
) -> list[health_contracts.StoredRecord]:
    """Retrieve the day of some of a user's records and whether each was changed, oldest day first.

    Args:
        spec: The record type.
        record_ids: The records to look for.
        user_id: The records' owner.
        db: Database session.
        lock: Whether to keep other writers from the records until the transaction ends.

    Returns:
        The records that exist.
    """
    model = spec.model
    stmt = (
        select(model.id, model.date, model.version)
        .where(model.user_id == user_id, model.id.in_(record_ids))
        .order_by(model.date, model.id)
    )
    if lock:
        stmt = stmt.with_for_update()
    # The version starts at 1 and every change raises it.
    return [
        health_contracts.StoredRecord(id=record_id, date=day, changed=version > 1)
        for record_id, day, version in db.execute(stmt)
    ]


def delete_stored[ModelT: SourcedRow, ReadT: BaseModel](
    spec: RecordSpec[ModelT, ReadT], record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[date_type]:
    """Stage the deletion of some of a user's records.

    Args:
        spec: The record type.
        record_ids: The records to delete.
        user_id: The records' owner.
        db: Database session.

    Returns:
        The days of the records deleted.
    """
    model = spec.model
    deleted = db.execute(
        sql_delete(model).where(model.user_id == user_id, model.id.in_(record_ids)).returning(model.id, model.date)
    ).all()
    core_sync.record_deletions(
        db, health_models.HealthRecordDeletion, user_id, [row_id for row_id, _ in deleted], record_type=spec.sync_type
    )
    return [day for _, day in deleted]


def list_changed[RowT: core_sync.UpdatedAtMixin, ReadT: BaseModel](
    model: type[RowT],
    owner: InstrumentedAttribute[uuid.UUID],
    row_id: InstrumentedAttribute[uuid.UUID],
    read_schema: type[ReadT],
    user_id: uuid.UUID,
    after: core_sync.Position | None,
    until: datetime,
    limit: int,
    db: Session,
    conditions: Sequence[ColumnElement[bool]] = (),
) -> list[ReadT]:
    """Retrieve a user's records changed after a position, oldest change first.

    Args:
        model: The record's ORM class, carrying ``UpdatedAtMixin``.
        owner: The model's owner column.
        row_id: The model's id column.
        read_schema: The schema a row is returned as.
        user_id: The records' owner.
        after: Return records strictly after this ``(updated_at, id)``; ``None`` from the first.
        until: Return only records changed before this instant.
        limit: The most records to return.
        db: Database session.
        conditions: Further conditions a record must meet.

    Returns:
        The records as ``read_schema``, in ``(updated_at, id)`` order.
    """
    return health_computation.to_read_schemas(
        read_schema, core_sync.changed_rows(db, model, owner, row_id, user_id, after, until, limit, conditions)
    )


def list_deletions(
    sync_type: str,
    user_id: uuid.UUID,
    after: core_sync.Position | None,
    until: datetime,
    limit: int,
    db: Session,
) -> list[core_sync.Deletion]:
    """Retrieve a user's deleted records of one type after a position, oldest deletion first.

    Args:
        sync_type: The sync type of the records.
        user_id: The records' owner.
        after: Return deletions strictly after this ``(deleted_at, id)``; ``None`` from the first.
        until: Return only deletions before this instant.
        limit: The most deletions to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    rows = core_sync.deleted_rows(
        db,
        health_models.HealthRecordDeletion,
        user_id,
        after,
        until,
        limit,
        (health_models.HealthRecordDeletion.record_type == sync_type,),
    )
    return [core_sync.Deletion(sync_type, row.record_id, row.deleted_at, (row.deleted_at, row.id)) for row in rows]


def prune_deletions(before: datetime, db: Session) -> int:
    """Stage the removal of the deleted-record tombstones older than an instant.

    Args:
        before: Tombstones of deletions before this instant are removed.
        db: Database session.

    Returns:
        How many were removed.
    """
    return core_sync.prune_tombstones(db, health_models.HealthRecordDeletion, before)
