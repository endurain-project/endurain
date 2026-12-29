"""Store a batch of health records as one data source's."""

import uuid

from sqlalchemy.orm import Session

import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_water.integration_service as health_water_integration
import modules.health.health_weight.integration_service as health_weight_integration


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
        InvalidInputError: If a night an app or an API key sends contradicts itself.
    """
    return health_ingestion_contracts.StoredBatch(
        sleep=health_sleep_integration.store_health_sleep(user_id, data_source, batch.sleep, db, fill=fill),
        steps=health_steps_integration.store_health_steps(user_id, data_source, batch.steps, db, fill=fill),
        weight=health_weight_integration.store_health_weight(user_id, data_source, batch.weight, db, fill=fill),
        water=health_water_integration.store_health_water(user_id, data_source, batch.water, db, fill=fill),
    )
