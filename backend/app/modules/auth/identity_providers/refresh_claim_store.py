"""Claims that keep one refresh of an identity-provider token running at a time.

Two refreshes of the same session's token would present the same refresh token to the provider; one that rotates tokens
rejects the second, and one with reuse detection revokes the whole session. The claim lives in the platform
``StateProvider``, so it holds across replicas and workers.
"""

import uuid

import jasil.providers as platform_providers

import core.hashing as core_hashing
import core.logger as core_logger
import core.refresh_claim as core_refresh_claim
import modules.auth.identity_providers.constants as idp_constants

logger = core_logger.get_logger(__name__)

_CLAIM_KEY = "endurain:idp:token-refresh:{session_id}"


class IdpRefreshClaimStore:
    """Per-session refresh claims backed by the platform ``StateProvider``."""

    def __init__(self, state: platform_providers.StateProvider) -> None:
        """Initialize the store.

        Args:
            state: The platform state provider.
        """
        self._state = state

    def claim(self, session_id: uuid.UUID) -> bytes | None:
        """Claim the right to refresh one session's token.

        Fails open when the state is unreachable: the refresh writes only over the token it read, so a race
        cannot lose a newer token, whereas failing closed would stop every refresh during the outage.

        Args:
            session_id: The session whose token is refreshed.

        Returns:
            The owner token to give to ``release`` (:data:`core.refresh_claim.UNRECORDED_OWNER` when the state is
            unreachable), or ``None`` when another refresh holds the claim.
        """
        try:
            return core_refresh_claim.claim(
                self._state,
                _CLAIM_KEY.format(session_id=str(session_id)),
                idp_constants.TOKEN_REFRESH_CLAIM_TTL_SECONDS,
            )
        except platform_providers.StateBackendUnavailableError as err:
            logger.warning(
                "Could not claim the identity-provider token refresh; refreshing anyway",
                exc_info=err,
                extra=core_logger.context(session_id=core_hashing.log_fingerprint(str(session_id))),
            )
            return core_refresh_claim.UNRECORDED_OWNER

    def release(self, session_id: uuid.UUID, owner: bytes) -> None:
        """Release a session's refresh claim while this caller still holds it.

        The next refresh then need not wait for the claim to expire.

        Args:
            session_id: The session whose claim to release.
            owner: The owner token ``claim`` returned.
        """
        try:
            core_refresh_claim.release(self._state, _CLAIM_KEY.format(session_id=str(session_id)), owner)
        except platform_providers.StateBackendUnavailableError as err:
            logger.warning(
                "Could not release the identity-provider token refresh claim; it expires on its own",
                exc_info=err,
                extra=core_logger.context(session_id=core_hashing.log_fingerprint(str(session_id))),
            )
