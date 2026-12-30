"""Queue Strava gear syncs and unlinks so they never run on an API thread.

On the durable profile (``JOBS_ENABLED``) the request stages a ``strava.sync_requested`` event
and a worker runs it, surviving a restart. Otherwise the same body runs on a small in-process
pool that is not the request threadpool. Either way the sync is recorded in the shared sync
state, which the client polls and which stops a user queueing the same sync twice. A gear sync or unlink that
meets Strava's rate limit waits for it, and a scheduled redispatch queues it again once it clears.
"""

import functools
import uuid
from datetime import date

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.attempt_state as core_attempt_state
import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.event_publishers as strava_event_publishers
import modules.integrations.strava.events as strava_events
import modules.integrations.strava.gear_service as strava_gear_service
import modules.integrations.strava.rate_limit_store as strava_rate_limit_store
import modules.integrations.strava.schema as strava_schema
import modules.integrations.strava.service as strava_service
import modules.integrations.strava.sync_state_store as strava_sync_state_store
import modules.websocket.constants as websocket_constants
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

_sync_pool = core_sync_runner.sync_pool("strava-sync")

#: The kinds a rate limit defers and the redispatch queues again: every kind :func:`run_sync` runs.
_DEFERRABLE_KINDS = (strava_constants.SyncKind.GEAR, strava_constants.SyncKind.UNLINK)


def shutdown_sync_pool(*, wait: bool = False) -> None:
    """Stop accepting syncs and release the pool threads.

    Args:
        wait: Whether to wait for syncs still running.
    """
    _sync_pool.shutdown(wait=wait)


def run_sync(
    payload: strava_events.SyncRequestedPayload,
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    *,
    will_retry: bool = False,
) -> None:
    """Run one queued sync and record its outcome. Blocking; call it from a worker, never a request.

    A sync that meets Strava's rate limit is deferred, not failed and not raised: it stays ``QUEUED`` with its
    claim held and :func:`redispatch_deferred_syncs` queues it again once the limit clears. After
    ``core_sync_runner.MAX_DEFERRALS_WITHOUT_PROGRESS`` deferrals in a row it is ``FAILED`` with
    ``too_many_requests``. A sync a newer one superseded does not run; one whose state expired still does.

    A sync that raised and will be retried by a durable worker stays ``QUEUED`` with its claim held:
    releasing the claim would let a second sync start beside the retry. A sync nothing will retry,
    because there is no worker or this was the last attempt, is ``FAILED`` and its claim is released.

    Args:
        payload: What to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Strava rate-limit state.
        will_retry: Whether a durable worker runs this again if it raises.

    Raises:
        ValueError: When ``payload`` is a link, which never runs as a sync job.
        Exception: Whatever the sync raised, after recording its state, so a durable worker retries it.
    """
    if payload.kind == strava_constants.SyncKind.LINK:
        raise ValueError("A Strava link runs on the link pool, not as a sync job")

    def work() -> core_sync_runner.SyncOutcome:
        """Run the gear sync or the unlink the payload asks for.

        Returns:
            How the work ended.
        """
        if payload.kind == strava_constants.SyncKind.GEAR:
            return core_sync_runner.SyncOutcome.of(strava_gear_service.get_user_gear(payload.user_id, rate_limits))
        strava_service.unlink_account(payload.user_id, rate_limits)
        return core_sync_runner.SyncOutcome.SYNCED

    outcome = core_sync_runner.run_recorded(
        states,
        payload.user_id,
        payload.kind,
        payload.job_id,
        work,
        will_retry=will_retry,
        defers=(core_exceptions.TooManyRequestsError,),
    )
    if outcome is core_sync_runner.SyncOutcome.SYNCED and payload.kind == strava_constants.SyncKind.GEAR:
        # Best effort: the synced rows are already committed, so a lost hint only delays the refresh.
        websocket_integration.push_to_user(payload.user_id, {"message": websocket_constants.GEARS_CHANGED_MESSAGE})


def close_dead_lettered_sync(
    payload: strava_events.SyncRequestedPayload, states: strava_sync_state_store.StravaSyncStateStore
) -> None:
    """Close a sync the runner gave up on, so the user can queue another.

    Runs however the last attempt ended, including a lease that expired or a worker that died, where
    :func:`run_sync` never got to record it. A sync that already finished, or whose state has expired,
    is left as it is, and so is a newer sync that took its claim.

    Args:
        payload: What was to be synced.
        states: Shared store of the sync's state.
    """
    core_sync_runner.close_dead_lettered(states, payload.user_id, payload.kind, payload.job_id, "Strava")


def _queue(
    user_id: uuid.UUID,
    kind: strava_constants.SyncKind,
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    db: Session,
    *,
    audit: jasil_audit.AuditAction | None = None,
) -> strava_schema.StravaSyncStatus:
    """Hand a sync to a worker, or to the in-process pool without durable jobs.

    With durable jobs the audit row of the request is staged in the transaction that commits the queued event; a
    refused claim raises before that commit, so the row goes with it. Without durable jobs nothing is committed here,
    so the row is written on its own once the pool has taken the sync.

    Args:
        user_id: The user to sync.
        kind: What to do.
        states: Shared store of the sync's state.
        rate_limits: The shared Strava rate-limit state, for the in-process pool.
        db: Database session.
        audit: The action recording that the user asked for this sync, if it is audited.

    Returns:
        The sync's initial status.

    Raises:
        JobAlreadyRunningError: When a sync of this kind is already pending for the user.
        PoolFullError: When the in-process pool is full.
    """
    durable = core_config.settings.JOBS_ENABLED
    if audit is not None and durable:
        jasil_audit.stage(db, audit, target_type="user", target_id=str(user_id), target_owner_id=str(user_id))
    job = core_sync_runner.queue_sync(
        states,
        user_id,
        kind,
        "Strava",
        durable=durable,
        publish=lambda job: strava_event_publishers.publish_sync_requested(
            user_id, job.id, kind, db, commit=db.commit, source=strava_constants.SYNC_SOURCE_API
        ),
        submit=lambda job: _sync_pool.submit(
            run_sync, strava_events.SyncRequestedPayload(user_id=user_id, job_id=job.id, kind=kind), states, rate_limits
        ),
    )
    if audit is not None and not durable:
        jasil_audit.record_detached(
            audit,
            outcome=jasil_audit.Outcome.SUCCESS,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
        )
    logger.info(
        "Strava sync queued",
        extra=core_logger.context(user_id=user_id, kind=kind, durable=durable),
    )
    return strava_schema.StravaSyncStatus.model_validate(
        {**job.envelope(), "status": strava_constants.SyncStatus.QUEUED}
    )


def request_gear_sync(
    user_id: uuid.UUID,
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    db: Session,
) -> strava_schema.StravaSyncStatus:
    """Queue a sync of the user's Strava gear.

    Args:
        user_id: The user to sync.
        states: Shared store of the sync's state.
        rate_limits: The shared Strava rate-limit state.
        db: Database session.

    Returns:
        The sync's initial status.
    """
    return _queue(user_id, strava_constants.SyncKind.GEAR, states, rate_limits, db)


def request_unlink(
    user_id: uuid.UUID,
    step_up: auth_schema.StepUpVerification,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    db: Session,
) -> strava_schema.StravaSyncStatus:
    """Queue the unlinking of the user's Strava account and the deletion of what was imported from it.

    Refused while a link is pending: it would store its tokens after the unlink ended, and connect the account again.
    The step-up is verified, and committed so a spent backup code stays spent, before anything is queued. The request
    is audited here, not the unlink job that follows.

    Args:
        user_id: The user to unlink.
        step_up: The user's step-up verification.
        verify_step_up: Verifies the step-up for the calling user.
        states: Shared store of the sync's state.
        rate_limits: The shared Strava rate-limit state.
        db: Database session.

    Returns:
        The unlink's initial status.

    Raises:
        StepUpFailedError: When the step-up does not verify.
        JobAlreadyRunningError: When a link or an unlink is already pending for the user; it names that job.
        PoolFullError: When the in-process pool is full.
    """
    linking = states.pending_job_id(user_id, strava_constants.SyncKind.LINK)
    if linking is not None:
        logger.info("Strava unlink refused: a link is still pending", extra=core_logger.context(user_id=user_id))
        raise core_exceptions.JobAlreadyRunningError(
            "Strava is still being connected; disconnect once that has finished", job_id=linking
        )
    verify_step_up(step_up, identity_providers_constants.StepUpAction.STRAVA_UNLINK)
    db.commit()
    logger.info("Strava unlink step-up verified", extra=core_logger.context(user_id=user_id))
    return _queue(
        user_id,
        strava_constants.SyncKind.UNLINK,
        states,
        rate_limits,
        db,
        audit=strava_audit_actions.ACCOUNT_UNLINK,
    )


def request_activities_sync(
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a Strava sync of an explicit date range.

    The range is fetched by a background job, never on the request or an API
    worker thread.

    Args:
        user_id: The authenticated user.
        start_date: First day of the range.
        end_date: Last day of the range, inclusive.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The accepted refresh job, whose outcome is polled at ``GET /jobs/{job_id}``.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date``
            is before the earliest day the account may sync.
    """
    return activity_ingestion_integration.request_range_sync(
        strava_constants.PROVIDER_NAME, user_id, start_date, end_date, storage, db
    )


def redispatch_deferred_syncs(
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    clock: platform_providers.ClockProvider,
) -> int:
    """Queue again the gear syncs and unlinks whose rate limit has cleared.

    Each due sync is queued again as the same job, for a worker with durable jobs or on the in-process pool without
    them, and runs from the start: neither a gear sync nor an unlink has parts to resume. Which syncs are kept,
    dropped or counted is :func:`core.sync_runner.redispatch_deferred`'s rule.

    Args:
        states: Shared store of the syncs' state.
        rate_limits: The shared Strava rate-limit state, for the in-process pool.
        clock: The platform clock, which says which syncs are due.

    Returns:
        The number of syncs queued again, of both kinds.

    Raises:
        StateUnavailableError: When a list of deferred syncs cannot be read.
    """
    now = clock.now()
    return sum(
        core_sync_runner.redispatch_deferred(
            states, kind, "Strava", now, functools.partial(_queue_again, kind, states, rate_limits), ranged=False
        )
        for kind in _DEFERRABLE_KINDS
    )


def _queue_again(
    kind: strava_constants.SyncKind,
    states: strava_sync_state_store.StravaSyncStateStore,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    _state: core_attempt_state.SyncState,
) -> None:
    """Hand an already claimed sync to a worker again, or to the in-process pool without durable jobs.

    The pool is not waited on: a full one refuses at once, so the redispatch keeps the sync for its next pass.

    Args:
        kind: What the sync does.
        states: Shared store of the sync's state.
        rate_limits: The shared Strava rate-limit state, for the in-process pool.
        user_id: The user being synced.
        job_id: The job the sync records its state against.
        _state: The sync's recorded state; a gear sync or an unlink resumes from nothing in it.

    Raises:
        PoolFullError: When the in-process pool is full.
        SQLAlchemyError: When the event cannot be staged for a worker.
    """
    if core_config.settings.JOBS_ENABLED:
        with core_database.SessionLocal() as db:
            strava_event_publishers.publish_sync_requested(
                user_id, job_id, kind, db, commit=db.commit, source=strava_constants.SYNC_SOURCE_SCHEDULER
            )
    else:
        _sync_pool.submit(
            run_sync,
            strava_events.SyncRequestedPayload(user_id=user_id, job_id=job_id, kind=kind),
            states,
            rate_limits,
        )
    logger.debug(
        "Deferred Strava sync queued again",
        extra=core_logger.context(user_id=user_id, kind=kind, durable=core_config.settings.JOBS_ENABLED),
    )
