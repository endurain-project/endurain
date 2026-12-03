"""Linking a COROS account: the token exchange runs on a bounded worker."""

import uuid

from jasil.providers import StorageProvider

import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.coros.audit_actions as coros_audit_actions
import modules.coros.link_state_store as coros_link_state_store
import modules.coros.schema as coros_schema
import modules.coros.service as coros_service
import modules.coros.sync_state_store as coros_sync_state_store

logger = core_logger.get_logger(__name__)

# The exchange runs here, not on the request threadpool: it is a COROS round
# trip. The one-time authorization code is never written to a job row, so this
# is an in-process pool rather than a durable job.
_link_pool = core_sync_runner.link_pool("coros-link")


def shutdown_link_pool(*, wait: bool = False) -> None:
    """Stop accepting link attempts and release the worker threads.

    Args:
        wait: Whether to wait for exchanges still running.
    """
    _link_pool.shutdown(wait=wait)


def start_link(
    user_id: uuid.UUID,
    code: str,
    state: str,
    storage: StorageProvider,
    link_states: coros_link_state_store.CorosLinkStateStore,
    sync_states: coros_sync_state_store.CorosSyncStateStore,
) -> coros_schema.CorosLinkStatus:
    """Queue the COROS token exchange and return at once.

    Args:
        user_id: The authenticated user.
        code: Authorization code returned by COROS.
        state: State echoed by COROS.
        storage: The platform storage provider.
        link_states: Shared store of the link attempt's state.
        sync_states: Shared unlink state, checked before the link is completed.

    Returns:
        The link's initial status.

    Raises:
        ConflictError: When a link is already in progress for the user.
        PoolFullError: When every link worker of this process is busy.
    """
    _link_pool.require_capacity()
    job = core_sync_runner.start_claimed(
        lambda: link_states.begin(user_id, conflict="A COROS link is already in progress"),
        lambda job: _link_pool.submit(run_link, user_id, job.id, code, state, storage, link_states, sync_states),
        lambda job: link_states.release(user_id),
    )
    return coros_schema.CorosLinkStatus.model_validate({**job.envelope(), "status": core_job_status.JobState.RUNNING})


def run_link(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    code: str,
    state: str,
    storage: StorageProvider,
    link_states: coros_link_state_store.CorosLinkStateStore,
    sync_states: coros_sync_state_store.CorosSyncStateStore,
) -> None:
    """Exchange the code, queue the initial sync and record the outcome.

    Blocking; call it through :func:`start_link`. It never raises.

    Args:
        user_id: The user linking COROS.
        job_id: The link job.
        code: Authorization code returned by COROS.
        state: State echoed by COROS.
        storage: The platform storage provider.
        link_states: Shared store of the link attempt's state.
        sync_states: Shared unlink state checked before the link is completed.
    """
    link_states.set_status(user_id, job_id, core_job_status.JobState.RUNNING)
    try:
        with core_database.SessionLocal() as db:
            coros_service.complete_link_and_queue_initial_sync(
                user_id, code, state, storage, db, sync_states=sync_states
            )
    except core_exceptions.InvalidInputError as err:
        logger.warning("COROS link refused", exc_info=err, extra=core_logger.context(user_id=user_id))
        link_states.set_status(
            user_id,
            job_id,
            core_job_status.JobState.FAILED,
            coros_audit_actions.LinkFailureReason.INVALID_STATE,
        )
        return
    except Exception as err:
        logger.error("COROS link failed", exc_info=err, extra=core_logger.context(user_id=user_id))
        link_states.set_status(
            user_id,
            job_id,
            core_job_status.JobState.FAILED,
            coros_audit_actions.LinkFailureReason.UPSTREAM,
        )
        return
    link_states.set_status(user_id, job_id, core_job_status.JobState.SUCCEEDED)
