"""Application steps the health packages run identically on their per-user records.

The service-layer counterpart of :mod:`modules.health.record_crud`: committing a staged write under the
version-race guard, charting a metric over an interval, and how far back an account's records are served.
A package passes the :class:`RecordSpec` its ``crud`` describes the record with, and the callables that stage
or read what is specific to it.
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.date_range as core_date_range
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync as core_sync
import modules.health.computation as health_computation
import modules.health.constants as health_constants
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.record_crud as health_record_crud
import modules.health.schema as health_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


class _DatedRecord(Protocol):
    """A record that is stored once per day and data source; only its id is read."""

    id: uuid.UUID


class _DatedInput(Protocol):
    """A record to store once per day and data source; without a date it is stored for the user's local today."""

    date: date | None

    def model_dump(self, *, exclude_unset: bool = ...) -> dict[str, object]:
        """Return the record's fields, or only the ones it was given."""
        ...


def _local_day(user_id: uuid.UUID, when: date | datetime, db: Session) -> date:
    """Return the day a record counts on: an instant is the day it falls on in the user's own time zone.

    Args:
        user_id: The record's owner.
        when: The record's date or instant.
        db: Database session.

    Returns:
        The day.
    """
    if isinstance(when, datetime):
        return when.astimezone(ZoneInfo(users_integration.resolve_timezone(user_id, db))).date()
    return when


def first_open_day(user_id: uuid.UUID, db: Session) -> date | None:
    """Return the first day whose health records are served to an account.

    Args:
        user_id: The records' owner.
        db: Database session.

    Returns:
        The day, counted back from the user's local today, or ``None`` when nothing limits the account.
    """
    days = users_integration.get_account_limits(user_id, db).health_detail_days
    return None if days is None else users_integration.local_today(user_id, db) - timedelta(days=days)


def require_open(user_id: uuid.UUID, record_id: uuid.UUID, when: date | datetime, db: Session) -> None:
    """Refuse a record older than the days the account sees.

    Args:
        user_id: The record's owner.
        record_id: The record, for the log.
        when: The record's date or instant.
        db: Database session.

    Raises:
        HealthDataLockedError: If the record is older.
    """
    first_day = first_open_day(user_id, db)
    if first_day is None or _local_day(user_id, when, db) >= first_day:
        return
    logger.warning(
        "Refused a health record outside the account's window",
        extra=core_logger.context(user_id=user_id, record_id=record_id),
    )
    raise core_exceptions.HealthDataLockedError()


def require_not_future(user_id: uuid.UUID, when: date | datetime | None, db: Session, *, what: str) -> None:
    """Refuse a manual record dated after the user's local today.

    An instant counts as the day it falls on in the user's own time zone.

    Args:
        user_id: The record's owner.
        when: The date or instant the client sent, or ``None`` when it sent none.
        db: Database session.
        what: The record as the error names it, such as ``"A weight"``.

    Raises:
        InvalidInputError: If the date is after the user's local today.
    """
    if when is None:
        return
    if _local_day(user_id, when, db) > users_integration.local_today(user_id, db):
        raise core_exceptions.InvalidInputError(f"{what} cannot be dated in the future")


def require_own_source(
    writer: health_data_sources_contracts.Writer,
    record_id: uuid.UUID,
    data_source_id: uuid.UUID,
    db: Session,
    *,
    kind: str,
) -> None:
    """Refuse a change to a record that another data source than the writer's wrote.

    Args:
        writer: Who is writing.
        record_id: The record to change.
        data_source_id: The data source that wrote it.
        db: Database session.
        kind: The record kind, for the log.

    Raises:
        PermissionDeniedError: If another data source wrote the record.
    """
    data_source = health_data_sources_integration.find_writer_source(writer, db)
    if data_source is not None and data_source.id == data_source_id:
        return
    logger.warning(
        "Refused an edit of another data source's record",
        extra=core_logger.context(user_id=writer.user_id, record_id=record_id, kind=kind),
    )
    raise core_exceptions.PermissionDeniedError(
        "This record belongs to another data source. Add a record of your own for the day instead."
    )


def commit_write[ModelT: health_record_crud.Row, ReadT: BaseModel, ResultT](
    spec: health_record_crud.RecordSpec[ModelT, ReadT],
    record_id: uuid.UUID,
    user_id: uuid.UUID,
    write: Callable[[], ResultT],
    db: Session,
    *,
    log_message: str,
) -> ResultT:
    """Run a staged write to a user's record, commit it and log the change.

    Args:
        spec: The record type.
        record_id: The record the write changes.
        user_id: The record's owner.
        write: Stages the write.
        db: Database session.
        log_message: What the committed write did, logged at INFO.

    Returns:
        What ``write`` returned.

    Raises:
        NotFoundError: If the user has no such record, or it was deleted before the commit.
        PreconditionFailedError: If the record changed since the client read it.
    """
    with core_etag.refuse_stale_write(
        db, spec.etag_label, lambda: health_record_crud.exists(spec, record_id, user_id, db), spec.not_found
    ):
        result = write()
        db.commit()
    logger.info(log_message, extra=core_logger.context(user_id=user_id, record_id=record_id))
    return result


def get_record[ModelT: health_record_crud.Row, ReadT: BaseModel](
    spec: health_record_crud.RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> ReadT:
    """Return one of a user's records.

    Args:
        spec: The record type.
        record_id: The record to fetch.
        user_id: The record's owner.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
    """
    row = health_record_crud.get_owned(spec, record_id, user_id, db)
    return health_computation.to_read_schema(spec.read_schema, row)


def get_open_record[ModelT: health_record_crud.SourcedRow, ReadT: BaseModel](
    spec: health_record_crud.RecordSpec[ModelT, ReadT], record_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> ReadT:
    """Return one of a user's records of a day, unless it is older than the days the account sees.

    Args:
        spec: The record type.
        record_id: The record to fetch.
        user_id: The record's owner.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
    """
    row = health_record_crud.get_owned(spec, record_id, user_id, db)
    require_open(user_id, record_id, row.date, db)
    return health_computation.to_read_schema(spec.read_schema, row)


def window(
    user_id: uuid.UUID,
    interval: health_constants.Interval | None,
    date_range: core_date_range.DateRange,
    db: Session,
) -> tuple[date | None, date | None]:
    """Resolve the first and last day a list or chart serves, never before the days the account sees.

    Args:
        user_id: The records' owner.
        interval: The interval looking back from today, if any; ignored when ``date_range`` is set.
        date_range: The inclusive dates the client gave, if any.
        db: Database session.

    Returns:
        The first and the last day to include; ``None`` for a side with no bound.
    """
    since, until = health_computation.window_bounds(
        interval, date_range, lambda: users_integration.local_today(user_id, db)
    )
    first_day = first_open_day(user_id, db)
    if first_day is not None and (since is None or since < first_day):
        since = first_day
    return since, until


def chart_window(
    user_id: uuid.UUID, interval: health_constants.Interval, date_range: core_date_range.DateRange, db: Session
) -> tuple[date, date | None]:
    """Resolve the first and last day a chart covers.

    Args:
        user_id: The records' owner.
        interval: The window to chart, looking back from today; ignored when ``date_range`` is set.
        date_range: The inclusive dates to chart instead of the interval.
        db: Database session.

    Returns:
        The first day, which is the earliest possible date when nothing bounds the start, and the last day or
        ``None`` for no upper bound.
    """
    since, until = window(user_id, interval, date_range, db)
    return (date.min if since is None else since), until


def chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    date_range: core_date_range.DateRange,
    fetch: Callable[[date, date | None, health_constants.ChartBucket], list[health_schema.HealthChartPoint]],
    db: Session,
) -> health_schema.HealthChartSeries:
    """Chart a user's metric over a window in the finest bucket that keeps it readable.

    Args:
        user_id: The records' owner.
        interval: The window to chart, looking back from today; ignored when ``date_range`` is set.
        date_range: The inclusive dates to chart instead of the interval; a missing start opens at the first
            record.
        fetch: Reads the metric's points from the given first and last day (``None`` for no upper bound),
            aggregated in the given bucket.
        db: Database session.

    Returns:
        The window's buckets, one point per bucket that holds a value.
    """
    since, until = chart_window(user_id, interval, date_range, db)
    bucket, points = health_computation.chart_points(lambda bucket: fetch(since, until, bucket))
    return health_schema.HealthChartSeries(bucket=bucket, points=points)


def list_page[RecordT](
    user_id: uuid.UUID,
    interval: health_constants.Interval | None,
    date_range: core_date_range.DateRange,
    page_number: int,
    num_records: int,
    count: Callable[[date | None, date | None], int],
    fetch: Callable[[date | None, date | None], list[RecordT]],
    db: Session,
) -> core_pagination.Page[RecordT]:
    """List one page of a user's records within a window, with their total.

    Args:
        user_id: The records' owner.
        interval: Return only records within this interval, looking back from today; ``None`` returns them
            all. Ignored when ``date_range`` is set.
        date_range: Return only records within these inclusive dates instead of the interval.
        page_number: 1-based page.
        num_records: Records per page.
        count: Counts the records between the given first and last day (``None`` for no bound).
        fetch: Reads the page's records between the given first and last day (``None`` for no bound).
        db: Database session.

    Returns:
        The page of records; ``total`` counts every record within the window that is served to the account.
    """
    since, until = window(user_id, interval, date_range, db)
    return core_pagination.Page.build(fetch(since, until), count(since, until), page_number, num_records)


def upsert_dated[RecordT: _DatedRecord, CreateT: _DatedInput, UpdateT: BaseModel](
    user_id: uuid.UUID,
    record: CreateT,
    to_update: type[UpdateT],
    find: Callable[[str], RecordT | None],
    create: Callable[[CreateT], RecordT],
    edit: Callable[[uuid.UUID, UpdateT], RecordT],
    db: Session,
) -> RecordT:
    """Stage a data source's record for a day, or an update to the record it already has for that day.

    A record without a date is stored for the user's own local today. A writer that creates the day first,
    on this replica or another, is not an error: the record it created is updated instead. An update leaves the
    fields the record was not given as they are.

    Args:
        user_id: The record's owner.
        record: The record to store; a missing date is set to the user's local today.
        to_update: The update schema the record is converted to when the day already has a record.
        find: Reads the data source's record for the given ISO date, or ``None``.
        create: Stages a new record.
        edit: Stages an update to the record with the given id, overwriting whatever version it holds.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the day's record cannot be created or found.
    """
    if record.date is None:
        # The request carries no timezone, so the day is the athlete's own.
        record.date = users_integration.local_today(user_id, db)

    day = record.date.isoformat()
    update = to_update(**record.model_dump(exclude_unset=True))
    return health_computation.upsert_for_day(
        find=lambda: find(day),
        create=lambda: create(record),
        edit=lambda record_id: edit(record_id, update),
        db=db,
    )


def store_days[ModelT: health_record_crud.SourcedRow, ReadT: BaseModel, RecordT: BaseModel](
    spec: health_record_crud.RecordSpec[ModelT, ReadT],
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    records: Mapping[date, RecordT],
    db: Session,
    *,
    fill: bool,
    prepare: Callable[[date, ReadT | None, RecordT], RecordT] | None = None,
) -> health_contracts.StoredDays:
    """Stage a data source's records of many days, as a provider sync, an app's batch or an import has them.

    A day the source has already takes the fields its record was given, or with ``fill`` only the ones it lacks. A
    writer that creates one of the days first, on this replica or another, is not an error: the days are read again
    and its record is updated.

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
        IntegrityError: If other writers keep creating the days first under every attempt.
    """
    if not records:
        return health_contracts.StoredDays(created=(), updated=(), changed_days=(), unchanged=0)

    def store() -> health_contracts.StoredDays:
        """Stage the days once."""
        return health_record_crud.store_days(spec, user_id, data_source, records, db, fill=fill, prepare=prepare)

    for _ in range(health_constants.UPSERT_ATTEMPTS - 1):
        try:
            with db.begin_nested():
                return store()
        except IntegrityError:
            logger.debug("A day was created while it was stored", extra=core_logger.context(user_id=user_id))
    return store()


def restore_archived_records[CreateT: BaseModel](
    records: list[dict[str, Any]],
    schema: type[CreateT],
    stage: Callable[[uuid.UUID, CreateT, Session], bool | BaseModel],
    user_id: uuid.UUID,
    db: Session,
    *,
    kind: str,
    server_derived: frozenset[str] = frozenset(),
) -> int:
    """Stage the records of one kind from a profile archive for a user.

    A row is validated as ``schema`` without the identity the archive carries and without the fields the
    server derives on write; an invalid row is logged and skipped.

    Args:
        records: The archived rows of the kind.
        schema: The schema an archived row is validated as.
        stage: Stages a record for a user; returns ``False`` when it kept a record the user already has.
        user_id: The importing user.
        db: Database session.
        kind: The record kind, for the log.
        server_derived: Archived fields the server derives on write, which are dropped.

    Returns:
        The number of records staged.
    """
    staged = 0
    skipped = 0
    for row in records:
        fields = {
            key: value
            for key, value in users_profile_contracts.without_row_identity(row).items()
            if key not in server_derived
        }
        try:
            record = schema.model_validate(fields)
        except ValidationError:
            logger.warning("Skipped an invalid health record", extra=core_logger.context(kind=kind))
            continue
        if stage(user_id, record, db) is False:
            skipped += 1
        else:
            staged += 1
    logger.debug("Imported health records", extra=core_logger.context(kind=kind, count=staged, skipped=skipped))
    return staged


def restore_sourced_records[CreateT: health_data_sources_contracts.SourcedImport](
    records: list[dict[str, Any]],
    schema: type[CreateT],
    upsert: Callable[[uuid.UUID, health_data_sources_contracts.DataSourceRef, CreateT, Session], BaseModel],
    user_id: uuid.UUID,
    ids: users_profile_contracts.ProfileIdMaps,
    db: Session,
    *,
    kind: str,
) -> int:
    """Stage the records of one kind from a profile archive for a user, each with the data source it had.

    A record whose data source is not in the archive goes to the user's manual source or to the one of the provider its
    ``source`` names; one an app or an API key wrote has no such source, and is skipped.

    Args:
        records: The archived rows of the kind.
        schema: The schema an archived row is validated as.
        upsert: Stages a data source's record for a user, or an update to the one it has for the day.
        user_id: The importing user.
        ids: The ids restored by earlier sections, which hold those of the data sources.
        db: Database session.
        kind: The record kind, for the log.

    Returns:
        The number of records staged.
    """
    resolve = health_data_sources_integration.archived_source_resolver(user_id, ids, db)

    def stage(owner_id: uuid.UUID, record: CreateT, session: Session) -> bool | BaseModel:
        """Stage an archived record, or return ``False`` when its data source is not in the archive."""
        data_source = resolve(record.data_source_id, record.source)
        return False if data_source is None else upsert(owner_id, data_source, record, session)

    return restore_archived_records(records, schema, stage, user_id, db, kind=kind)


def prune_deletions(db: Session) -> int:
    """Remove the deleted-record tombstones kept past their retention and commit.

    Args:
        db: Database session.

    Returns:
        How many were removed.
    """
    removed = health_record_crud.prune_deletions(datetime.now(UTC) - core_sync.TOMBSTONE_RETENTION, db)
    db.commit()
    logger.info("Pruned deleted health record tombstones", extra=core_logger.context(count=removed))
    return removed
