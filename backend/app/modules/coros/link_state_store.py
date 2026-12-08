"""Shared state of a COROS link attempt.

The token exchange runs on a bounded worker while the browser polls
``GET /jobs/{job_id}``. The poll can land on any replica, so the state lives in
the platform ``StateProvider``.
"""

import uuid

from jasil.providers import StateProvider
from pydantic import BaseModel, model_validator

import core.attempt_state as core_attempt_state
import core.job_status as core_job_status
import modules.coros.audit_actions as coros_audit_actions
import modules.coros.constants as coros_constants
import modules.websocket.integration_service as websocket_integration


class LinkState(BaseModel):
    """The recorded state of one link attempt.

    Attributes:
        status: Where the attempt is.
        error_code: Why it failed; set only when ``status`` is ``FAILED``.
    """

    status: core_job_status.JobState
    error_code: coros_audit_actions.LinkFailureReason | None = None

    @model_validator(mode="before")
    @classmethod
    def _read_stored_state(cls, data: object) -> object:
        """Read a state stored before the shared job vocabulary as the current one."""
        return core_job_status.upgrade_stored_state(data, "reason")


_FINISHED = tuple(core_job_status.TERMINAL_STATES)


class CorosLinkStateStore:
    """COROS link attempt state backed by the platform ``StateProvider``."""

    def __init__(self, state: StateProvider, ttl_seconds: int = coros_constants.LINK_TTL_SECONDS) -> None:
        """Initialize the link state store.

        Args:
            state: The platform state provider.
            ttl_seconds: How long a link attempt's claim and state last.
        """
        self._attempts = core_attempt_state.AttemptStateStore(
            state, "coros", "link", ttl_seconds, announce=websocket_integration.announce_job
        )

    def begin(self, user_id: uuid.UUID, *, conflict: str) -> core_job_status.JobRef:
        """Start a link attempt unless one is still running.

        Args:
            user_id: Authenticated user ID.
            conflict: The detail of the error for an attempt already running.

        Returns:
            The new job's reference.

        Raises:
            JobAlreadyRunningError: When another attempt is in progress.
            StateUnavailableError: When storage is unavailable.
        """
        return self._attempts.begin(
            str(user_id),
            LinkState(status=core_job_status.JobState.RUNNING),
            kind=coros_constants.LINK_JOB,
            owner_id=user_id,
            conflict=conflict,
        )

    def release(self, user_id: uuid.UUID) -> None:
        """Abandon an attempt that never got to run.

        Args:
            user_id: Authenticated user ID.
        """
        self._attempts.release(str(user_id))

    def set_status(
        self,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        status: core_job_status.JobState,
        error_code: coros_audit_actions.LinkFailureReason | None = None,
    ) -> None:
        """Record a link attempt's progress or outcome.

        Args:
            user_id: Authenticated user ID.
            job_id: The job the caller is running.
            status: The new status.
            error_code: Why the attempt failed, when ``status`` is ``FAILED``.
        """
        self._attempts.record(
            str(user_id),
            job_id,
            LinkState(status=status, error_code=error_code),
            finished=status in _FINISHED,
        )

    def get(self, user_id: uuid.UUID) -> LinkState | None:
        """Read a user's link attempt state.

        Args:
            user_id: Authenticated user ID.

        Returns:
            The state, or None when no attempt is recorded.
        """
        stored = self._attempts.read_stored(str(user_id))
        return LinkState.model_validate(stored.state) if stored is not None else None

    def read_job(self, job: core_job_status.JobRef) -> tuple[core_job_status.JobRef, LinkState] | None:
        """Read the attempt a job reference names.

        Args:
            job: The job reference.

        Returns:
            The reference and state, or None when it expired or was superseded.
        """
        stored = self._attempts.read_job(job)
        if stored is None:
            return None
        return stored.job, LinkState.model_validate(stored.state)
