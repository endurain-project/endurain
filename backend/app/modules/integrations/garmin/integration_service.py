"""The operations other modules may call on Garmin Connect: registering it as a provider, and what users asks.

The direction that keeps activities and health extractable: Garmin depends on them,
never the reverse. Their ingestion asks a registry what is available
instead of importing this module. Users asks for a new user's Garmin Connect row, whether the profile's Garmin
Connect is linked and the Garmin Connect section of a profile archive through the callbacks composition installs.
"""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime

import jasil.runtime as platform_runtime
from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.job_status as core_job_status
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.integrations.garmin.activity_service as garmin_activity_service
import modules.integrations.garmin.bulk_import_service as garmin_bulk_import_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.contracts as garmin_contracts
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.health_service as garmin_health_service
import modules.integrations.garmin.link_service as garmin_link_service
import modules.integrations.garmin.link_state_store as garmin_link_state_store
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.schema as garmin_schema
import modules.integrations.garmin.service as garmin_service
import modules.integrations.garmin.sync_service as garmin_sync_service
import modules.integrations.garmin.sync_state_store as garmin_sync_state_store
import modules.users.users_profile.contracts as users_profile_contracts


def _fetch_window(
    user_id: uuid.UUID, window_start: datetime, window_end: datetime, touch: Callable[[], None]
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and store a user's Garmin Connect activities recorded in the given window.

    Args:
        user_id: The user whose Garmin Connect account to pull from.
        window_start: Inclusive start of the window.
        window_end: Inclusive end of the window.
        touch: Called after each activity, so a long window keeps its job alive.

    Returns:
        The stored activities, or ``None`` when Garmin Connect is not linked or nothing new came back.
    """
    return garmin_activity_service.get_user_garminconnect_activities_by_dates(
        user_id,
        window_start,
        window_end,
        garmin_rate_limit_store.GarminRateLimitStore(platform_runtime.get_state()),
        touch,
    )


def register_activity_provider() -> None:
    """Register Garmin Connect on the activities provider registry, with the Garmin export's bulk import layout."""
    activity_ingestion_integration.register_activity_provider(
        garmin_constants.PROVIDER_NAME,
        _fetch_window,
        garmin_service.linked_user_ids,
        window=garmin_constants.ACTIVITY_WINDOW,
    )
    garmin_bulk_import_service.register_bulk_import_format()


def _open_health_account(user_id: uuid.UUID) -> AbstractContextManager[health_ingestion_contracts.FetchWindow]:
    """Open a user's Garmin Connect account for one pass of a health sync.

    Args:
        user_id: The user whose Garmin Connect account to pull from.

    Returns:
        The context manager of :func:`modules.integrations.garmin.health_service.open_account`.
    """
    rate_limits = garmin_rate_limit_store.GarminRateLimitStore(platform_runtime.get_state())
    return garmin_health_service.open_account(user_id, rate_limits)


def register_health_provider() -> None:
    """Register Garmin Connect on the health provider registry."""
    health_ingestion_integration.register_health_provider(
        health_ingestion_contracts.HealthProvider(
            name=garmin_constants.PROVIDER_NAME,
            open_account=_open_health_account,
            linked_user_ids=garmin_service.linked_user_ids,
            window=garmin_constants.HEALTH_WINDOW,
            recent_days=garmin_constants.HEALTH_RECENT_DAYS,
        )
    )


def shutdown_pools() -> None:
    """Stop the Garmin Connect link and sync pools."""
    garmin_link_service.shutdown_link_pool()
    garmin_sync_service.shutdown_sync_pool()


def read_link_job(job: core_job_status.JobRef, state: StateProvider) -> garmin_schema.GarminLinkStatus | None:
    """Read the status of a Garmin Connect link job.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The job's status, or None when its record is gone or belongs to a later attempt.
    """
    found = garmin_link_state_store.GarminLinkStateStore(state).read_job(job)
    if found is None:
        return None
    current, link_state = found
    return garmin_schema.GarminLinkStatus.model_validate(
        {
            **current.envelope(),
            "status": link_state.status,
            "mfa_required": link_state.mfa_required,
            "error_code": link_state.error_code,
        }
    )


def read_sync_job(job: core_job_status.JobRef, state: StateProvider) -> garmin_schema.GarminSyncStatus | None:
    """Read the status of a Garmin Connect gear or activity file sync job.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The job's status, or None when its record is gone or belongs to a later sync.
    """
    found = garmin_sync_state_store.GarminSyncStateStore(state).read_job(job)
    if found is None:
        return None
    current, sync_state = found
    return garmin_schema.GarminSyncStatus.model_validate(
        {
            **current.envelope(),
            "status": sync_state.status,
            "error_code": sync_state.error_code,
        }
    )


def create_garmin_link(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's empty Garmin Connect link.

    Args:
        user_id: The new user.
        db: Database session.

    Raises:
        ConflictError: If the user already has a Garmin Connect link row.
    """
    garmin_crud.create_garmin_link(user_id, db)


def get_profile_status(user_id: uuid.UUID, db: Session) -> garmin_contracts.GarminProfileStatus:
    """Return what a user's profile shows of their Garmin Connect link.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        Whether Garmin Connect is linked and how; nothing is sent to Garmin Connect.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    link = garmin_service.get_linked_garmin_link(user_id, db)
    method = garmin_service.garmin_link_method(link.token) if link is not None else None
    return garmin_contracts.GarminProfileStatus.model_validate(
        {"is_linked": link is not None, "link_method": method.value if method is not None else None}
    )


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return Garmin Connect's section of a profile export and import.

    Returns:
        The section, which carries the gear sync setting and never the token.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key=garmin_constants.PROFILE_ARCHIVE_KEY,
        export=garmin_service.export_profile_records,
        restore=garmin_service.restore_profile_records,
    )
