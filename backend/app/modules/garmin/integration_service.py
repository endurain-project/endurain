"""The operations other modules may call on Garmin Connect: registering it as an activity provider, and what users asks.

The direction that keeps activities extractable: Garmin depends on activities,
never the reverse. Ingestion's refresh path asks the registry what is available
instead of importing this module. Users asks for a new user's Garmin Connect row, whether the profile's Garmin
Connect is linked and the Garmin Connect section of a profile archive through the callbacks composition installs.
"""

import uuid
from datetime import datetime

import jasil.runtime as platform_runtime
from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.job_status as core_job_status
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.garmin.activity_service as garmin_activity_service
import modules.garmin.bulk_import_service as garmin_bulk_import_service
import modules.garmin.constants as garmin_constants
import modules.garmin.crud as garmin_crud
import modules.garmin.link_service as garmin_link_service
import modules.garmin.link_state_store as garmin_link_state_store
import modules.garmin.rate_limit_store as garmin_rate_limit_store
import modules.garmin.schema as garmin_schema
import modules.garmin.service as garmin_service
import modules.garmin.sync_service as garmin_sync_service
import modules.garmin.sync_state_store as garmin_sync_state_store
import modules.users.users_profile.constants as users_profile_constants
import modules.users.users_profile.contracts as users_profile_contracts


def _fetch_window(
    user_id: uuid.UUID, window_start: datetime, window_end: datetime
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and store a user's Garmin Connect activities recorded in the given window.

    Args:
        user_id: The user whose Garmin Connect account to pull from.
        window_start: Inclusive start of the window.
        window_end: Inclusive end of the window.

    Returns:
        The stored activities, or ``None`` when Garmin Connect is not linked or nothing new came back.
    """
    return garmin_activity_service.get_user_garminconnect_activities_by_dates(
        user_id,
        window_start,
        window_end,
        garmin_rate_limit_store.GarminRateLimitStore(platform_runtime.get_state()),
    )


def register_activity_provider() -> None:
    """Register Garmin Connect on the activities provider registry, with the Garmin export's bulk import layout."""
    activity_ingestion_integration.register_activity_provider(
        garmin_constants.PROVIDER_NAME, _fetch_window, garmin_service.linked_user_ids
    )
    garmin_bulk_import_service.register_bulk_import_format()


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
    """Read the status of a Garmin Connect gear, health or activity file sync job.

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
    return garmin_schema.GarminSyncStatus.model_validate({**current.envelope(), "status": sync_state.status})


def create_garmin_link(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's empty Garmin Connect link.

    Args:
        user_id: The new user.
        db: Database session.

    Raises:
        ConflictError: If the user already has a Garmin Connect link row.
    """
    garmin_crud.create_garmin_link(user_id, db)


def is_linked(user_id: uuid.UUID, db: Session) -> bool:
    """Return whether a user has linked Garmin Connect.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        True when a Garmin Connect token is stored.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    return garmin_service.get_linked_garmin_link(user_id, db) is not None


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return Garmin Connect's section of a profile export and import.

    Returns:
        The section, which carries the gear sync setting and never the token, and reads the setting from the shared
        integrations entry of an archive written before the section had its own.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key=garmin_constants.PROFILE_ARCHIVE_KEY,
        export=garmin_service.export_profile_records,
        restore=garmin_service.restore_profile_records,
        legacy=users_profile_contracts.ProfileLegacyRecords(
            entry=users_profile_constants.LEGACY_INTEGRATIONS_ARCHIVE_ENTRY,
            fields={"sync_gear": garmin_constants.LEGACY_PROFILE_SYNC_GEAR_FIELD},
        ),
    )
