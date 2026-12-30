"""Health records as the application stores them, for tests on the real database."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.health.computation as health_computation
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_data_sources.service as health_data_sources_service
import modules.health.health_fasting.contracts as health_fasting_contracts
import modules.health.health_fasting.crud as health_fasting_crud
import modules.health.health_fasting.schema as health_fasting_schema
import modules.health.health_poop.contracts as health_poop_contracts
import modules.health.health_poop.crud as health_poop_crud
import modules.health.health_poop.schema as health_poop_schema
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.crud as health_sleep_crud
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.crud as health_steps_crud
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.crud as health_water_crud
import modules.health.health_water.integration_service as health_water_integration
import modules.health.health_water.schema as health_water_schema
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.crud as health_weight_crud
import modules.health.health_weight.integration_service as health_weight_integration
import modules.health.health_weight.schema as health_weight_schema

#: The day of a weight made without one.
DEFAULT_WEIGHT_DATE = date(2025, 1, 1)


def _source_of(
    db: Session,
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef | None,
    values: dict[str, object],
) -> health_data_sources_contracts.DataSourceRef:
    """Return the data source a record is made with: the one given, or the user's own or provider's ``source`` names."""
    name = str(values.pop("source", "manual"))
    if data_source is not None:
        return data_source
    if name == "manual":
        return health_data_sources_service.ensure_manual_source(user_id, db)
    return health_data_sources_integration.ensure_provider_source(user_id, name, db)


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
        data_source: The data source that writes the record; the user's own, or the provider's ``source`` names, when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_weight.contracts.HealthWeightImport` (``date``,
            ``weight_kg``, ``bmi``, ``source`` and the body-composition fields), which replace the defaults of a
            75 kg weight on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "weight_kg": 75.0}
    values.update(overrides)
    source = _source_of(db, user_id, data_source, values)
    record = health_weight_contracts.HealthWeightImport.model_validate(values)
    return health_weight_crud.create_health_weight(user_id, source, record, db)


def make_client_source(
    db: Session,
    user_id: uuid.UUID,
    *,
    api_key_id: uuid.UUID | None = None,
    app_id: str | None = None,
    origin: health_data_sources_contracts.Origin | None = None,
    name: str | None = None,
) -> health_data_sources_contracts.DataSourceRef:
    """Stage the data source of an app or an API key (flushed, not committed).

    Args:
        db: Database session.
        user_id: The data source's owner.
        api_key_id: The API key, or ``None`` for a source without one.
        app_id: The app, or ``None`` for a source without one.
        origin: The app the source's records were read from.
        name: The user's label.

    Returns:
        The staged data source.
    """
    kind = health_data_sources_constants.DataSourceKind.CLIENT
    source = health_data_sources_crud.create(
        user_id, kind, db, api_key_id=api_key_id, app_id=app_id, origin=origin, name=name
    )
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
    return health_data_sources_service.ensure_manual_source(user_id, db)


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
        data_source: The data source that writes the record; the user's own, or the provider's ``source`` names, when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_steps.contracts.HealthStepsImport`, which replace
            the defaults of 5000 steps on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "steps": 5000}
    values.update(overrides)
    source = _source_of(db, user_id, data_source, values)
    record = health_steps_contracts.HealthStepsImport.model_validate(values)
    return health_steps_crud.create_health_steps(user_id, source, record, db)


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
        data_source: The data source that writes the record; the user's own, or the provider's ``source`` names, when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_water.contracts.HealthWaterImport`, which replace
            the defaults of 500 ml on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "amount_ml": 500}
    values.update(overrides)
    source = _source_of(db, user_id, data_source, values)
    record = health_water_contracts.HealthWaterImport.model_validate(values)
    return health_water_crud.create_health_water(user_id, source, record, db)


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
        data_source: The data source that writes the record; the user's own, or the provider's ``source`` names, when
            omitted.
        **overrides: Field values of :class:`~modules.health.health_sleep.contracts.HealthSleepImport`, which replace
            the defaults of 7 hours of sleep on :data:`DEFAULT_WEIGHT_DATE`.

    Returns:
        The staged record.
    """
    values: dict[str, object] = {"date": DEFAULT_WEIGHT_DATE, "total_sleep_seconds": 25200}
    values.update(overrides)
    source = _source_of(db, user_id, data_source, values)
    record = health_sleep_contracts.HealthSleepImport.model_validate(values)
    return health_sleep_crud.create_health_sleep(user_id, source, record, db)


def store_synced(
    db: Session,
    user_id: uuid.UUID,
    metric: str,
    *,
    data_source: health_data_sources_contracts.DataSourceRef | None = None,
    fill: bool = False,
    **values: object,
) -> BaseModel:
    """Store one day's record the way a provider's sync, or an app's batch, does (flushed, not committed).

    Args:
        db: Database session.
        user_id: The record's owner.
        metric: ``steps``, ``weight``, ``water`` or ``sleep``.
        data_source: The data source that writes the record; the user's Garmin Connect source when omitted.
        fill: Whether to write only what the day lacks.
        **values: The record's fields, its ``date`` among them.

    Returns:
        The day's stored record.
    """
    record, store, spec = _SYNCED[metric]
    source = data_source or health_data_sources_integration.ensure_provider_source(user_id, "garmin", db)
    stored = store(user_id, source, [record.model_validate(values)], db, fill=fill)
    assert len(stored.changed_days) + stored.unchanged == 1
    row = db.scalars(
        select(spec.model).where(spec.model.data_source_id == source.id, spec.model.date == values["date"])
    ).one()
    return health_computation.to_read_schema(spec.read_schema, row)


#: The record a sync of each metric hands over, the function that stores it and how it is stored.
_SYNCED: dict[str, tuple[Any, Any, Any]] = {
    "steps": (
        health_steps_contracts.HealthStepsImport,
        health_steps_integration.store_health_steps,
        health_steps_crud.SPEC,
    ),
    "weight": (
        health_weight_contracts.HealthWeightImport,
        health_weight_integration.store_health_weight,
        health_weight_crud.SPEC,
    ),
    "water": (
        health_water_contracts.HealthWaterImport,
        health_water_integration.store_health_water,
        health_water_crud.SPEC,
    ),
    "sleep": (
        health_sleep_contracts.HealthSleepImport,
        health_sleep_integration.store_health_sleep,
        health_sleep_crud.SPEC,
    ),
}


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
