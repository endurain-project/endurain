"""Store a batch of health records as one data source's, and import the batch an app or an API key sends."""

import uuid

from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.integration_service as health_water_integration
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.integration_service as health_weight_integration
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)


def store_batch(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    batch: health_ingestion_contracts.HealthBatch,
    db: Session,
    *,
    fill: bool,
) -> health_ingestion_contracts.StoredBatch:
    """Stage a data source's batch: create a day's record, or change the fields given on the one it has.

    A record that already holds what it is given is not written, so storing a batch twice changes nothing. The caller
    commits.

    Args:
        user_id: The records' owner.
        data_source: The data source that writes them.
        batch: The records.
        db: Database session.
        fill: Whether to write only what a day the source has already lacks.

    Returns:
        What was created and updated.

    Raises:
        RefusedRecordError: If a night an app or an API key sends contradicts itself.
    """
    return health_ingestion_contracts.StoredBatch(
        sleep=health_sleep_integration.store_health_sleep(user_id, data_source, batch.sleep, db, fill=fill),
        steps=health_steps_integration.store_health_steps(user_id, data_source, batch.steps, db, fill=fill),
        weight=health_weight_integration.store_health_weight(user_id, data_source, batch.weight, db, fill=fill),
        water=health_water_integration.store_health_water(user_id, data_source, batch.water, db, fill=fill),
    )


def _require_importable_days(
    user_id: uuid.UUID, request: health_ingestion_schema.HealthImportRequest, db: Session
) -> None:
    """Refuse a batch with a day in the future, or before the earliest one the account may import.

    An account reaches as far back as with a provider's date-range sync.

    Args:
        user_id: The records' owner.
        request: The batch.
        db: Database session.

    Raises:
        RefusedRecordError: When a record's day is out of reach.
    """
    limits = users_integration.get_account_limits(user_id, db)
    today = users_integration.local_today(user_id, db)
    earliest = core_sync_runner.earliest_day(
        today, history_allowed=limits.bulk_import_allowed, detail_days=limits.health_detail_days
    )
    for name, records in (
        ("sleep", request.sleep),
        ("steps", request.steps),
        ("weight", request.weight),
        ("water", request.water),
    ):
        for record in records:
            if record.date > today:
                raise core_exceptions.RefusedRecordError(
                    f"The {name} record of {record.date} is in the future", kind=name, day=record.date
                )
            if record.date < earliest:
                raise core_exceptions.RefusedRecordError(
                    f"The {name} record of {record.date} is before {earliest}, the earliest day you can import",
                    kind=name,
                    day=record.date,
                )


def _to_batch(request: health_ingestion_schema.HealthImportRequest) -> health_ingestion_contracts.HealthBatch:
    """Return the records of a request as the batch the server stores, with only the fields that were sent."""
    return health_ingestion_contracts.HealthBatch(
        sleep=[
            health_sleep_contracts.HealthSleepImport.model_validate(record.model_dump(exclude_unset=True))
            for record in request.sleep
        ],
        steps=[
            health_steps_contracts.HealthStepsImport.model_validate(record.model_dump(exclude_unset=True))
            for record in request.steps
        ],
        weight=[
            health_weight_contracts.HealthWeightImport.model_validate(record.model_dump(exclude_unset=True))
            for record in request.weight
        ],
        water=[
            health_water_contracts.HealthWaterImport.model_validate(record.model_dump(exclude_unset=True))
            for record in request.water
        ],
    )


def _to_counts(stored: health_contracts.StoredDays) -> health_ingestion_schema.HealthImportCounts:
    return health_ingestion_schema.HealthImportCounts(
        created=len(stored.created), updated=len(stored.updated), unchanged=stored.unchanged
    )


def import_batch(
    writer: health_data_sources_contracts.Writer, request: health_ingestion_schema.HealthImportRequest, db: Session
) -> health_ingestion_schema.HealthImportRead:
    """Store the batch an app or an API key sends as its data source's, all of it or nothing, and commit.

    The stored records of the batch's days are locked and changed in place, so of two batches the last one stored wins
    per field it sends, and a single write that read a record before is refused as stale.

    Args:
        writer: Who is writing.
        request: The batch.
        db: Database session.

    Returns:
        How many records were created, updated and left as they were.

    Raises:
        AppIdentityRequiredError: If the writer is the web app, or a session that names no app.
        HealthDataSourceLimitError: If the data source is new and the user has the most of them.
        RefusedRecordError: If a record's day is out of reach, or a night contradicts itself.
    """
    _require_importable_days(writer.user_id, request, db)
    origin = (
        health_data_sources_contracts.Origin(app=request.origin_app, name=request.origin_name)
        if request.origin_app is not None
        else None
    )
    data_source = health_data_sources_integration.ensure_import_source(writer, origin, db)
    stored = store_batch(writer.user_id, data_source, _to_batch(request), db, fill=False)
    db.commit()
    logger.info(
        "Imported a batch of health records",
        extra=core_logger.context(user_id=writer.user_id, data_source_id=data_source.id),
    )
    return health_ingestion_schema.HealthImportRead(
        sleep=_to_counts(stored.sleep),
        steps=_to_counts(stored.steps),
        weight=_to_counts(stored.weight),
        water=_to_counts(stored.water),
    )
