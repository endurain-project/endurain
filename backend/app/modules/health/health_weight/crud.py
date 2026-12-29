"""CRUD operations for health weight records."""

import uuid
from collections.abc import Sequence
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, desc, select, update
from sqlalchemy.orm import Session

import core.sync as core_sync
import modules.health.computation as health_computation
import modules.health.constants as health_constants
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_weight.models as health_weight_models
import modules.health.health_weight.schema as health_weight_schema
import modules.health.record_crud as health_record_crud
import modules.health.schema as health_schema

SPEC = health_record_crud.RecordSpec(
    model=health_weight_models.HealthWeight,
    read_schema=health_weight_schema.HealthWeightRead,
    not_found="Health weight not found",
    etag_label="weight record",
    sync_type="health_weight",
)

#: What the records whose BMI Endurain derives store as their ``source``: every kind but a provider's.
_RECALCULATED_SOURCES = (
    health_data_sources_constants.DataSourceKind.MANUAL.value,
    health_data_sources_constants.DataSourceKind.CLIENT.value,
)


def get_health_weight_number_by_user_id(
    user_id: uuid.UUID, db: Session, since: date_type | None = None, until: date_type | None = None
) -> int:
    """Count a user's weight records.

    Args:
        user_id: The records' owner.
        db: Database session.
        since: Count only records on or after this date.
        until: Count only records on or before this date.

    Returns:
        The number of records.
    """
    return health_record_crud.count(SPEC, user_id, health_weight_models.HealthWeight.date, since, until, db)


def get_all_health_weight_by_user_id(user_id: uuid.UUID, db: Session) -> list[health_weight_schema.HealthWeightRead]:
    """Retrieve all of a user's weight records.

    Args:
        user_id: The records' owner.
        db: Database session.

    Returns:
        The records ordered by date descending.
    """
    stmt = (
        select(health_weight_models.HealthWeight)
        .where(health_weight_models.HealthWeight.user_id == user_id)
        .order_by(desc(health_weight_models.HealthWeight.date))
    )
    return health_computation.to_read_schemas(
        health_weight_schema.HealthWeightRead, list(db.execute(stmt).scalars().all())
    )


def get_health_weight_by_user_id(
    user_id: uuid.UUID,
    db: Session,
    page_number: int | None = None,
    num_records: int | None = None,
    since: date_type | None = None,
    until: date_type | None = None,
) -> list[health_weight_schema.HealthWeightRead]:
    """Retrieve a user's weight records, optionally paginated and bounded.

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
        health_weight_models.HealthWeight.date,
        health_weight_models.HealthWeight.date,
        since,
        until,
        page_number,
        num_records,
        db,
    )


def get_health_weight_by_date_and_source(
    user_id: uuid.UUID, date: str, data_source_id: uuid.UUID, db: Session
) -> health_weight_schema.HealthWeightRead | None:
    """Retrieve a data source's weight record for a date.

    Args:
        user_id: The record's owner.
        date: The record's date.
        data_source_id: The data source that wrote the record.
        db: Database session.

    Returns:
        The record, or ``None``.
    """
    return health_record_crud.find_by_date_and_source(SPEC, user_id, date, data_source_id, db)


def count_days(
    user_id: uuid.UUID,
    db: Session,
    since: date_type | None = None,
    until: date_type | None = None,
) -> int:
    """Count the days a user has a weight record for.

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
) -> list[health_schema.HealthDayRead[health_weight_schema.HealthWeightRead]]:
    """Retrieve one page of a user's days, newest first, each with every data source's weight record.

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
        health_schema.HealthDayRead[health_weight_schema.HealthWeightRead](date=day, records=records)
        for day, records in days
    ]


def get_latest_resolved_weight(
    user_id: uuid.UUID, on_or_before: date_type, order: Sequence[uuid.UUID], db: Session
) -> health_weight_schema.HealthWeightRead | None:
    """Retrieve the record that gives the value of a user's most recent day with a weight.

    A record dated after ``on_or_before`` is not current, so it never shows as the latest weight.

    Args:
        user_id: The record's owner.
        on_or_before: The last day a record may be dated, the user's today.
        order: The user's data sources, first wins.
        db: Database session.

    Returns:
        The record of the first data source that has one for that day, or ``None``.
    """
    model = health_weight_models.HealthWeight
    stmt = (
        select(model)
        .where(model.user_id == user_id, model.date <= on_or_before)
        .order_by(desc(model.date), health_computation.source_rank_expression(model, order), model.data_source_id)
        .limit(1)
    )
    row = db.execute(stmt).scalar_one_or_none()
    return health_computation.to_read_schema(SPEC.read_schema, row) if row else None


def list_resolved_health_weight(
    user_id: uuid.UUID, order: Sequence[uuid.UUID], db: Session
) -> list[health_weight_schema.HealthWeightRead]:
    """Retrieve the record that gives the value of each of a user's days with a weight.

    Args:
        user_id: The records' owner.
        order: The user's data sources, first wins.
        db: Database session.

    Returns:
        One record per day, oldest first.
    """
    stmt = health_computation.resolved_rows(health_weight_models.HealthWeight, user_id, order, None, None)
    return health_computation.to_read_schemas(SPEC.read_schema, list(db.execute(stmt).scalars()))


def create_health_weight(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    health_weight: health_weight_schema.HealthWeightCreate,
    db: Session,
) -> health_weight_schema.HealthWeightRead:
    """Stage a new weight record of one of a user's data sources.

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
    return health_record_crud.create_for_source(SPEC, user_id, data_source, health_weight, db, day=health_weight.date)


def edit_health_weight(
    user_id: uuid.UUID,
    health_weight_id: uuid.UUID,
    health_weight: health_weight_schema.HealthWeightUpdate,
    db: Session,
    *,
    if_match: str,
) -> health_weight_schema.HealthWeightRead:
    """Stage an update to a user's weight record.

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
        ConflictError: If the record's data source already has a record for the new date.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    return health_record_crud.edit(
        SPEC,
        health_weight_id,
        user_id,
        health_weight,
        db,
        if_match=if_match,
        conflict=health_record_crud.source_date_taken_message(health_weight.date),
    )


def recalculate_bmi_for_user(user_id: uuid.UUID, height_cm: float | None, db: Session) -> None:
    """Stage a BMI recalculation for the weight records a user, their apps or their API keys wrote, in one statement.

    A single bulk UPDATE keeps the work to a constant number of round trips
    regardless of how many records exist. A provider's records keep the BMI the
    provider reported. A result outside ``0`` to ``MAX_BMI`` is
    stored as ``NULL``, as :func:`modules.health.health_weight.bmi.calculate_bmi` does.

    Args:
        user_id: The records' owner.
        height_cm: The user's height in centimeters, or ``None`` if unknown.
        db: Database session.
    """
    model = health_weight_models.HealthWeight
    if height_cm and height_cm > 0:
        # bmi = weight (kg) * 10000 / height (cm) ** 2; the squared height is bound unrounded
        # (a metre value would be rounded to the weight column's scale and could be zero).
        calculated = model.weight_kg * 10000 / (Decimal(str(height_cm)) ** 2)
        new_bmi = case((calculated.between(0, health_weight_schema.MAX_BMI), calculated), else_=None)
    else:
        # Without a usable height, BMI cannot be derived, so clear it.
        new_bmi = None

    stmt = (
        update(model)
        .where(model.user_id == user_id, model.source.in_(_RECALCULATED_SOURCES))
        .values(bmi=new_bmi, version=model.version + 1)
    )
    db.execute(stmt)
    db.flush()


def delete_health_weight(user_id: uuid.UUID, health_weight_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Stage the deletion of a user's weight record.

    Args:
        user_id: The record's owner.
        health_weight_id: The record to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such record.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    health_record_crud.delete(SPEC, health_weight_id, user_id, db, if_match=if_match)


def get_health_weight_chart(
    user_id: uuid.UUID,
    order: Sequence[uuid.UUID],
    since: date_type,
    until: date_type | None,
    bucket: health_constants.ChartBucket,
    db: Session,
) -> list[health_schema.HealthChartPoint]:
    """Average a user's weight per chart bucket, each day counted once with its value.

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
        SPEC, health_weight_models.HealthWeight.weight_kg, user_id, order, since, until, bucket, db
    )


def list_changed(
    user_id: uuid.UUID,
    after: core_sync.Position | None,
    until: datetime,
    limit: int,
    since: date_type | None,
    db: Session,
) -> list[health_weight_schema.HealthWeightRead]:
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
    model = health_weight_models.HealthWeight
    conditions = health_computation.date_bounds(model.date, since, None)
    return health_record_crud.list_changed(
        model, model.user_id, model.id, SPEC.read_schema, user_id, after, until, limit, db, conditions
    )
