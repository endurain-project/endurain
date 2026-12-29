"""The operations a provider and the composition root may call on health ingestion."""

import uuid
from datetime import date

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
from sqlalchemy.orm import Session

import core.job_status as core_job_status
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.events as health_ingestion_events
import modules.health.health_ingestion.provider_registry as health_ingestion_provider_registry
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.health.health_ingestion.service as health_ingestion_service
import modules.health.health_ingestion.subscribers as health_ingestion_subscribers
import modules.health.health_ingestion.sync_service as health_ingestion_sync_service
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store

HealthSyncRequestedPayload = health_ingestion_events.HealthSyncRequestedPayload


def register_health_provider(provider: health_ingestion_contracts.HealthProvider) -> None:
    """Register a provider health data is synced from. Called once per process, from the composition root.

    Args:
        provider: The provider.
    """
    health_ingestion_provider_registry.register(provider)


def store_batch(
    user_id: uuid.UUID,
    data_source: health_data_sources_contracts.DataSourceRef,
    batch: health_ingestion_contracts.HealthBatch,
    db: Session,
    *,
    fill: bool = False,
) -> health_ingestion_contracts.StoredBatch:
    """Stage a data source's batch: create a day's record, or change the fields given on the one it has.

    Args:
        user_id: The records' owner.
        data_source: The data source that writes them.
        batch: The records.
        db: Database session; the caller commits.
        fill: Whether to write only what a day the source has already lacks.

    Returns:
        What was created and updated.
    """
    return health_ingestion_service.store_batch(user_id, data_source, batch, db, fill=fill)


def request_range_sync(
    provider: str,
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    state: platform_providers.StateProvider,
    db: Session,
) -> health_ingestion_schema.HealthSyncStatus:
    """Queue a sync of a user's health data for a range of days they asked for.

    Args:
        provider: The provider to sync from.
        user_id: The user to sync.
        start_date: First day of the range.
        end_date: Last day of the range.
        state: The platform state provider.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        InvalidInputError: When the range ends in the future or starts before the earliest day the account may sync.
        JobAlreadyRunningError: When a range sync of this provider is already pending for the user.
    """
    states = health_ingestion_sync_state_store.HealthSyncStateStore(state)
    return health_ingestion_sync_service.request_range_sync(provider, user_id, start_date, end_date, states, db)


def request_first_sync(provider: str, user_id: uuid.UUID) -> None:
    """Queue the recent history of a user who has just linked a provider. It never fails the link.

    Args:
        provider: The provider the user linked.
        user_id: The user.
    """
    states = health_ingestion_sync_state_store.HealthSyncStateStore(platform_runtime.get_state())
    health_ingestion_sync_service.request_first_sync(provider, user_id, states)


def run_sync_job(payload: HealthSyncRequestedPayload, will_retry: bool) -> None:
    """Run one pass of a health sync a provider queued as a job of its own.

    Args:
        payload: The sync.
        will_retry: Whether a durable worker runs it again if it raises.

    Raises:
        ContinueJob: When the sync stopped at its pass budget; the same job continues it.
    """
    health_ingestion_subscribers.run_sync(payload, will_retry)


def close_sync_job(payload: HealthSyncRequestedPayload) -> None:
    """Close a health sync a provider queued as a job of its own, once the runner gave up on it.

    Args:
        payload: The sync.
    """
    health_ingestion_subscribers.close_sync(payload)


def read_sync_job(
    job: core_job_status.JobRef, state: platform_providers.StateProvider
) -> health_ingestion_schema.HealthSyncStatus | None:
    """Read the status of a health sync job.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The job's status, or None when its record is gone or belongs to a later sync.
    """
    return health_ingestion_sync_service.read_sync_job(job, state)


def shutdown_sync_pool() -> None:
    """Stop the health sync pool."""
    health_ingestion_sync_service.shutdown_sync_pool()
