"""Application logic for health sleep records.

Owns sleep scoring, the ownership check, the interval-to-date resolution and the
transaction boundary. Every write of a record stages ``health_sleep.changed``. What other
modules may consume lives in :mod:`modules.health.health_sleep.integration_service`.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import date
from typing import Any

from pydantic import BaseModel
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


#: The times of a night, whose start is before its end in each pair.
_TIME_PAIRS = (("sleep_start_time_gmt", "sleep_end_time_gmt"), ("sleep_start_time_local", "sleep_end_time_local"))


def _starts_before_it_ends(
    sleep: health_sleep_schema.HealthSleepRead | health_sleep_contracts.HealthSleepImport,
) -> bool:
    """Tell whether a night's start is before its end, in GMT and in local time, where it has both."""
    pairs = ((getattr(sleep, start), getattr(sleep, end)) for start, end in _TIME_PAIRS)
    return all(
        start is None or end is None or core_timezone.to_utc_aware(start) < core_timezone.to_utc_aware(end)
        for start, end in pairs
    )


def _require_consistent(sleep: health_sleep_schema.HealthSleepRead | health_sleep_contracts.HealthSleepImport) -> None:
    """Refuse a sleep record whose times, stages, total or readings contradict each other.

    The total is the time asleep, as Garmin Connect reports it: deep, light and REM sleep, with awake time
    counted apart. So the sleeping stages cannot add up to more than the total, and the total cannot be
    longer than the span from falling asleep to waking. The GMT times bound the total, or the local times
    when there are no GMT times. The lowest reading of a pair cannot exceed its highest. Only what the user, an app or
    an API key writes is checked; a provider's record is stored as :func:`_provider_night` returns it.

    Args:
        sleep: The record the write produces, whole.

    Raises:
        InvalidInputError: If the night starts at or after its end, the stages add up to more than the total, the
            total is longer than the span, or a minimum reading is above its maximum.
    """
    if not _starts_before_it_ends(sleep):
        raise core_exceptions.InvalidInputError("The start of the sleep must be before its end")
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


def _keeps_source_score(
    kind: health_data_sources_constants.DataSourceKind,
    stored: health_sleep_schema.HealthSleepRead | None,
    sent: Mapping[str, object],
) -> bool:
    """Tell whether the scores of a night stay those of the source that writes it.

    An app or an API key that sends an overall score is the owner of the scores until it clears that score. The user
    cannot give a night a score.
    """
    if kind is not health_data_sources_constants.DataSourceKind.CLIENT:
        return False
    if "sleep_score_overall" in sent:
        return sent["sleep_score_overall"] is not None
    return stored is not None and stored.sleep_score_origin == health_sleep_schema.SleepScoreOrigin.PROVIDER


def _checked_and_scored(
    kind: health_data_sources_constants.DataSourceKind,
    stored: health_sleep_schema.HealthSleepRead | None,
    record: BaseModel,
) -> dict[str, object]:
    """Return the fields a write of the user, an app or an API key stores: the ones sent, checked, with the scores.

    The write is checked, and its scores computed, as the stored record with the fields sent laid over it. A change
    that touches no scoring input keeps the stored scores. A night without a duration gets no score of Endurain's, and
    a source that takes over the scores replaces all of Endurain's, also those it does not send.

    Args:
        kind: The kind of the data source that writes.
        stored: The record the write changes, or ``None`` when it creates one.
        record: The fields sent.

    Returns:
        The fields to store.

    Raises:
        InvalidInputError: If the stages, the total, the times or the readings contradict each other.
    """
    sent = record.model_dump(exclude_unset=True)
    keeps_source_score = _keeps_source_score(kind, stored, sent)
    owned = stored is not None and stored.sleep_score_origin == health_sleep_schema.SleepScoreOrigin.PROVIDER
    if keeps_source_score:
        replaced = {} if stored is None or owned else dict.fromkeys(health_sleep_sleep_scoring.SCORE_FIELDS)
        sent = {**replaced, **sent, "sleep_score_origin": health_sleep_schema.SleepScoreOrigin.PROVIDER.value}
    else:
        sent = {name: value for name, value in sent.items() if name not in health_sleep_sleep_scoring.SCORE_FIELDS}
    base = stored if stored is not None else health_sleep_contracts.HealthSleepImport()
    merged = base.model_copy(update=sent)
    _require_consistent(merged)
    rescored = stored is None or owned or bool(health_sleep_sleep_scoring.SCORING_INPUT_FIELDS & sent.keys())
    if keeps_source_score or not rescored:
        return sent
    if merged.total_sleep_seconds is None:
        return {**sent, **dict.fromkeys(health_sleep_sleep_scoring.SCORE_FIELDS), "sleep_score_origin": None}
    health_sleep_sleep_scoring.calculate_and_set_sleep_scores(merged)
    scores = {name: getattr(merged, name) for name in health_sleep_sleep_scoring.SCORE_FIELDS}
    return {**sent, **scores, "sleep_score_origin": health_sleep_schema.SleepScoreOrigin.ENDURAIN.value}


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
    health_sleep: health_sleep_contracts.HealthSleepImportUpdate,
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
    health_sleep: health_sleep_contracts.HealthSleepImport,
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


def _with_score_origin(
    data_source: health_data_sources_contracts.DataSourceRef, record: health_sleep_contracts.HealthSleepImport
) -> health_sleep_contracts.HealthSleepImport:
    """Return a provider's or an archived night with whose its score is, which a night without a score has not.

    Args:
        data_source: The data source that writes the record.
        record: The night; an archived one may say itself whose its score is.

    Returns:
        The night, with ``sleep_score_origin``; taking the score away takes its owner away.
    """
    if record.sleep_score_overall is None:
        cleared = "sleep_score_overall" in record.model_fields_set
        return record.model_copy(update={"sleep_score_origin": None}) if cleared else record
    if record.sleep_score_origin is not None:
        return record
    origin = (
        health_sleep_schema.SleepScoreOrigin.PROVIDER
        if data_source.kind is health_data_sources_constants.DataSourceKind.PROVIDER
        else health_sleep_schema.SleepScoreOrigin.ENDURAIN
    )
    return record.model_copy(update={"sleep_score_origin": origin.value})


def _provider_night(
    data_source: health_data_sources_contracts.DataSourceRef,
    stored: health_sleep_schema.HealthSleepRead | None,
    record: health_sleep_contracts.HealthSleepImport,
    *,
    fill: bool,
) -> health_sleep_contracts.HealthSleepImport:
    """Return a provider's night as it is written: as given, with whose its score is.

    A night whose start would not be before its end next to the stored times keeps the stored ones: the rest of what
    the provider reports is still good, and one night must not stop a sync.

    Args:
        data_source: The provider's data source.
        stored: The record the source has for the day, or ``None``.
        record: The night the provider reports.
        fill: Whether a stored value wins over the given one.

    Returns:
        The night to store.
    """
    night = _with_score_origin(data_source, record)
    if stored is None:
        return night
    given = night.model_dump(exclude_unset=True)
    kept = {name for name in given if fill and getattr(stored, name, None) is not None}
    if _starts_before_it_ends(stored.model_copy(update={name: given[name] for name in given.keys() - kept})):
        return night
    logger.warning(
        "Left out the times of a provider's night, which contradict the stored ones",
        extra=core_logger.context(health_sleep_id=stored.id),
    )
    times = {name for pair in _TIME_PAIRS for name in pair}
    return health_sleep_contracts.HealthSleepImport.model_validate(
        {name: value for name, value in given.items() if name not in times}
    )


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
        data_source: The data source that writes the record.
        health_sleep: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_record_service.upsert_dated(
        user_id,
        _with_score_origin(data_source, health_sleep),
        health_sleep_contracts.HealthSleepImportUpdate,
        lambda day: health_sleep_crud.get_health_sleep_by_date_and_source(user_id, day, data_source.id, db),
        lambda record: _stage_create_health_sleep(user_id, data_source, record, db),
        lambda record_id, update: stage_edit_health_sleep(user_id, record_id, update, db, if_match="*"),
        db,
    )


def stage_store_health_sleep(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    records: Iterable[health_sleep_contracts.HealthSleepImport],
    db: Session,
    *,
    fill: bool = False,
) -> health_contracts.StoredDays:
    """Stage a data source's sleep records of many days, creating a day's record or changing the fields given.

    The change is announced once for all of them. A provider's records are stored as :func:`_provider_night` returns
    them; the ones of an app or an API key are checked and scored like a single record of theirs.

    Args:
        user_id: The records' owner.
        data_source: The data source that writes them.
        records: The records, one per day, each with its ``date``.
        db: Database session.
        fill: Whether to write only what a day the source has already lacks.

    Returns:
        What was created and updated.

    Raises:
        InvalidInputError: If the stages, the total or the readings of a client's record contradict each other.
    """
    provider_writes = data_source.kind is health_data_sources_constants.DataSourceKind.PROVIDER

    def prepare(
        stored: health_sleep_schema.HealthSleepRead | None, record: health_sleep_contracts.HealthSleepImport
    ) -> health_sleep_contracts.HealthSleepImport:
        """Return a night as it is written: a provider's as given; a client's checked and scored."""
        if provider_writes:
            return _provider_night(data_source, stored, record, fill=fill)
        try:
            scored = _checked_and_scored(data_source.kind, stored, record)
        except core_exceptions.InvalidInputError as err:
            raise core_exceptions.InvalidInputError(f"The sleep record of {record.date}: {err.detail}") from err
        return health_sleep_contracts.HealthSleepImport.model_validate(scored)

    days = {record.date: record for record in records if record.date is not None}
    result = health_record_service.store_days(
        health_sleep_crud.SPEC, user_id, data_source, days, db, fill=fill, prepare=prepare
    )
    if result.changed_days:
        health_sleep_event_publishers.publish_sleep_changed(user_id, db)
    return result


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
    data_source = health_data_sources_integration.ensure_writer_source(writer, db)
    record = health_sleep_contracts.HealthSleepImport.model_validate(
        _checked_and_scored(data_source.kind, None, health_sleep)
    )
    created = _stage_create_health_sleep(user_id, data_source, record, db)
    db.commit()
    logger.info("Stored a sleep record", extra=core_logger.context(user_id=user_id))
    return created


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
        current = health_sleep_crud.get_health_sleep_by_id(user_id, health_sleep_id, db)
        # Only the writer's own record gets here, so its source is the writer's: the user, or an app or API key.
        kind = health_data_sources_constants.DataSourceKind(current.source)
        change = health_sleep_contracts.HealthSleepImportUpdate.model_validate(
            _checked_and_scored(kind, current, health_sleep)
        )
        return stage_edit_health_sleep(user_id, health_sleep_id, change, db, if_match=if_match)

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
