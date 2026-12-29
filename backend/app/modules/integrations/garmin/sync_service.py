"""Queue Garmin Connect activity, gear and activity file syncs so they never run on an API thread.

On the durable profile (``JOBS_ENABLED``) the request stages a ``garmin.sync_requested`` event
and a worker runs it, surviving a restart. Otherwise the same body runs on a small in-process
pool that is not the request threadpool. Either way a gear or activity file sync is recorded in the
shared sync state, which the client polls and which stops a user queueing the same sync twice. A health sync is
the shared one of :mod:`modules.health.health_ingestion`.
"""

import uuid
from datetime import date

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.integrations.garmin.activity_service as garmin_activity_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.event_publishers as garmin_event_publishers
import modules.integrations.garmin.events as garmin_events
import modules.integrations.garmin.gear_service as garmin_gear_service
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.schema as garmin_schema
import modules.integrations.garmin.service as garmin_service
import modules.integrations.garmin.sync_state_store as garmin_sync_state_store
import modules.server_settings.contracts as server_settings_contracts
import modules.server_settings.integration_service as server_settings_integration
import modules.websocket.constants as websocket_constants
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

_sync_pool = core_sync_runner.sync_pool("garmin-sync")


def shutdown_sync_pool(*, wait: bool = False) -> None:
    """Stop accepting syncs and release the pool threads.

    Args:
        wait: Whether to wait for syncs still running.
    """
    _sync_pool.shutdown(wait=wait)


def run_sync(
    payload: garmin_events.SyncRequestedPayload,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    *,
    will_retry: bool = False,
) -> core_sync_runner.SyncOutcome | None:
    """Run a queued sync and record its outcome. Blocking; call it from a worker, never a request.

    A sync that could not run because the account is not linked, Garmin Connect rejected its
    token or Garmin Connect is rate limiting the account is recorded as failed and not raised: a
    retry would meet the same answer.

    A sync that raised and will be retried by a durable worker stays ``QUEUED`` with its claim held:
    releasing the claim would let a second sync start beside the retry. A sync nothing will retry,
    because there is no worker or this was the last attempt, is ``FAILED`` and its claim is released.

    Args:
        payload: What to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        will_retry: Whether a durable worker runs this again if it raises.

    Returns:
        How the sync ended, or None when it did not run or was refused.

    Raises:
        Exception: Whatever the sync raised, after recording its state, so a durable worker retries it.
    """

    def work() -> core_sync_runner.SyncOutcome:
        """Run the gear or activity file sync the payload asks for.

        Returns:
            How the sync ended.
        """
        if payload.kind == garmin_constants.SyncKind.GEAR:
            return core_sync_runner.SyncOutcome.of(garmin_gear_service.get_user_gear(payload.user_id, rate_limits))
        if payload.kind == garmin_constants.SyncKind.ACTIVITY_FILE and payload.activity_id is not None:
            return core_sync_runner.SyncOutcome.of(
                garmin_activity_service.refetch_activity_file(payload.user_id, payload.activity_id, rate_limits)
            )
        return core_sync_runner.SyncOutcome.NOTHING

    outcome = core_sync_runner.run_recorded(
        states,
        payload.user_id,
        payload.kind,
        payload.job_id,
        work,
        will_retry=will_retry,
        refusals=(core_exceptions.TooManyRequestsError,),
    )
    if outcome is core_sync_runner.SyncOutcome.SYNCED and payload.kind == garmin_constants.SyncKind.GEAR:
        # Best effort: the synced rows are already committed, so a lost hint only delays the refresh. An activity
        # file sync has none: the client that asked for it follows its job.
        websocket_integration.push_to_user(
            payload.user_id,
            {"message": websocket_constants.GEARS_CHANGED_MESSAGE},
        )
    return outcome


def close_dead_lettered_sync(
    payload: garmin_events.SyncRequestedPayload, states: garmin_sync_state_store.GarminSyncStateStore
) -> None:
    """Close a sync the runner gave up on, so the user can queue another.

    Runs however the last attempt ended, including a lease that expired or a worker that died, where
    :func:`run_sync` never got to record it. A sync that already finished, or whose state has expired,
    is left as it is, and so is a newer sync that took its claim.

    Args:
        payload: What was to be synced.
        states: Shared store of the sync's state.
    """
    core_sync_runner.close_dead_lettered(
        states,
        payload.user_id,
        payload.kind,
        payload.job_id,
        "Garmin Connect",
    )


def _queue(
    user_id: uuid.UUID,
    kind: garmin_constants.SyncKind,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    db: Session,
    *,
    activity_id: uuid.UUID | None = None,
) -> garmin_schema.GarminSyncStatus:
    """Hand a sync to a worker, or to the in-process pool without durable jobs.

    Args:
        user_id: The user to sync.
        kind: What to pull.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state, for the in-process pool.
        db: Database session.
        activity_id: The activity whose original file to fetch again, for an activity file sync.

    Returns:
        The sync's initial status.

    Raises:
        ConflictError: When a sync of this kind is already pending for the user.
        PoolFullError: When the in-process pool is full.
    """
    job = core_sync_runner.queue_sync(
        states,
        user_id,
        kind,
        "Garmin Connect",
        durable=core_config.settings.JOBS_ENABLED,
        publish=lambda job: garmin_event_publishers.publish_sync_requested(
            user_id, job.id, kind, db, commit=db.commit, activity_id=activity_id
        ),
        submit=lambda job: _sync_pool.submit(
            run_sync,
            garmin_events.SyncRequestedPayload(user_id=user_id, job_id=job.id, kind=kind, activity_id=activity_id),
            states,
            rate_limits,
        ),
    )
    logger.info(
        "Garmin Connect sync queued",
        extra=core_logger.context(user_id=user_id, kind=kind, durable=core_config.settings.JOBS_ENABLED),
    )
    return garmin_schema.GarminSyncStatus.model_validate(
        {**job.envelope(), "status": garmin_constants.SyncStatus.QUEUED}
    )


def request_gear_sync(
    user_id: uuid.UUID,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    db: Session,
) -> garmin_schema.GarminSyncStatus:
    """Queue a sync of the user's Garmin Connect gear.

    Args:
        user_id: The user to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        ConflictError: When the account is linked with a personal API key, which reaches no gear, or a gear sync is
            already pending for the user.
    """
    link = garmin_crud.get_garmin_link(user_id, db)
    if (
        link is not None
        and garmin_service.garmin_link_method(link.token) is garmin_constants.GarminLinkMethod.PERSONAL_API_KEY
    ):
        raise core_exceptions.ConflictError(
            "Gear sync is not available for a Garmin Connect account linked with a personal API key"
        )
    return _queue(user_id, garmin_constants.SyncKind.GEAR, states, rate_limits, db)


def request_activity_file_refetch(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    db: Session,
) -> garmin_schema.GarminSyncStatus:
    """Queue fetching the original file of one of the user's Garmin Connect activities again.

    For an activity whose file is missing: one synced before files were kept, legs of a multisport activity synced on
    their own before groups existed, or a file lost from storage. The job finds out which, so a file that is still
    there is left as it is.

    Args:
        user_id: The owner.
        activity_id: The activity.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        NotFoundError: When the activity does not exist or another user owns it.
        ConflictError: When the activity is a leg (its file is its multisport activity's), was not synced from Garmin
            Connect, or the server keeps no original files.
        JobAlreadyRunningError: When an activity file sync is already pending for the user.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id != user_id:
        raise core_exceptions.NotFoundError("Activity not found")
    if activity.parent_activity_id is not None:
        raise core_exceptions.ConflictError("A leg's original file is its multisport activity's")
    if activity.garminconnect_activity_id is None:
        raise core_exceptions.ConflictError("The activity was not synced from Garmin Connect")
    retention = server_settings_integration.get_activity_file_retention(db)
    if retention.mode == server_settings_contracts.ActivityFileRetention.NONE:
        raise core_exceptions.ConflictError("The server keeps no original activity files")
    return _queue(user_id, garmin_constants.SyncKind.ACTIVITY_FILE, states, rate_limits, db, activity_id=activity_id)


def request_activities_sync(
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a Garmin Connect sync of an explicit date range.

    The range is fetched by a background job, never on the request or an API worker thread.

    Args:
        user_id: The user to sync.
        start_date: First day of the range.
        end_date: Last day of the range.
        storage: The platform storage provider.
        db: Database session.

    Returns:
        The queued job's handle.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date``
            is before the earliest day the account may sync.
    """
    return activity_ingestion_integration.request_range_sync(
        garmin_constants.PROVIDER_NAME, user_id, start_date, end_date, storage, db
    )


def request_health_sync(
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    state: platform_providers.StateProvider,
    db: Session,
) -> health_ingestion_schema.HealthSyncStatus:
    """Queue the shared health sync of a user's Garmin Connect data for a range of days.

    Args:
        user_id: The user to sync.
        start_date: First day of the range.
        end_date: Last day of the range.
        state: The platform state provider.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date``
            is before the earliest day the account may sync.
        JobAlreadyRunningError: When a health range sync is already pending for the user.
    """
    return health_ingestion_integration.request_range_sync(
        garmin_constants.PROVIDER_NAME, user_id, start_date, end_date, state, db
    )
