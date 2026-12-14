"""One-time codes that carry a native app's finished provider sign-in to the request that completes its link.

The system browser that finishes a native app's link is whichever browser opened the link ticket, so the callback
cannot tell whose provider account signed in. It links nothing: it stores what the sign-in proved under a code and
redirects to the app, which completes the link with the code and the PKCE verifier only it holds. Codes live in the
platform ``StateProvider`` under the digest of their value, so they hold across replicas and a dump of the state
cannot be replayed.
"""

import secrets

from jasil.providers import StateBackendUnavailableError, StateProvider
from pydantic import ValidationError

import core.attempt_state as core_attempt_state
import core.hashing as core_hashing
import modules.auth.identity_providers.constants as idp_constants
import modules.auth.identity_providers.contracts as idp_contracts


def _code_key(code: str) -> str:
    """Build the storage key of a code from its digest.

    Args:
        code: The code value.

    Returns:
        The storage key.
    """
    return core_attempt_state.key("idp_link", "code", core_hashing.sha256_hex(code))


class LinkCodeStore:
    """Link codes backed by the platform ``StateProvider``; every outage fails closed."""

    def __init__(self, state: StateProvider) -> None:
        """Initialize the store.

        Args:
            state: The platform state provider, resolved at the entry point.
        """
        self._state = state

    def issue(self, pending: idp_contracts.PendingLink) -> str:
        """Store what a native app's link proved and return the code that completes it.

        Args:
            pending: What the provider's sign-in proved for the link.

        Returns:
            The opaque, URL-safe code value.

        Raises:
            StateUnavailableError: When the state store is unavailable.
        """
        payload = pending.model_dump_json().encode()
        try:
            for _ in range(3):
                value = secrets.token_urlsafe(32)
                if self._state.set_if_absent(
                    _code_key(value), payload, ttl_seconds=idp_constants.LINK_CODE_TTL_SECONDS
                ):
                    return value
        except StateBackendUnavailableError as err:
            core_attempt_state.raise_unavailable("issue_idp_link_code", err)
        raise RuntimeError("Failed to generate a unique link code after 3 attempts")  # pragma: no cover

    def redeem(self, code: str) -> idp_contracts.PendingLink | None:
        """Remove a code atomically and return what it carries, so it is presented once whatever the outcome.

        Args:
            code: The code value.

        Returns:
            The pending link, or ``None`` when the code is unknown, expired, malformed or already presented.

        Raises:
            StateUnavailableError: When the state store is unavailable.
        """
        try:
            stored = self._state.get_and_delete(_code_key(code))
        except StateBackendUnavailableError as err:
            core_attempt_state.raise_unavailable("redeem_idp_link_code", err)
        if stored is None:
            return None
        try:
            return idp_contracts.PendingLink.model_validate_json(stored)
        except ValidationError:
            return None
