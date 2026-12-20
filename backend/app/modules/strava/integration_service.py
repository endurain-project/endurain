"""The operations other modules may call on Strava: registering it as an activity provider, and what users asks of it.

The direction that keeps activities extractable: Strava depends on activities,
never the reverse. Ingestion's refresh path asks the registry what is available
instead of importing this module. Users asks for a new user's Strava rows, the profile's Strava status and the
Strava section of a profile archive through the callbacks composition installs.
"""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

import jasil.runtime as platform_runtime
from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.job_status as core_job_status
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.strava.activity_service as strava_activity_service
import modules.strava.bulk_import_service as strava_bulk_import_service
import modules.strava.constants as strava_constants
import modules.strava.contracts as strava_contracts
import modules.strava.crud as strava_crud
import modules.strava.link_service as strava_link_service
import modules.strava.rate_limit_store as strava_rate_limit_store
import modules.strava.schema as strava_schema
import modules.strava.service as strava_service
import modules.strava.sync_service as strava_sync_service
import modules.strava.sync_state_store as strava_sync_state_store
import modules.users.users_profile.constants as users_profile_constants
import modules.users.users_profile.contracts as users_profile_contracts


def _fetch_window(
    user_id: uuid.UUID,
    window_start: datetime,
    window_end: datetime,
    touch: Callable[[], None],
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and store a user's Strava activities recorded in the given window.

    Args:
        user_id: The user whose Strava account to pull from.
        window_start: Inclusive start of the window.
        window_end: Inclusive end of the window.
        touch: Called after each activity, so a long window keeps its job alive.

    Returns:
        The stored activities, or ``None`` when Strava is not linked.
    """
    return strava_activity_service.get_user_strava_activities_by_dates(
        user_id,
        window_start,
        window_end,
        strava_rate_limit_store.StravaRateLimitStore(platform_runtime.get_state()),
        touch,
    )


def register_activity_provider() -> None:
    """Register Strava, and its export format, on the activities provider registry."""
    activity_ingestion_integration.register_activity_provider(
        strava_constants.PROVIDER_NAME,
        _fetch_window,
        strava_service.linked_user_ids,
        window=strava_constants.ACTIVITY_WINDOW,
    )
    strava_bulk_import_service.register_bulk_import_format()


def shutdown_pools() -> None:
    """Stop the Strava link and sync pools."""
    strava_link_service.shutdown_link_pool()
    strava_sync_service.shutdown_sync_pool()


def read_sync_job(job: core_job_status.JobRef, state: StateProvider) -> strava_schema.StravaSyncStatus | None:
    """Read a Strava link, gear sync or unlink by its job reference.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The job's status, or None when it expired or a later sync of the same kind replaced it.
    """
    found = strava_sync_state_store.StravaSyncStateStore(state).read_job(job)
    if found is None:
        return None
    current, sync_state = found
    return strava_schema.StravaSyncStatus.model_validate(
        {
            **current.envelope(),
            "status": sync_state.status,
            "error_code": sync_state.error_code,
            "retry_after": sync_state.retry_at,
        }
    )


def create_strava_rows(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's empty Strava application and link.

    Args:
        user_id: The new user.
        db: Database session.

    Raises:
        ConflictError: If the user already has Strava rows.
    """
    strava_crud.create_strava_rows(user_id, db)


def get_profile_status(user_id: uuid.UUID, db: Session) -> strava_contracts.StravaProfileStatus:
    """Return what a user's profile shows of their Strava link.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        Whether Strava is linked, and when access was revoked and the data is deleted.

    Raises:
        NotFoundError: If the user has no Strava rows.
    """
    integration = strava_crud.require_strava_integration(user_id, db)
    revoked_at = integration.revoked_at
    return strava_contracts.StravaProfileStatus(
        is_linked=bool(integration.access_token),
        revoked_at=revoked_at,
        data_deletion_at=(
            revoked_at + timedelta(days=strava_constants.REVOKED_DATA_GRACE_DAYS) if revoked_at is not None else None
        ),
    )


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return Strava's section of a profile export and import.

    Returns:
        The section, which carries the gear sync setting and never a token or credential, and reads the setting from
        the shared integrations entry of an archive written before the section had its own.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key=strava_constants.PROFILE_ARCHIVE_KEY,
        export=strava_service.export_profile_records,
        restore=strava_service.restore_profile_records,
        legacy=users_profile_contracts.ProfileLegacyRecords(
            entry=users_profile_constants.LEGACY_INTEGRATIONS_ARCHIVE_ENTRY,
            fields={"sync_gear": strava_constants.LEGACY_PROFILE_SYNC_GEAR_FIELD},
        ),
    )
