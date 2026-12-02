"""Queue and run the COROS account unlink on a worker."""

import uuid

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.job_status as core_job_status
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.coros.audit_actions as coros_audit_actions
import modules.coros.constants as coros_constants
import modules.coros.event_publishers as coros_event_publishers
import modules.coros.events as coros_events
import modules.coros.schema as coros_schema
import modules.coros.service as coros_service
import modules.coros.sync_state_store as coros_sync_state_store

logger = core_logger.get_logger(__name__)

# Without durable jobs the same body runs here; unlink revocation is a provider
# round trip, so it never runs on the request thread.
_sync_pool = core_sync_runner.sync_pool("coros-sync")

_SOURCE = "api:coros_unlink"


def shutdown_sync_pool(*, wait: bool = False) -> None:
    """Stop accepting unlink jobs and release the worker threads.

    Args:
        wait: Whether to wait for unlinks still running.
    """
    _sync_pool.shutdown(wait=wait)


def request_unlink(
    user_id: uuid.UUID,
    step_up: auth_schema.StepUpVerification,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    states: coros_sync_state_store.CorosSyncStateStore,
    db: Session,
) -> coros_schema.CorosUnlinkStatus:
    """Verify the step-up and queue the unlink.

    Args:
        user_id: Authenticated user.
        step_up: The user's step-up verification.
        verify_step_up: Verifies the step-up for the calling user.
        states: Shared store of the unlink's state.
        db: Database session.

    Returns:
        The unlink's initial status.

    Raises:
        StepUpFailedError: When the step-up does not verify.
        JobAlreadyRunningError: When an unlink is already pending for the user.
        PoolFullError: When the in-process pool is full.
    """
    verify_step_up(step_up, identity_providers_constants.StepUpAction.COROS_UNLINK)
    db.commit()
    logger.info("COROS unlink step-up verified", extra=core_logger.context(user_id=user_id))
    durable = core_config.settings.JOBS_ENABLED
    if durable:
        jasil_audit.stage(
            db,
            coros_audit_actions.ACCOUNT_UNLINK,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
        )
    job = core_sync_runner.queue_sync(
        states,
        user_id,
        coros_constants.SyncKind.UNLINK,
        "COROS",
        durable=durable,
        publish=lambda job: coros_event_publishers.publish_unlink_requested(
            user_id, job.id, db, commit=db.commit, source=_SOURCE
        ),
        submit=lambda job: _sync_pool.submit(
            run_unlink, coros_events.UnlinkRequestedPayload(user_id=user_id, job_id=job.id), states
        ),
    )
    if not durable:
        jasil_audit.record_detached(
            coros_audit_actions.ACCOUNT_UNLINK,
            outcome=jasil_audit.Outcome.SUCCESS,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
        )
    return coros_schema.CorosUnlinkStatus.model_validate({**job.envelope(), "status": core_job_status.JobState.QUEUED})


def run_unlink(
    payload: coros_events.UnlinkRequestedPayload,
    states: coros_sync_state_store.CorosSyncStateStore,
    will_retry: bool = False,
) -> None:
    """Run one queued unlink and record its outcome.

    Args:
        payload: What to unlink.
        states: Shared store of the unlink's state.
        will_retry: Whether a durable worker runs it again if it raises.
    """

    def work() -> bool:
        with core_database.SessionLocal() as db:
            coros_service.unlink_account(payload.user_id, db)
        return True

    core_sync_runner.run_recorded(
        states,
        payload.user_id,
        coros_constants.SyncKind.UNLINK,
        payload.job_id,
        work,
        will_retry=will_retry,
    )


def close_dead_lettered_unlink(
    payload: coros_events.UnlinkRequestedPayload,
    states: coros_sync_state_store.CorosSyncStateStore,
) -> None:
    """Close an unlink the runner gave up on.

    Args:
        payload: What was to run.
        states: Shared store of the unlink's state.
    """
    core_sync_runner.close_dead_lettered(
        states, payload.user_id, coros_constants.SyncKind.UNLINK, payload.job_id, "COROS"
    )
