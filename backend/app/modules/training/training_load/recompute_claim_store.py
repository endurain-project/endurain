"""One recompute at a time of a user's stored daily loads, over the platform ``StateProvider``.

Recomputes of the same user, on two workers or replicas, coalesce: the one that holds the claim recomputes while a
change is pending, and the others leave the work to it. The stored days stay correct without the claim, as a recompute
marks its version computed only over an older one (:func:`modules.training.training_load.crud.mark_computed`); the
claim only spares the duplicate replays of a burst of changes, such as an import. A claim its holder never releases
expires after :data:`modules.training.training_load.constants.RECOMPUTE_CLAIM_SECONDS`, and the scheduled load net
recomputes what is left pending.
"""

import uuid

import jasil.providers as platform_providers

import core.refresh_claim as core_refresh_claim
import modules.training.training_load.constants as training_load_constants

_CLAIM_KEY = "training_load:recompute:{user_id}"


class RecomputeClaimStore:
    """The recompute claims of users' stored daily loads, backed by the platform ``StateProvider``."""

    def __init__(self, state: platform_providers.StateProvider) -> None:
        """Bind the store to a state provider.

        Args:
            state: The platform state provider.
        """
        self._state = state

    def claim(self, user_id: uuid.UUID) -> bytes | None:
        """Claim the recompute of a user's stored daily loads.

        Args:
            user_id: The user.

        Returns:
            The owner token to give to :meth:`release`, or ``None`` when another recompute holds the claim.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable.
        """
        return core_refresh_claim.claim(
            self._state, _CLAIM_KEY.format(user_id=user_id), training_load_constants.RECOMPUTE_CLAIM_SECONDS
        )

    def release(self, user_id: uuid.UUID, owner: bytes) -> None:
        """Release a claim while its holder still has it.

        Args:
            user_id: The user.
            owner: The owner token :meth:`claim` returned.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable; the claim then expires on its own.
        """
        core_refresh_claim.release(self._state, _CLAIM_KEY.format(user_id=user_id), owner)
