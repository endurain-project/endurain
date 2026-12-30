"""Application logic for health weight records.

Owns the BMI rule (it needs the user's height; a manual write always derives it), the ownership check, the
interval-to-date resolution and the transaction boundary. What other modules may
consume lives in :mod:`modules.health.health_weight.integration_service`.
"""

import math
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
import modules.health.health_weight.bmi as health_weight_bmi
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.crud as health_weight_crud
import modules.health.health_weight.event_publishers as health_weight_event_publishers
import modules.health.health_weight.schema as health_weight_schema
import modules.health.record_crud as health_record_crud
import modules.health.record_service as health_record_service
import modules.health.schema as health_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)

#: The decimal and the whole-number fields an archive may hold as text.
_FLOAT_FIELDS = (
    "weight_kg",
    "bmi",
    "body_fat_percent",
    "body_water_percent",
    "bone_mass_kg",
    "muscle_mass_kg",
    "visceral_fat",
)
_INT_FIELDS = ("physique_rating", "metabolic_age")

#: Two weights this close, in kilograms, are the same one: a weight is stored with two decimals.
_WEIGHT_TOLERANCE_KG = 0.01


def _source_order(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the order the user's data sources are read in for weight, first wins."""
    return health_data_sources_integration.effective_order(
        user_id, health_data_sources_constants.HealthMetric.WEIGHT, db
    )


def _user_height_cm(user_id: uuid.UUID, db: Session) -> float | None:
    """Return the user's height in centimeters, or ``None`` when unknown.

    Args:
        user_id: The user to look up.
        db: Database session.

    Returns:
        The height, or ``None``.
    """
    user = users_integration.get_user(user_id, db)
    return float(user.height) if user is not None and user.height is not None else None


def _with_bmi[RecordT: (health_weight_schema.HealthWeightCreate, health_weight_schema.HealthWeightUpdate)](
    health_weight: RecordT, user_id: uuid.UUID, db: Session
) -> RecordT:
    """Return the record with its BMI derived from the user's height.

    Args:
        health_weight: The record to complete.
        user_id: The record's owner.
        db: Database session.

    Returns:
        A copy carrying the calculated BMI.
    """
    bmi = health_weight_bmi.calculate_bmi(health_weight.weight_kg, _user_height_cm(user_id, db))
    return health_weight.model_copy(update={"bmi": bmi})


def list_health_weight(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_weight_schema.HealthWeightRead]:
    """List one page of a user's weight records, from every data source, with their total.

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
        lambda since, until: health_weight_crud.get_health_weight_number_by_user_id(user_id, db, since, until),
        lambda since, until: health_weight_crud.get_health_weight_by_user_id(
            user_id, db, page_number, num_records, since, until
        ),
        db,
    )


def list_health_weight_days(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    interval: health_constants.Interval | None = None,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> core_pagination.Page[health_schema.HealthDayRead[health_weight_schema.HealthWeightRead]]:
    """List one page of a user's days with weight, each with every data source's record.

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
        lambda since, until: health_weight_crud.count_days(user_id, db, since, until),
        lambda since, until: health_weight_crud.list_days(user_id, order, page_number, num_records, db, since, until),
        db,
    )


def get_latest_health_weight(
    user_id: uuid.UUID, on_or_before: date, db: Session
) -> health_weight_schema.HealthWeightRead | None:
    """Return the record that gives the value of a user's most recent day with a weight.

    Args:
        user_id: The record's owner.
        on_or_before: The last day a record may be dated, the user's today.
        db: Database session.

    Returns:
        The record of the first data source, in the user's order, that has one for that day; ``None`` without any.
    """
    return health_weight_crud.get_latest_resolved_weight(user_id, on_or_before, _source_order(user_id, db), db)


def list_resolved_health_weight(user_id: uuid.UUID, db: Session) -> list[health_weight_schema.HealthWeightRead]:
    """Return the record that gives the value of each of a user's days with a weight.

    Args:
        user_id: The records' owner.
        db: Database session.

    Returns:
        One record per day, oldest first.
    """
    return health_weight_crud.list_resolved_health_weight(user_id, _source_order(user_id, db), db)


def stage_create_health_weight(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_weight: health_weight_schema.HealthWeightCreate,
    db: Session,
) -> health_weight_schema.HealthWeightRead:
    """Stage a new manually entered weight record, deriving its BMI from the user's height.

    A BMI the client sent is ignored: it could contradict the weight and height the record is made of.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_weight: The record to create.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the data source already has a record for that date.
    """
    created = health_weight_crud.create_health_weight(user_id, data_source, _with_bmi(health_weight, user_id, db), db)
    health_weight_event_publishers.publish_weight_changed(user_id, [created.date], db)
    return created


def _stage_upsert_create(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_weight: health_weight_contracts.HealthWeightImport,
    db: Session,
) -> health_weight_schema.HealthWeightRead:
    """Stage a new weight record from a provider or an archive, which carry their own BMI.

    The BMI is derived only when the record has none.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_weight: The record to create.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the data source already has a record for that date.
    """
    record: health_weight_schema.HealthWeightCreate = health_weight
    if health_weight.bmi is None:
        record = _with_bmi(health_weight, user_id, db)
    created = health_weight_crud.create_health_weight(user_id, data_source, record, db)
    health_weight_event_publishers.publish_weight_changed(user_id, [created.date], db)
    return created


def stage_edit_health_weight(
    user_id: uuid.UUID,
    health_weight_id: uuid.UUID,
    health_weight: health_weight_schema.HealthWeightUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_weight_schema.HealthWeightRead:
    """Stage an update to a manually entered weight record, deriving its BMI from the user's height.

    A BMI the client sent is ignored: it could contradict the weight and height the record is made of. An
    update without a weight leaves the stored BMI as it is.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to change.
        health_weight: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    if health_weight.weight_kg is not None:
        health_weight = _with_bmi(health_weight, user_id, db)
    else:
        health_weight.model_fields_set.discard("bmi")
    before = health_record_service.get_record(health_weight_crud.SPEC, health_weight_id, user_id, db)
    updated = health_weight_crud.edit_health_weight(user_id, health_weight_id, health_weight, db, if_match=if_match)
    health_weight_event_publishers.publish_weight_changed(user_id, [before.date, updated.date], db)
    return updated


def _stage_upsert_edit(
    user_id: uuid.UUID,
    health_weight_id: uuid.UUID,
    health_weight: health_weight_schema.HealthWeightUpdate,
    db: Session,
) -> health_weight_schema.HealthWeightRead:
    """Stage an update to a weight record from a provider or an archive, which carry their own BMI.

    The BMI is derived only when the update carries a weight and no BMI.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to change.
        health_weight: The fields to change.
        db: Database session.

    Returns:
        The updated record.

    Raises:
        NotFoundError: If the user has no such record.
    """
    changes: health_weight_schema.HealthWeightUpdate = health_weight
    if health_weight.bmi is None and health_weight.weight_kg is not None:
        changes = _with_bmi(health_weight, user_id, db)
    before = health_record_service.get_record(health_weight_crud.SPEC, health_weight_id, user_id, db)
    updated = health_weight_crud.edit_health_weight(user_id, health_weight_id, changes, db, if_match="*")
    health_weight_event_publishers.publish_weight_changed(user_id, [before.date, updated.date], db)
    return updated


def _stage_upsert(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_weight: health_weight_contracts.HealthWeightImport,
    db: Session,
) -> health_weight_schema.HealthWeightRead:
    """Stage a data source's weight record, or an update to the record it has for the same date.

    The record comes from a provider or an archive, so its own BMI is kept.

    A writer that creates the date first, on this replica or another, is not an error: the
    record it created is updated instead.

    Args:
        user_id: The record's owner.
        data_source: The data source that writes the record.
        health_weight: The record to store.
        db: Database session.

    Returns:
        The staged record.

    Raises:
        ConflictError: If the date's record cannot be created or found.
    """
    return health_record_service.upsert_dated(
        user_id,
        health_weight,
        health_weight_schema.HealthWeightUpdate,
        lambda day: health_weight_crud.get_health_weight_by_date_and_source(user_id, day, data_source.id, db),
        lambda record: _stage_upsert_create(user_id, data_source, record, db),
        lambda record_id, update: _stage_upsert_edit(user_id, record_id, update, db),
        db,
    )


def stage_store_health_weight(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    records: Iterable[health_weight_contracts.HealthWeightImport],
    db: Session,
    *,
    fill: bool = False,
) -> health_contracts.StoredDays:
    """Stage a data source's weight records of many days, creating a day's record or changing the fields given.

    The change is announced once for all of them. A provider's own BMI is kept, as its scale reports it; any other
    record gets the BMI of its weight and the user's height. A BMI belongs to a weight: with ``fill``, a day that keeps
    another weight than the record's gains the BMI of the weight it keeps, not the reported one.

    Args:
        user_id: The records' owner.
        data_source: The data source that writes them.
        records: The records, one per day, each with its ``date``.
        db: Database session.
        fill: Whether to write only what a day the source has already lacks.

    Returns:
        What was created and updated.
    """
    height_cm = _user_height_cm(user_id, db)
    keeps_reported = data_source.kind is health_data_sources_constants.DataSourceKind.PROVIDER

    def prepare(
        _day: date,
        stored: health_weight_schema.HealthWeightRead | None,
        record: health_weight_contracts.HealthWeightImport,
    ) -> health_weight_contracts.HealthWeightImport:
        """Return a record as it is written, with the BMI of the weight the day ends with."""
        weight_kg = record.weight_kg
        if fill and stored is not None and stored.weight_kg is not None:
            weight_kg = stored.weight_kg
        same_weight = math.isclose(weight_kg, record.weight_kg, rel_tol=0, abs_tol=_WEIGHT_TOLERANCE_KG)
        if keeps_reported and record.bmi is not None and same_weight:
            return record
        return record.model_copy(update={"bmi": health_weight_bmi.calculate_bmi(weight_kg, height_cm)})

    days = {record.date: record for record in records if record.date is not None}
    stored = health_record_service.store_days(
        health_weight_crud.SPEC, user_id, data_source, days, db, fill=fill, prepare=prepare
    )
    if stored.changed_days:
        health_weight_event_publishers.publish_weight_changed(user_id, stored.changed_days, db)
    return stored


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
    return health_record_crud.list_stored(health_weight_crud.SPEC, record_ids, user_id, db, lock=lock)


def stage_delete_stored_health_weight(record_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of some of a user's weight records; one the user does not have is ignored.

    Args:
        record_ids: The records to delete.
        user_id: The records' owner.
        db: Database session.
    """
    days = health_record_crud.delete_stored(health_weight_crud.SPEC, record_ids, user_id, db)
    if days:
        health_weight_event_publishers.publish_weight_changed(user_id, days, db)


def create_health_weight(
    writer: health_data_sources_contracts.Writer, health_weight: health_weight_schema.HealthWeightCreate, db: Session
) -> health_weight_schema.HealthWeightRead:
    """Create a weight record of the writer's data source for a day, and commit.

    Args:
        writer: Who is writing.
        health_weight: The record to create; a missing date is the user's local today.
        db: Database session.

    Returns:
        The created record.

    Raises:
        ConflictError: If the writer's data source already has a record for that date.
        InvalidInputError: If the date is after the user's local today.
    """
    user_id = writer.user_id
    if health_weight.date is None:
        health_weight.date = users_integration.local_today(user_id, db)
    else:
        health_record_service.require_not_future(user_id, health_weight.date, db, what="A weight")
    data_source = health_data_sources_integration.ensure_writer_source(writer, db)
    created = stage_create_health_weight(user_id, data_source, health_weight, db)
    db.commit()
    logger.info("Stored a weight record", extra=core_logger.context(user_id=user_id))
    return created


def edit_health_weight(
    writer: health_data_sources_contracts.Writer,
    health_weight_id: uuid.UUID,
    health_weight: health_weight_schema.HealthWeightUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_weight_schema.HealthWeightRead:
    """Update a weight record and commit.

    Args:
        writer: Who is writing.
        health_weight_id: The record to change.
        health_weight: The fields to change.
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
    stored = get_health_weight(user_id, health_weight_id, db)
    health_record_service.require_own_source(writer, stored.id, stored.data_source_id, db, kind="health_weight")
    health_record_service.require_not_future(user_id, health_weight.date, db, what="A weight")
    updated = health_record_service.commit_write(
        health_weight_crud.SPEC,
        health_weight_id,
        user_id,
        lambda: stage_edit_health_weight(user_id, health_weight_id, health_weight, db, if_match=if_match),
        db,
        log_message="Edited a weight record",
    )
    return updated


def get_health_weight(
    user_id: uuid.UUID, health_weight_id: uuid.UUID, db: Session
) -> health_weight_schema.HealthWeightRead:
    """Return one of a user's weight records.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to fetch.
        db: Database session.

    Returns:
        The record.

    Raises:
        NotFoundError: If the user has no such record.
        HealthDataLockedError: If the record is older than the days the account sees.
    """
    return health_record_service.get_open_record(health_weight_crud.SPEC, health_weight_id, user_id, db)


def delete_health_weight(user_id: uuid.UUID, health_weight_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a weight record and commit.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: If the record changed since the client read it.
    """
    health_record_service.commit_write(
        health_weight_crud.SPEC,
        health_weight_id,
        user_id,
        lambda: _stage_delete_health_weight(user_id, health_weight_id, db, if_match=if_match),
        db,
        log_message="Deleted a weight record",
    )


def _stage_delete_health_weight(user_id: uuid.UUID, health_weight_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a weight record and the event that names its date.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.
    """
    before = health_record_service.get_record(health_weight_crud.SPEC, health_weight_id, user_id, db)
    health_weight_crud.delete_health_weight(user_id, health_weight_id, db, if_match=if_match)
    health_weight_event_publishers.publish_weight_changed(user_id, [before.date], db)


def get_health_weight_chart(
    user_id: uuid.UUID,
    interval: health_constants.Interval,
    db: Session,
    *,
    date_range: core_date_range.DateRange = core_date_range.DateRange(),
) -> health_schema.HealthChartSeries:
    """Chart a user's weight over an interval.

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
        lambda since, until, bucket: health_weight_crud.get_health_weight_chart(
            user_id, order, since, until, bucket, db
        ),
        db,
    )


def _with_numbers(record: dict[str, Any]) -> dict[str, Any]:
    """Return an archived weight record with the numbers it holds as text read as numbers.

    Args:
        record: The archived row.

    Returns:
        A copy of the row; a text that is no number becomes ``None``.
    """
    converted = dict(record)
    for parse, fields in ((float, _FLOAT_FIELDS), (int, _INT_FIELDS)):
        for field in fields:
            if isinstance(converted.get(field), str):
                try:
                    converted[field] = parse(converted[field])
                except ValueError:
                    converted[field] = None
    return converted


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the weight records of a profile archive for a user, each with the data source it had.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the weight records read those of the data sources.
        db: Database session.

    Returns:
        The number of records staged.
    """
    return health_record_service.restore_sourced_records(
        [_with_numbers(record) for record in records],
        health_weight_contracts.HealthWeightImport,
        _stage_upsert,
        user_id,
        ids,
        db,
        kind="health_weight",
    )
