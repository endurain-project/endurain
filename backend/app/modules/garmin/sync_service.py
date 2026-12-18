"""Queue Garmin Connect activity, gear, health and activity file syncs so they never run on an API thread.

On the durable profile (``JOBS_ENABLED``) the request stages a ``garmin.sync_requested`` event
and a worker runs it, surviving a restart. Otherwise the same body runs on a small in-process
pool that is not the request threadpool. Either way a gear, health or activity file sync is recorded
in the shared sync state, which the client polls and which stops a user queueing the same sync twice.
"""

import functools
import time
import uuid
from datetime import date, timedelta

import jasil.providers as platform_providers
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import core.logger as core_logger
import core.pagination as core_pagination
import core.sync_runner as core_sync_runner
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.garmin.activity_service as garmin_activity_service
import modules.garmin.constants as garmin_constants
import modules.garmin.crud as garmin_crud
import modules.garmin.event_publishers as garmin_event_publishers
import modules.garmin.events as garmin_events
import modules.garmin.gear_service as garmin_gear_service
import modules.garmin.health_service as garmin_health_service
import modules.garmin.rate_limit_store as garmin_rate_limit_store
import modules.garmin.schema as garmin_schema
import modules.garmin.service as garmin_service
import modules.garmin.sync_state_store as garmin_sync_state_store
import modules.notifications.integration_service as notifications_integration
import modules.server_settings.contracts as server_settings_contracts
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration
import modules.websocket.constants as websocket_constants
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

_sync_pool = core_sync_runner.sync_pool("garmin-sync")

_USERS_PAGE_SIZE = 100


def shutdown_sync_pool(*, wait: bool = False) -> None:
    """Stop accepting syncs and release the pool threads.

    Args:
        wait: Whether to wait for syncs still running.
    """
    _sync_pool.shutdown(wait=wait)


def _notify_health_range_finished(
    payload: garmin_events.SyncRequestedPayload,
    states: garmin_sync_state_store.GarminSyncStateStore,
    status: core_job_status.JobState,
    error_code: str | None,
) -> None:
    """Tell the user a health range sync ended, with the days they asked for.

    Best effort: the sync has already ended and its outcome is recorded, so a notification that cannot be stored
    is logged and dropped. Raising would leave a worker retrying a sync that finished, and the sync state, which
    the user reads at ``GET /jobs/{job_id}``, already says how it ended. The days are read from the sync's state;
    a sync whose state is gone, or that a newer one superseded, has none and sends nothing.

    Args:
        payload: The sync that ended.
        states: Shared store of the sync's state.
        status: The final state it was recorded in.
        error_code: The reason recorded with it, or ``None``.
    """
    try:
        state = states.get(payload.user_id, payload.kind, job_id=payload.job_id)
        if state is None or state.start_date is None or state.end_date is None:
            logger.debug(
                "A health sync that ended has no range to report",
                extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
            )
            return
        with core_database.SessionLocal() as db:
            notification, ws_message = notifications_integration.create_provider_sync_finished_notification(
                payload.user_id,
                db,
                provider=garmin_constants.PROVIDER_NAME,
                data="health",
                start_date=state.start_date,
                end_date=state.end_date,
                outcome="succeeded" if status == core_job_status.JobState.SUCCEEDED else "failed",
                error_code=error_code,
            )
            db.commit()
    except (SQLAlchemyError, core_attempt_state.StateUnavailableError) as err:
        logger.warning(
            "Could not notify a user that their health sync ended",
            exc_info=err,
            extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
        )
        return
    notifications_integration.push_notification(payload.user_id, notification, ws_message)


def _on_finished(
    payload: garmin_events.SyncRequestedPayload, states: garmin_sync_state_store.GarminSyncStateStore
) -> core_sync_runner.OnFinished | None:
    """Return what to call when a sync ends: the notification for a health range sync, nothing for any other.

    Args:
        payload: The sync.
        states: Shared store of the sync's state.

    Returns:
        The hook for a ``SyncKind.HEALTH`` sync, ``None`` for gear, activity file and recent-health syncs.
    """
    if payload.kind != garmin_constants.SyncKind.HEALTH:
        return None
    return functools.partial(_notify_health_range_finished, payload, states)


def run_sync(
    payload: garmin_events.SyncRequestedPayload,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    *,
    will_retry: bool = False,
) -> core_sync_runner.SyncOutcome | None:
    """Run one pass of a queued sync and record its outcome. Blocking; call it from a worker, never a request.

    A sync that could not run because the account is not linked, Garmin Connect rejected its
    token or Garmin Connect is rate limiting the account is recorded as failed and not raised: a
    retry would meet the same answer. A health range sync that meets a rate limit is deferred instead, and the
    redispatch queues it again from its cursor once the limit clears.

    A health range sync stops after the chunk that passes its pass budget, still running, and the caller continues
    the same job: a durable worker as a continuation, the in-process pool as a next pass at the back of its queue
    (:func:`_run_on_pool`), so a long range never holds a worker from the syncs queued behind it.

    A sync that raised and will be retried by a durable worker stays ``QUEUED`` with its claim held:
    releasing the claim would let a second sync start beside the retry. A sync nothing will retry,
    because there is no worker or this was the last attempt, is ``FAILED`` and its claim is released.

    Args:
        payload: What to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        will_retry: Whether a durable worker runs this again if it raises.

    Returns:
        How the pass ended, or None when the sync did not run, was refused or was deferred.

    Raises:
        Exception: Whatever the sync raised, after recording its state, so a durable worker retries it.
    """

    def work() -> core_sync_runner.SyncOutcome:
        """Run the gear, health or activity file sync the payload asks for.

        Returns:
            How the sync ended.
        """
        if payload.kind == garmin_constants.SyncKind.GEAR:
            return core_sync_runner.SyncOutcome.of(garmin_gear_service.get_user_gear(payload.user_id, rate_limits))
        if payload.kind == garmin_constants.SyncKind.ACTIVITY_FILE and payload.activity_id is not None:
            return core_sync_runner.SyncOutcome.of(
                garmin_activity_service.refetch_activity_file(payload.user_id, payload.activity_id, rate_limits)
            )
        if payload.kind == garmin_constants.SyncKind.HEALTH:
            return garmin_health_service.sync_health_for_dates(
                payload.user_id,
                payload.job_id,
                states,
                rate_limits,
                deadline=time.monotonic() + core_config.durable_pass_seconds(),
            )
        if payload.start_date is not None and payload.end_date is not None:
            return garmin_health_service.sync_health_window(
                payload.start_date, payload.end_date, payload.user_id, rate_limits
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
        defers=(core_exceptions.TooManyRequestsError,) if payload.kind == garmin_constants.SyncKind.HEALTH else (),
        max_deferrals_without_progress=garmin_constants.MAX_HEALTH_DEFERRALS_WITHOUT_PROGRESS,
        on_finished=_on_finished(payload, states),
    )
    if outcome is core_sync_runner.SyncOutcome.SYNCED and payload.kind != garmin_constants.SyncKind.ACTIVITY_FILE:
        # Best effort: the synced rows are already committed, so a lost hint only delays the refresh. An activity
        # file sync has none: the client that asked for it follows its job.
        websocket_integration.push_to_user(
            payload.user_id,
            {
                "message": websocket_constants.GEARS_CHANGED_MESSAGE
                if payload.kind == garmin_constants.SyncKind.GEAR
                else websocket_constants.HEALTH_CHANGED_MESSAGE
            },
        )
    return outcome


def _run_on_pool(
    payload: garmin_events.SyncRequestedPayload,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> None:
    """Run a sync on the in-process pool, handing a health range sync's next pass to the back of the pool's queue.

    Each pass of a health range sync stops at its budget, so the syncs queued meanwhile run before the next one. A
    full pool cannot take that pass, so this thread runs it, as nothing else would: the sync holds its claim. A
    pool that is shutting down takes none, and the sync is lost with the process, as every queued sync is.

    Args:
        payload: What to run.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
    """
    while run_sync(payload, states, rate_limits) is core_sync_runner.SyncOutcome.MORE_LEFT:
        try:
            if _sync_pool.submit_if_running(_run_on_pool, payload, states, rate_limits) is None:
                logger.debug(
                    "The sync pool is shutting down, so a health range sync stops at its pass",
                    extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
                )
            return
        except core_local_pool.PoolFullError:
            logger.debug(
                "The sync pool is full, so the next pass of a health range sync runs on this thread",
                extra=core_logger.context(user_id=payload.user_id, job_id=payload.job_id),
            )


def close_dead_lettered_sync(
    payload: garmin_events.SyncRequestedPayload, states: garmin_sync_state_store.GarminSyncStateStore
) -> None:
    """Close a sync the runner gave up on, so the user can queue another.

    Runs however the last attempt ended, including a lease that expired or a worker that died, where
    :func:`run_sync` never got to record it. A sync that already finished, or whose state has expired,
    is left as it is, and so is a newer sync that took its claim. A health range sync that is closed here tells
    its user it failed.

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
        on_finished=_on_finished(payload, states),
    )


def _queue(
    user_id: uuid.UUID,
    kind: garmin_constants.SyncKind,
    start_date: date | None,
    end_date: date | None,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    db: Session,
    *,
    source: str = garmin_constants.SYNC_SOURCE_API,
    wait_seconds: float = 0,
    activity_id: uuid.UUID | None = None,
) -> garmin_schema.GarminSyncStatus:
    """Hand a sync to a worker, or to the in-process pool without durable jobs.

    Args:
        user_id: The user to sync.
        kind: What to pull.
        start_date: First day of the range, for a health sync; a health range sync also records it in its state,
            which its passes read.
        end_date: Last day of the range, for a health sync; recorded like ``start_date``.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state, for the in-process pool.
        db: Database session.
        source: Who asked for the sync, as recorded on the event.
        wait_seconds: How long to wait for a pool slot when the pool is full.
        activity_id: The activity whose original file to fetch again, for an activity file sync.

    Returns:
        The sync's initial status.

    Raises:
        ConflictError: When a sync of this kind is already pending for the user.
        PoolFullError: When the in-process pool is still full after the wait.
    """
    ranged = kind == garmin_constants.SyncKind.HEALTH
    job = core_sync_runner.queue_sync(
        states,
        user_id,
        kind,
        "Garmin Connect",
        durable=core_config.settings.JOBS_ENABLED,
        start_date=start_date if ranged else None,
        end_date=end_date if ranged else None,
        publish=lambda job: garmin_event_publishers.publish_sync_requested(
            user_id, job.id, kind, start_date, end_date, db, commit=db.commit, source=source, activity_id=activity_id
        ),
        submit=lambda job: _sync_pool.submit_waiting(
            wait_seconds,
            _run_on_pool,
            garmin_events.SyncRequestedPayload(
                user_id=user_id,
                job_id=job.id,
                kind=kind,
                start_date=start_date,
                end_date=end_date,
                activity_id=activity_id,
            ),
            states,
            rate_limits,
        ),
    )
    logger.info(
        "Garmin Connect sync queued",
        extra=core_logger.context(user_id=user_id, kind=kind, durable=core_config.settings.JOBS_ENABLED),
    )
    return garmin_schema.GarminSyncStatus.model_validate(
        {
            **job.envelope(),
            "status": garmin_constants.SyncStatus.QUEUED,
            "start_date": start_date if ranged else None,
            "end_date": end_date if ranged else None,
        }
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
    return _queue(user_id, garmin_constants.SyncKind.GEAR, None, None, states, rate_limits, db)


def request_health_sync(
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    db: Session,
) -> garmin_schema.GarminSyncStatus:
    """Queue a sync of the user's Garmin Connect health data for a range of days.

    Args:
        user_id: The user to sync.
        start_date: First day of the range.
        end_date: Last day of the range.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        db: Database session.

    Returns:
        The sync's initial status.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date``
            is before ``EARLIEST_SYNC_DATE``.
    """
    core_sync_runner.validate_range(start_date, end_date, users_integration.local_today(user_id, db))
    return _queue(user_id, garmin_constants.SyncKind.HEALTH, start_date, end_date, states, rate_limits, db)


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
    return _queue(
        user_id, garmin_constants.SyncKind.ACTIVITY_FILE, None, None, states, rate_limits, db, activity_id=activity_id
    )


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
            is before ``EARLIEST_SYNC_DATE``.
    """
    return activity_ingestion_integration.request_range_sync(
        garmin_constants.PROVIDER_NAME, user_id, start_date, end_date, storage, db
    )


def _sync_recent_health_for_user(
    user_id: uuid.UUID,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> None:
    """Queue one user's recent health data for a worker, or for the in-process pool without durable jobs.

    The window is yesterday and today in the user's own timezone, as Garmin Connect dates its
    records by the user's day. The pull is a kind of its own, so a health range sync the user started
    never holds it back. A user whose previous pull is still pending is skipped: the window overlaps
    the next run, so nothing is lost.

    Args:
        user_id: The user to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.

    Raises:
        PoolFullError: When the in-process pool stayed full for the whole wait.
    """
    with core_database.SessionLocal() as db:
        end_date = users_integration.local_today(user_id, db)
        # Return the connection to the pool now: queueing may wait minutes for a pool slot.
        db.close()
        try:
            _queue(
                user_id,
                garmin_constants.SyncKind.HEALTH_RECENT,
                end_date - timedelta(days=1),
                end_date,
                states,
                rate_limits,
                db,
                source=garmin_constants.SYNC_SOURCE_SCHEDULER,
                wait_seconds=garmin_constants.SCHEDULED_SLOT_WAIT_SECONDS,
            )
        except core_exceptions.ConflictError:
            logger.debug(
                "Garmin Connect recent health pull already pending", extra=core_logger.context(user_id=user_id)
            )


def sync_recent_health(
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> None:
    """Sync the last day of Garmin Connect health stats for every linked user.

    Each user's sync is queued, for a worker with durable jobs or for the in-process pool without
    them, so users are isolated and never run on this thread. Linked users are read a page at a
    time in short sessions, and one user failing does not stop the rest. Without durable jobs a
    full pool is waited on; if it stays full the pass stops, and the next run starts over.

    Args:
        states: Shared store of the syncs' state.
        rate_limits: The shared Garmin Connect rate-limit state.
    """
    for user_ids in core_pagination.iter_keyset_pages(
        lambda after_id: garmin_service.linked_user_ids(after_id, _USERS_PAGE_SIZE), lambda user_id: user_id
    ):
        for user_id in user_ids:
            try:
                _sync_recent_health_for_user(user_id, states, rate_limits)
            except core_local_pool.PoolFullError:
                logger.warning(
                    "Garmin Connect health pull stopped: the in-process pool stayed full",
                    extra=core_logger.context(user_id=user_id),
                )
                return
            except Exception as err:
                logger.error(
                    "Error syncing recent Garmin Connect health data for user",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id),
                )


def redispatch_deferred_health_syncs(
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    clock: platform_providers.ClockProvider,
) -> int:
    """Queue again the health range syncs whose rate limit has cleared, from where they stopped.

    Each due sync is queued again as the same job, for a worker with durable jobs or on the in-process pool
    without them, after its state is set back to queued. A sync that could not be queued (a full pool, a failed
    publish) keeps its wait and its place in the list, uncounted, for the next pass. One whose state is gone or
    finished, or that no longer waits, is taken off the list.

    Args:
        states: Shared store of the syncs' state.
        rate_limits: The shared Garmin Connect rate-limit state, for the in-process pool.
        clock: The platform clock, which says which syncs are due.

    Returns:
        The number of syncs queued again.

    Raises:
        StateUnavailableError: When the list of deferred syncs cannot be read.
    """
    kind = garmin_constants.SyncKind.HEALTH
    now = clock.now()
    queued = 0
    for user_id, job_id, due_at in states.list_deferred(kind):
        if due_at > now:
            continue
        state = states.get(user_id, kind, job_id=job_id)
        if (
            state is None
            or state.status in core_job_status.TERMINAL_STATES
            or state.retry_at is None
            or state.start_date is None
            or state.end_date is None
        ):
            states.remove_deferred(user_id, kind, job_id=job_id)
            continue
        states.set_status(user_id, kind, garmin_constants.SyncStatus.QUEUED, job_id=job_id)
        payload = garmin_events.SyncRequestedPayload(
            user_id=user_id, job_id=job_id, kind=kind, start_date=state.start_date, end_date=state.end_date
        )
        try:
            _queue_again(payload, states, rate_limits)
        except (core_local_pool.PoolFullError, SQLAlchemyError) as err:
            logger.warning(
                "A deferred Garmin Connect health sync could not be queued again; it waits for the next pass",
                exc_info=err,
                extra=core_logger.context(user_id=user_id, job_id=job_id),
            )
            states.defer(user_id, kind, job_id=job_id, retry_at=state.retry_at, now=now, counted=False)
            continue
        states.remove_deferred(user_id, kind, job_id=job_id)
        queued += 1
    if queued:
        logger.info("Deferred Garmin Connect health syncs queued again", extra=core_logger.context(count=queued))
    return queued


def _queue_again(
    payload: garmin_events.SyncRequestedPayload,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> None:
    """Hand an already claimed sync to a worker again, or to the in-process pool without durable jobs.

    The pool is not waited on: a full one refuses at once, so the caller keeps the sync for its next pass.

    Args:
        payload: The sync, as its job runs it.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state, for the in-process pool.

    Raises:
        PoolFullError: When the in-process pool is full.
        SQLAlchemyError: When the event cannot be staged for a worker.
    """
    if core_config.settings.JOBS_ENABLED:
        with core_database.SessionLocal() as db:
            garmin_event_publishers.publish_sync_requested(
                payload.user_id,
                payload.job_id,
                payload.kind,
                payload.start_date,
                payload.end_date,
                db,
                commit=db.commit,
                source=garmin_constants.SYNC_SOURCE_SCHEDULER,
            )
    else:
        _sync_pool.submit(_run_on_pool, payload, states, rate_limits)
    logger.debug(
        "Deferred Garmin Connect health sync queued again",
        extra=core_logger.context(
            user_id=payload.user_id, job_id=payload.job_id, durable=core_config.settings.JOBS_ENABLED
        ),
    )
