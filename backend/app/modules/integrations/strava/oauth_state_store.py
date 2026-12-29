"""The one-time state that ties a Strava OAuth callback to the user who started it, and the application it uses.

The browser stores a random state before sending the user to Strava and hands it back with the
authorization code. The state is held per user with a short lifetime and is consumed by the first
attempt to use it, so a leaked or replayed callback cannot link anything. The Strava application the
user entered travels with it, encrypted, and is stored only when the link completes, together with the
tokens issued through it. It lives in the platform ``StateProvider``, so the callback may land on any
replica.

Interface::

    begin(user_id, state, client)  - store the state and its application, replacing any earlier one
    consume(user_id, state)        - the application once for the stored state, then never again
"""

import hmac
import json
import uuid

import jasil.providers as platform_providers

import core.attempt_state as core_attempt_state
import core.cryptography as core_cryptography
import core.logger as core_logger
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.contracts as strava_contracts

logger = core_logger.get_logger(__name__)


class StravaOAuthStateStore:
    """Strava OAuth state backed by the platform ``StateProvider``.

    Attributes:
        _state: The platform state provider.
        _ttl_seconds: How long a stored state stays valid.
    """

    def __init__(
        self, state: platform_providers.StateProvider, ttl_seconds: int = strava_constants.OAUTH_STATE_TTL_SECONDS
    ) -> None:
        """Initialize the store.

        Args:
            state: The platform state provider.
            ttl_seconds: How long a stored state stays valid.
        """
        self._state = state
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _key(user_id: uuid.UUID) -> str:
        return core_attempt_state.key("strava", "oauth_state", str(user_id))

    def begin(self, user_id: uuid.UUID, state: str, client: strava_contracts.StravaClient) -> None:
        """Store the state a user is about to round-trip through Strava, with the application the link uses.

        Args:
            user_id: The authenticated user.
            state: The opaque state.
            client: The Strava application the user entered; its id and secret are stored encrypted.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        stored = {
            "state": state,
            "client_id": core_cryptography.encrypt_token_fernet(client.client_id),
            "client_secret": core_cryptography.encrypt_token_fernet(client.client_secret),
        }
        try:
            self._state.set(self._key(user_id), json.dumps(stored).encode(), ttl_seconds=self._ttl_seconds)
        except platform_providers.StateBackendUnavailableError as err:
            core_attempt_state.raise_unavailable("begin strava:oauth_state", err)

    def consume(self, user_id: uuid.UUID, state: str) -> strava_contracts.StravaClient | None:
        """Check a returned state against the stored one, use it up and return the application it carried.

        The stored state is deleted whether or not it matches, so a wrong guess cannot be retried.

        Args:
            user_id: The authenticated user.
            state: The state Strava returned.

        Returns:
            The application, when the state matches the user's unexpired one; ``None`` otherwise.

        Raises:
            StateUnavailableError: When storage is unavailable.
        """
        try:
            stored = self._state.get_and_delete(self._key(user_id))
        except platform_providers.StateBackendUnavailableError as err:
            core_attempt_state.raise_unavailable("consume strava:oauth_state", err)
        if stored is None:
            return None
        try:
            record = json.loads(stored)
        except ValueError:
            # A state the release before stored is the bare state, with no application: the user signs in again.
            return None
        if not hmac.compare_digest(record["state"].encode(), state.encode()):
            return None
        return strava_contracts.StravaClient(
            client_id=core_cryptography.decrypt_token_fernet(record["client_id"]),
            client_secret=core_cryptography.decrypt_token_fernet(record["client_secret"]),
        )
