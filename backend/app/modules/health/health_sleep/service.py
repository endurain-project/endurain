"""Application logic for health sleep records.

Owns sleep scoring, the ownership check, the interval-to-date resolution and the
transaction boundary. Every write of a record stages ``health_sleep.changed``. What other
modules may consume lives in :mod:`modules.health.health_sleep.integration_service`.
"""

import uuid
from collections.abc import Collection, Iterable
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

import core.date_range as core_date_range
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.timezone as core_timezone
import modules.health.constants as health_constants
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.event_publishers as health_sleep_event_publishers
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_sleep.sleep_scoring as health_sleep_sleep_scoring
import modules.health.record_crud as health_record_crud
import modules.health.record_service as health_record_service
import modules.health.schema as health_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def _source_order(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the order the user's data sources are read in for sleep, first wins."""
    return health_data_sources_integration.effective_order(
        user_id, health_data_sources_constants.HealthMetric.SLEEP, db
    )


#: Minute rounding a provider applies to the stage durations and to the total.
_TOLERANCE_SECONDS = 60


def _require_consistent(sleep: health_sleep_schema.HealthSleepBase | health_sleep_contracts.HealthSleepNew) -> None:
    """Refuse a sleep record whose stages, total or readings contradict each other.

    The total is the time asleep, as Garmin Connect reports it: deep, light and REM sleep, with awake time
    counted apart. So the sleeping stages cannot add up to more than the total, and the total cannot be
    longer than the span from falling asleep to waking. The GMT times bound the total, or the local times
    when there are no GMT times. The lowest reading of a pair cannot exceed its highest. Only manual writes are
    checked; a provider's record is stored as it is.

    Args:
        sleep: The record a manual write produces, whole.

    Raises:
        InvalidInputError: If the stages add up to more than the total, the total is longer than the span,
            or a minimum reading is above its maximum.
    """
    for low, high, name in (
        (sleep.min_heart_rate, sleep.max_heart_rate, "heart rate"),
        (sleep.lowest_spo2_percent, sleep.highest_spo2_percent, "SpO2"),
    ):
        if low is not None and high is not None and low > high:
            raise core_exceptions.InvalidInputError(f"The lowest {name} cannot be above the highest")
    total = sleep.total_sleep_seconds
    if total is None:
        return
    stages = (sleep.deep_sleep_seconds, sleep.light_sleep_seconds, sleep.rem_sleep_seconds)
    if sum(seconds or 0 for seconds in stages) > total + _TOLERANCE_SECONDS:
        raise core_exceptions.InvalidInputError(
            "The deep, light and REM sleep cannot add up to more than the total sleep"
        )
    start, end = (
        (sleep.sleep_start_time_gmt, sleep.sleep_end_time_gmt)
        if sleep.sleep_start_time_gmt is not None and sleep.sleep_end_time_gmt is not None
        else (sleep.sleep_start_time_local, sleep.sleep_end_time_local)
    )
    if (
        start is not None
        and end is not None
        and total
        > (core_timezone.to_utc_aware(end) - core_timezone.to_utc_aware(start)).total_seconds() + _TOLERANCE_SECONDS
    ):
        raise core_exceptions.InvalidInputError(
            "The total sleep cannot be longer than the time between the start and the end"
        )


def list_health_sleep(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> core_pagination.Page[health_sleep_schema.HealthSleepListItem]:
    """List one page of a user's sleep records, from every data source, with their total.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page.
        num_records: Records per page.
        interval: Return only records within this interval, looking back from today; ignored when
            ``date_range`` is set.
        date_range: Return only records within these inclusive dates instead of the interval.
        has_resting_heart_rate: Return only nights with (``True``) or without (``False``) a resting heart rate.
        has_overnight_hrv: Return only nights with (``True``) or without (``False``) an overnight HRV.

    Returns:
        The page of records; ``total`` counts every record the window and the filter keep.
    """
    return health_record_service.list_page(
        user_id,
        interval,
        date_range,
        page_number,
        num_records,
        lambda since, until: health_sleep_crud.get_health_sleep_number_by_user_id(
            user_id,
            db,
            since,
            until,
            has_resting_heart_rate=has_resting_heart_rate,
            has_overnight_hrv=has_overnight_hrv,
        ),
        lambda since, until: health_sleep_crud.get_health_sleep_list_items_by_user_id(
            user_id,
            db,
            page_number,
            num_records,
            since,
            until,
            has_resting_heart_rate=has_resting_heart_rate,
            has_overnight_hrv=has_overnight_hrv,
        ),
        db,
    )


def list_health_sleep_days(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
    has_resting_heart_rate: bool | None = None,
    has_overnight_hrv: bool | None = None,
) -> core_pagination.Page[health_schema.HealthDayRead[health_sleep_schema.HealthSleepListItem]]:
    """List one page of a user's days with sleep, each with every data source's record.

    Args:
        user_id: The records' owner.
        db: Database session.
        page_number: 1-based page.
        num_records: Days per page.
        interval: Return only days within this interval, looking back from today; ignored when
            ``date_range`` is set.
        date_range: Return only days within these inclusive dates instead of the interval.
        has_resting_heart_rate: Return only days whose value is a night with (``True``) or without (``False``) a
            resting heart rate.
        has_overnight_hrv: Return only days whose value is a night with (``True``) or without (``False``) an
            overnight HRV.

    Returns:
        The page of days, newest first; ``total`` counts every day the window and the filter keep.
    """
    order = _source_order(user_id, db)
    return health_record_service.list_page(
        user_id,
        interval,
        date_range,
        page_number,
        num_records,
        lambda since, until: health_sleep_crud.count_days(
            user_id,
            order,
            db,
            since,
            until,
            has_resting_heart_rate=has_resting_heart_rate,
            has_overnight_hrv=has_overnight_hrv,
        ),
        lambda since, until: health_sleep_crud.list_days(
            user_id,
            order,
            page_number,
            num_records,
            db,
            since,
            until,
            has_resting_heart_rate=has_resting_heart_rate,
            has_overnight_hrv=has_overnight_hrv,
        ),
        db,
    )


def get_resolved_health_sleep(user_id: uuid.UUID, day: date, db: Session) -> health_sleep_schema.HealthSleepRead | None:
    """Return the sleep record that gives a day's value.

    Args:
        user_id: The record's owner.
        day: The day.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one; ``None`` for a day without any.
    """
    return health_sleep_crud.get_resolved_day(user_id, day, _source_order(user_id, db), db)


def list_resting_heart_rates(
    user_id: uuid.UUID, start_date: date | None, end_date: date, db: Session
) -> list[tuple[date, float]]:
    """List the resting heart rate of a user's nights in a date range, oldest first.

    Args:
        user_id: The records' owner.
        start_date: The first night listed, or ``None`` for no lower bound.
        end_date: The last night listed.
        db: Database session.

    Returns:
        One ``(date, resting heart rate)`` pair per date in the range whose night, the one of the first data source
        in the user's order, has a resting heart rate.
    """
    return health_sleep_crud.list_resting_heart_rates(user_id, _source_order(user_id, db), start_date, end_date, db)


def stage_edit_health_sleep(
    user_id: uuid.UUID,
    health_sleep_id: uuid.UUID,
    health_sleep: health_sleep_contracts.HealthSleepChange,
    db: Session,
    *,
    if_match: str,
) -> health_sleep_schema.HealthSleepRead:
    """Stage an update to a sleep record, and that the user's sleep changed.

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
        PreconditionFailedError: If the record changed since the client read it.
    """
    updated = health_sleep_crud.edit_health_sleep(user_id, health_sleep_id, health_sleep, db, if_match=if_match)
    health_sleep_event_publishers.publish_sleep_changed(user_id, db)
    return updated


def _stage_create_health_sleep(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_sleep: health_sleep_contracts.HealthSleepNew,
    db: Session,
) -> health_sleep_schema.HealthSleepRead:
    """Stage a new sleep record, and that the user's sleep changed.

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
    created = health_sleep_crud.create_health_sleep(user_id, data_source, health_sleep, db)
    health_sleep_event_publishers.publish_sleep_changed(user_id, db)
    return created


def _stage_upsert(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_sleep: health_sleep_contracts.HealthSleepImport,
    db: Session,
) -> health_sleep_schema.HealthSleepRead:
    """Stage a data source's sleep record, or an update to the record it has for the same date.

    The record is stored as given: scoring is the caller's business.

    A writer that creates the date first, on this replica or another, is not an error: the
    record it created is updated instead.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record; the record takes its kind as ``source``.
        health_sleep: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    health_sleep.source = data_source.kind
    return health_record_service.upsert_dated(
        user_id,
        health_sleep,
        health_sleep_contracts.HealthSleepImportUpdate,
        lambda day: health_sleep_crud.get_health_sleep_by_date_and_source(user_id, day, data_source.id, db),
        lambda record: _stage_create_health_sleep(user_id, data_source, record, db),
        lambda record_id, update: stage_edit_health_sleep(user_id, record_id, update, db, if_match="*"),
        db,
    )


def stage_upsert_health_sleep(
    user_id: uuid.UUID, health_sleep: health_sleep_contracts.HealthSleepImport, db: Session
) -> health_sleep_schema.HealthSleepRead:
    """Stage a sleep record of the user's manual or Garmin Connect source, or an update to the one it has.

    The record is stored as given: scoring is the caller's business.

    Args:
        user_id: The record's owner.
        health_sleep: The record to store; its ``source`` names the data source.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    data_source = health_data_sources_integration.ensure_kind_source(
        user_id, health_data_sources_constants.DataSourceKind(health_sleep.source), db
    )
    return _stage_upsert(user_id, data_source, health_sleep, db)


def stage_fill_health_sleep(
    user_id: uuid.UUID,
    kind: health_data_sources_constants.DataSourceKind,
    records: Iterable[health_sleep_contracts.HealthSleepImport],
    db: Session,
) -> health_contracts.FilledRecords:
    """Stage sleep records of many days, writing only what a day the source has already lacks.

    The change is announced once for all of them. The records are stored as given: scoring is the caller's business.

    Args:
        user_id: The records' owner.
        kind: The kind of the data source that writes them, ``manual`` or ``garmin``.
        records: The records, one per day, each with its ``date``.
        db: Database session.

    Returns:
        What was created and updated.
    """
    days = {record.date: record for record in records if record.date is not None}
    filled = health_record_service.fill_days(health_sleep_crud.SPEC, user_id, kind, days, db)
    if filled.changed_days:
        health_sleep_event_publishers.publish_sleep_changed(user_id, db)
    return filled


def list_stored_health_sleep(
    record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, lock: bool
) -> list[health_contracts.StoredRecord]:
    """List the day of some of a user's sleep records and whether each was changed, oldest day first.

    Args:
        record_ids: The records to look for.
        user_id: The records' owner.
        db: Database session.
        lock: Whether to keep other writers from the records until the transaction ends.

    Returns:
        The records that exist.
    """
    return health_record_crud.list_stored(health_sleep_crud.SPEC, record_ids, user_id, db, lock=lock)


def stage_delete_stored_health_sleep(record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of some of a user's sleep records; one the user does not have is ignored.

    Args:
        record_ids: The records to delete.
        user_id: The records' owner.
        db: Database session.
    """
    if health_record_crud.delete_stored(health_sleep_crud.SPEC, record_ids, user_id, db):
        health_sleep_event_publishers.publish_sleep_changed(user_id, db)


def create_health_sleep(
    writer: health_data_sources_contracts.Writer, health_sleep: health_sleep_schema.HealthSleepCreate, db: Session
) -> health_sleep_schema.HealthSleepRead:
    """Create a sleep record of the writer's data source for a day, and commit.

    Args:
        writer: Who is writing.
        health_sleep: The record to create; a missing date is the user's local today.
        db: Database session.

    Returns:
        The created record.

    Raises:
        ConflictError: If the writer's data source already has a record for that date.
        InvalidInputError: If the stages, the total or the readings contradict each other.
    """
    user_id = writer.user_id
    if health_sleep.date is None:
        health_sleep.date = users_integration.local_today(user_id, db)
    else:
        health_record_service.require_not_future(user_id, health_sleep.date, db, what="A sleep record")
    _require_consistent(health_sleep)
    health_sleep_sleep_scoring.calculate_and_set_sleep_scores(health_sleep)
    data_source = health_data_sources_integration.ensure_writer_source(writer, db)
    created = _stage_create_health_sleep(user_id, data_source, health_sleep, db)
    db.commit()
    logger.info("Stored a sleep record", extra=core_logger.context(user_id=user_id))
    return created


def _check_and_score_edit(
    user_id: uuid.UUID, health_sleep_id: uuid.UUID, health_sleep: health_sleep_schema.HealthSleepUpdate, db: Session
) -> None:
    """Refuse an update that makes the record contradict itself, and set the scores it produces.

    The update is checked, and its scores computed, as the stored record with the update's fields laid over it. An
    update that sends no scoring input keeps the stored scores, and scores the client sends never reach the record.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record the update changes.
        health_sleep: The update; its score fields are set in place.
        db: Database session.

    Raises:
        NotFoundError: If the user has no such record.
        InvalidInputError: If the stages, the total or the readings contradict each other.
    """
    stored = health_sleep_crud.get_health_sleep_by_id(user_id, health_sleep_id, db)
    health_sleep.model_fields_set.difference_update(health_sleep_sleep_scoring.SCORE_FIELDS)
    sent = health_sleep.model_dump(exclude_unset=True)
    merged = stored.model_copy(update=sent)
    _require_consistent(merged)
    if not health_sleep_sleep_scoring.SCORING_INPUT_FIELDS & sent.keys():
        return
    health_sleep_sleep_scoring.calculate_and_set_sleep_scores(merged)
    for field in health_sleep_sleep_scoring.SCORE_FIELDS:
        setattr(health_sleep, field, getattr(merged, field))


def edit_health_sleep(
    writer: health_data_sources_contracts.Writer,
    health_sleep_id: uuid.UUID,
    health_sleep: health_sleep_schema.HealthSleepUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_sleep_schema.HealthSleepRead:
    """Score and update a sleep record, and commit.

    Args:
        writer: Who is writing.
        health_sleep_id: The record to change.
        health_sleep: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
        PermissionDeniedError: If another data source wrote the record.
        InvalidInputError: If the new date is after the user's local today, or the stages, the total or the
            readings contradict each other.
        PreconditionFailedError: If the record changed since the client read it.
        ConflictError: If the data source already has a record for the new date.
    """
    user_id = writer.user_id
    stored = get_health_sleep(user_id, health_sleep_id, db)
    health_record_service.require_own_source(writer, stored.id, stored.data_source_id, db, kind="health_sleep")
    health_record_service.require_not_future(user_id, health_sleep.date, db, what="A sleep record")

    def stage() -> health_sleep_schema.HealthSleepRead:
        _check_and_score_edit(user_id, health_sleep_id, health_sleep, db)
        return stage_edit_health_sleep(user_id, health_sleep_id, health_sleep, db, if_match=if_match)

    updated = health_record_service.commit_write(
        health_sleep_crud.SPEC,
        health_sleep_id,
        user_id,
        stage,
        db,
        log_message="Edited a sleep record",
    )
    return updated


def get_health_sleep(
    user_id: uuid.UUID, health_sleep_id: uuid.UUID, db: Session
) -> health_sleep_schema.HealthSleepRead:
    """Return one of a user's sleep records.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record to fetch.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
    """
    return health_record_service.get_open_record(health_sleep_crud.SPEC, health_sleep_id, user_id, db)


def delete_health_sleep(user_id: uuid.UUID, health_sleep_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a sleep record and commit.

    Args:
        user_id: The record's owner.
        health_sleep_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """

    def stage() -> None:
        health_sleep_crud.delete_health_sleep(user_id, health_sleep_id, db, if_match=if_match)
        health_sleep_event_publishers.publish_sleep_changed(user_id, db)

    health_record_service.commit_write(
        health_sleep_crud.SPEC, health_sleep_id, user_id, stage, db, log_message="Deleted a sleep record"
    )


def get_health_sleep_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's total sleep seconds over an interval.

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
        lambda since, until, bucket: health_sleep_crud.get_health_sleep_chart(user_id, order, since, until, bucket, db),
        db,
    )


def get_health_sleep_resting_heart_rate_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's resting heart rate over an interval.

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
        lambda since, until, bucket: health_sleep_crud.get_health_sleep_resting_heart_rate_chart(
            user_id, order, since, until, bucket, db
        ),
        db,
    )


def get_health_sleep_overnight_hrv_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's overnight HRV over an interval.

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
        lambda since, until, bucket: health_sleep_crud.get_health_sleep_overnight_hrv_chart(
            user_id, order, since, until, bucket, db
        ),
        db,
    )


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the sleep records of a profile archive for a user, each with the data source it had.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the sleep records read those of the data sources.
        db: Database session.

    Returns:
        The number of records staged.
    """
    return health_record_service.restore_sourced_records(
        records, health_sleep_contracts.HealthSleepImport, _stage_upsert, user_id, ids, db, kind="health_sleep"
    )
