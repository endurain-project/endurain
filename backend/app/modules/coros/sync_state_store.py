"""Shared state of a queued COROS unlink."""

from jasil.providers import StateProvider

import core.attempt_state as core_attempt_state
import modules.coros.constants as coros_constants
import modules.websocket.integration_service as websocket_integration


class CorosSyncStateStore(core_attempt_state.SyncStateStore):
    """COROS sync state backed by the platform ``StateProvider``."""

    def __init__(self, state: StateProvider) -> None:
        """Initialize the sync state store.

        Args:
            state: The platform state provider.
        """
        super().__init__(
            state,
            "coros",
            job_kind=lambda kind: coros_constants.job_kind(coros_constants.SyncKind(kind)),
            announce=websocket_integration.announce_job,
        )
