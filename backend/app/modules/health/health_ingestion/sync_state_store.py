"""Shared state of the queued health syncs, which ``GET /jobs/{job_id}`` reads back.

A sync's claim keeps a user from queueing the same one twice. Each provider has two of its own, a range and the recent
days, so a long range never holds back the scheduled pull. See :class:`core.attempt_state.SyncStateStore`.
"""

from jasil.providers import StateProvider

import core.attempt_state as core_attempt_state
import core.job_status as core_job_status
import modules.health.health_ingestion.constants as health_ingestion_constants
import modules.websocket.integration_service as websocket_integration

_RANGE = "range"
_RECENT = "recent"


def sync_kind(provider: str, *, recent: bool) -> str:
    """Name what a sync claims: a provider's range, or its recent days.

    Args:
        provider: The provider's name.
        recent: Whether it is the scheduled pull of the recent days.

    Returns:
        The kind, such as ``garmin.range``.
    """
    return f"{provider}.{_RECENT if recent else _RANGE}"


def read_job_subject(job: core_job_status.JobRef) -> tuple[str, bool]:
    """Return the provider a sync job reads and whether it is the scheduled pull.

    Args:
        job: The job's reference.

    Returns:
        The provider's name, and ``True`` for the recent days.
    """
    provider, _, what = job.subject.rpartition(":")[2].partition(".")
    return provider, what == _RECENT


class HealthSyncStateStore(core_attempt_state.SyncStateStore):
    """Health sync state backed by the platform ``StateProvider``."""

    def __init__(self, state: StateProvider) -> None:
        """Initialize the sync state store.

        Args:
            state: The platform state provider.
        """
        super().__init__(
            state,
            "health",
            job_kind=lambda _kind: health_ingestion_constants.SYNC_JOB,
            announce=websocket_integration.announce_job,
        )
