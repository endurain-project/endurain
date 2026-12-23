"""Shared state of a queued undo of a bulk import.

An undo is accepted with 202 and runs on a worker, possibly on another replica. The state is what
``GET /jobs/{job_id}`` reads back, and its claim keeps one import from being undone twice at once. It lives in the
platform ``StateProvider`` (see :mod:`core.attempt_state`).
"""

import uuid

from jasil.providers import StateProvider
from pydantic import BaseModel

import core.attempt_state as core_attempt_state
import core.job_status as core_job_status
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.websocket.integration_service as websocket_integration

_NOTHING = activity_ingestion_contracts.ImportItemCounts(0, 0, 0)


class ImportUndoState(BaseModel):
    """The recorded state of one undo.

    Attributes:
        status: Where the undo is.
        created: What was left of the import's own items when the undo was asked for.
        deleted: How many of them are gone.
    """

    status: core_job_status.JobState
    created: activity_ingestion_contracts.ImportItemCounts
    deleted: activity_ingestion_contracts.ImportItemCounts = _NOTHING


class ImportUndoStateStore:
    """Undo state backed by the platform ``StateProvider``, one undo per bulk import.

    Attributes:
        _attempts: The claim and state storage for undos.
    """

    def __init__(self, state: StateProvider) -> None:
        """Initialize the undo state store.

        Args:
            state: The platform state provider.
        """
        self._attempts = core_attempt_state.AttemptStateStore(
            state,
            "activity_ingestion",
            "import_undo",
            activity_ingestion_constants.IMPORT_UNDO_STATE_TTL_SECONDS,
            announce=websocket_integration.announce_job,
        )

    def begin(
        self, import_id: uuid.UUID, owner_id: uuid.UUID, created: activity_ingestion_contracts.ImportItemCounts
    ) -> core_job_status.JobRef:
        """Record an undo as queued unless one is still pending for the import.

        Args:
            import_id: The bulk import to undo.
            owner_id: The user who asked for it and may read it.
            created: What is left of the import's own items.

        Returns:
            The new job's reference.

        Raises:
            JobAlreadyRunningError: When an undo of the import is already pending.
            StateUnavailableError: When storage is unavailable.
        """
        return self._attempts.begin(
            str(import_id),
            ImportUndoState(status=core_job_status.JobState.QUEUED, created=created),
            kind=activity_ingestion_constants.IMPORT_UNDO_JOB,
            owner_id=owner_id,
            conflict="This import is already being undone",
        )

    def record(
        self,
        import_id: uuid.UUID,
        job_id: uuid.UUID,
        status: core_job_status.JobState,
        deleted: activity_ingestion_contracts.ImportItemCounts | None = None,
    ) -> None:
        """Record an undo's progress or outcome; a finished undo frees the claim.

        An undo that a newer one has superseded records nothing.

        Args:
            import_id: The bulk import being undone.
            job_id: The job the caller is running.
            status: The new status.
            deleted: How much is gone by now, when it changed.
        """

        def change(current: bytes) -> ImportUndoState:
            state = ImportUndoState.model_validate_json(current)
            return state.model_copy(update={"status": status, "deleted": deleted or state.deleted})

        self._attempts.record(str(import_id), job_id, change, finished=status in core_job_status.TERMINAL_STATES)

    def get(self, import_id: uuid.UUID, job_id: uuid.UUID) -> ImportUndoState | None:
        """Read an undo's state while it belongs to a job.

        Args:
            import_id: The bulk import being undone.
            job_id: The job the state must belong to.

        Returns:
            The state, or None when it has expired or belongs to another job.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        value = self._attempts.read(str(import_id), job_id=job_id)
        return ImportUndoState.model_validate_json(value) if value is not None else None

    def read_job(self, job: core_job_status.JobRef) -> tuple[core_job_status.JobRef, ImportUndoState] | None:
        """Read the undo a job reference names.

        Args:
            job: The job's reference, from :class:`core.attempt_state.JobIndex`.

        Returns:
            The job's current reference and state, or None when its record is gone or belongs to a later undo.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = self._attempts.read_job(job)
        return (stored.job, ImportUndoState.model_validate_json(stored.state_json())) if stored is not None else None
