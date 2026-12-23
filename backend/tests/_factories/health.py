"""Health records as the application stores them, for tests on the real database."""

import uuid
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_fasting.contracts as health_fasting_contracts
import modules.health.health_fasting.crud as health_fasting_crud
import modules.health.health_fasting.schema as health_fasting_schema
import modules.health.health_poop.contracts as health_poop_contracts
import modules.health.health_poop.crud as health_poop_crud
import modules.health.health_poop.schema as health_poop_schema
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.crud as health_water_crud
import modules.health.health_water.schema as health_water_schema
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.crud as health_weight_crud
import modules.health.health_weight.schema as health_weight_schema

#: The day of a weight made without one.
DEFAULT_WEIGHT_DATE = date(2025, 1, 1)


def _source_of(
    db: Session,
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef | None,
    values: dict[str, object],
) -> health_data_sources_contracts.DataSourceRef:
    """Return the data source a record is made with: the one given, or the user's of the kind its ``source`` names."""
    if data_source is not None:
        return data_source
    kind = health_data_sources_constants.DataSourceKind(str(values.get("source", "manual")))
    return health_data_sources_integration.ensure_kind_source(user_id, kind, db)


def make_health_weight(
    db: Session,
    user_id: uuid.UUID,
    *,
    data_source: health_data_sources_contracts.DataSourceRef | None = None,
    **overrides: object,
) -> health_weight_schema.HealthWeightRead:
    """Stage a weight record through the module's create function (flushed, not committed).

    A data source has one record per day, so a test that stages several of one gives each its own ``date``. The BMI is
    stored as given: it is derived only by the service, which the factory bypasses.

    Args:
        db: Database session.
        user_id: The record's owner.
        data_source: The data source that writes the record; the user's source of the kind ``source`` names when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_weight.contracts.HealthWeightImport` (``date``,
            ``weight_kg``, ``bmi``, ``source`` and the body-composition fields), which replace the defaults of a
            75 kg weight on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "weight_kg": 75.0}
    values.update(overrides)
    record = health_weight_contracts.HealthWeightImport.model_validate(values)
    return health_weight_crud.create_health_weight(user_id, _source_of(db, user_id, data_source, values), record, db)


def make_client_source(
    db: Session, user_id: uuid.UUID, *, api_key_id: uuid.UUID | None = None, name: str | None = None
) -> health_data_sources_contracts.DataSourceRef:
    """Stage the data source of an API key (flushed, not committed).

    Args:
        db: Database session.
        user_id: The data source's owner.
        api_key_id: The API key, or ``None`` for a source without one.
        name: The user's label.

    Returns:
        The staged data source.
    """
    kind = health_data_sources_constants.DataSourceKind.CLIENT
    source = health_data_sources_crud.create(user_id, kind, db, api_key_id=api_key_id, name=name)
    return health_data_sources_contracts.DataSourceRef(id=source.id, kind=kind)


def writer(user_id: uuid.UUID) -> health_data_sources_contracts.Writer:
    """Return the writer a user's web session is.

    Args:
        user_id: The signed-in user.

    Returns:
        The writer, without an API key.
    """
    return health_data_sources_contracts.Writer(user_id=user_id, api_key_id=None)


def manual_source(db: Session, user_id: uuid.UUID) -> health_data_sources_contracts.DataSourceRef:
    """Return the data source a user's web session writes with.

    Args:
        db: Database session.
        user_id: The data source's owner.

    Returns:
        The user's manual source.
    """
    return health_data_sources_integration.ensure_kind_source(
        user_id, health_data_sources_constants.DataSourceKind.MANUAL, db
    )


def make_health_steps(
    db: Session,
    user_id: uuid.UUID,
    *,
    data_source: health_data_sources_contracts.DataSourceRef | None = None,
    **overrides: object,
) -> health_steps_schema.HealthStepsRead:
    """Stage a steps record through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        data_source: The data source that writes the record; the user's source of the kind ``source`` names when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_steps.contracts.HealthStepsImport`, which replace
            the defaults of 5000 steps on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "steps": 5000}
    values.update(overrides)
    record = health_steps_contracts.HealthStepsImport.model_validate(values)
    return health_steps_crud.create_health_steps(user_id, _source_of(db, user_id, data_source, values), record, db)


def make_health_water(
    db: Session,
    user_id: uuid.UUID,
    *,
    data_source: health_data_sources_contracts.DataSourceRef | None = None,
    **overrides: object,
) -> health_water_schema.HealthWaterRead:
    """Stage a water intake record through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        data_source: The data source that writes the record; the user's source of the kind ``source`` names when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_water.contracts.HealthWaterImport`, which replace
            the defaults of 500 ml on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "amount_ml": 500}
    values.update(overrides)
    record = health_water_contracts.HealthWaterImport.model_validate(values)
    return health_water_crud.create_health_water(user_id, _source_of(db, user_id, data_source, values), record, db)


def make_health_sleep(
    db: Session,
    user_id: uuid.UUID,
    *,
    data_source: health_data_sources_contracts.DataSourceRef | None = None,
    **overrides: object,
) -> health_sleep_schema.HealthSleepRead:
    """Stage a sleep record through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        data_source: The data source that writes the record; the user's source of the kind ``source`` names when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_sleep.contracts.HealthSleepImport`, which replace
            the defaults of 7 hours of sleep on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "total_sleep_seconds": 25200}
    values.update(overrides)
    record = health_sleep_contracts.HealthSleepImport.model_validate(values)
    return health_sleep_crud.create_health_sleep(user_id, _source_of(db, user_id, data_source, values), record, db)


def make_health_poop(db: Session, user_id: uuid.UUID, **overrides: object) -> health_poop_schema.HealthPoopRead:
    """Stage a bowel movement record through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        **overrides: Field values of :class:`~modules.health.health_poop.contracts.HealthPoopImport`, which replace the
            defaults of a record at midday UTC on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date_time": datetime(2025, 1, 1, 12, 0, tzinfo=UTC), "notes": "note"}
    values.update(overrides)
    return health_poop_crud.create_health_poop(
        user_id, health_poop_contracts.HealthPoopImport.model_validate(values), db
    )


def make_health_fasting(
    db: Session, user_id: uuid.UUID, **overrides: object
) -> health_fasting_schema.HealthFastingRead:
    """Stage an ongoing fast through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        **overrides: Field values of :class:`~modules.health.health_fasting.contracts.HealthFastingImport`, which
            replace the defaults of a fast that started at midday UTC on :data:`DEFAULT_WEIGHT_DATE` and has not ended.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"fast_start_time": datetime(2025, 1, 1, 12, 0, tzinfo=UTC)}
    values.update(overrides)
    return health_fasting_crud.create_health_fasting(
        user_id, health_fasting_contracts.HealthFastingImport.model_validate(values), db, actual_duration_seconds=None
    )


def make_ended_health_fasting(
    db: Session,
    user_id: uuid.UUID,
    fast_start_time: datetime,
    fast_end_time: datetime,
    *,
    status: str = "completed",
    **overrides: object,
) -> health_fasting_schema.HealthFastingRead:
    """Stage a fast that ended, with the duration the service derives from its times (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        fast_start_time: When the fast started.
        fast_end_time: When the fast ended.
        status: The fast's final status.
        **overrides: Further field values of :class:`~modules.health.health_fasting.contracts.HealthFastingImport`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {
        "fast_start_time": fast_start_time,
        "fast_end_time": fast_end_time,
        "status": status,
        **overrides,
    }
    return health_fasting_crud.create_health_fasting(
        user_id,
        health_fasting_contracts.HealthFastingImport.model_validate(values),
        db,
        actual_duration_seconds=int((fast_end_time - fast_start_time).total_seconds()),
    )
