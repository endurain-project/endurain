"""Garmin Connect's shared rate-limit state: a per-user flag over the platform ``StateProvider``.

Garmin Connect throttles an account, not an application, and reports no reset time, so a limit is
recorded for one cooldown. Every process and replica reads the same flag, so a sync that was refused
is not repeated by another replica's scheduled pull. The same state holds the claim on refreshing a
user's token and the activities whose archive was not stored whole. See
:class:`core.provider_rate_limit.ProviderRateLimitStore`.
"""

import uuid
from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers

import core.attempt_state as core_attempt_state
import core.provider_rate_limit as core_provider_rate_limit
import core.refresh_claim as core_refresh_claim
import modules.integrations.garmin.constants as garmin_constants


class GarminRateLimitStore:
    """Garmin Connect rate-limit flags, token-refresh claims and incomplete archives, keyed by user.

    Attributes:
        _limits: The shared flag storage.
        _state: The platform state provider, which holds the refresh claims and incomplete archives.
    """

    def __init__(self, state: platform_providers.StateProvider) -> None:
        """Bind the store to a state provider.

        Args:
            state: The platform state provider.
        """
        self._state = state
        self._limits = core_provider_rate_limit.ProviderRateLimitStore(state, garmin_constants.STATE_NAMESPACE)

    def mark_rate_limited(self, user_id: uuid.UUID) -> datetime:
        """Record that Garmin Connect rate limited a user's account, for one cooldown.

        Args:
            user_id: The user whose account was limited.

        Returns:
            When the limit is taken to clear.
        """
        expires_at = datetime.now(UTC) + timedelta(seconds=garmin_constants.RATE_LIMIT_COOLDOWN_SECONDS)
        self._limits.mark(str(user_id), expires_at)
        return expires_at

    def rate_limited_until(self, user_id: uuid.UUID) -> datetime | None:
        """Return when a user's active rate limit clears.

        Fails open when the shared state is unreachable.

        Args:
            user_id: The user about to be synced.

        Returns:
            When the limit clears, or ``None`` when none is active or the state is unreachable.
        """
        return self._limits.expiry(str(user_id))

    def claim_token_refresh(self, user_id: uuid.UUID) -> bytes | None:
        """Claim the right to refresh a user's Garmin Connect token.

        Args:
            user_id: The user whose token is about to be refreshed.

        Returns:
            The owner token to give to ``release_token_refresh``, or ``None`` when another caller holds the claim.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable; the caller decides whether to
                refresh anyway.
        """
        return core_refresh_claim.claim(
            self._state, _refresh_claim_key(user_id), garmin_constants.TOKEN_REFRESH_CLAIM_TTL_SECONDS
        )

    def release_token_refresh(self, user_id: uuid.UUID, owner: bytes) -> None:
        """Release the claim on refreshing a user's token while this caller still holds it.

        A claim that expired and was taken by another caller is left in place.

        Args:
            user_id: The user whose token was refreshed.
            owner: The owner token ``claim_token_refresh`` returned.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable; the claim then expires on its own.
        """
        core_refresh_claim.release(self._state, _refresh_claim_key(user_id), owner)

    def mark_archive_incomplete(self, user_id: uuid.UUID, activity_id: int) -> None:
        """Record that an activity's archive is being stored, before its first file is.

        Args:
            user_id: The user the activity belongs to.
            activity_id: The Garmin Connect activity id.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable; the caller stores nothing.
        """
        self._state.set(
            _incomplete_archive_key(user_id, activity_id), b"1", garmin_constants.INCOMPLETE_ARCHIVE_TTL_SECONDS
        )

    def mark_archive_complete(self, user_id: uuid.UUID, activity_id: int) -> None:
        """Record that every file of an activity's archive was stored or refused.

        Args:
            user_id: The user the activity belongs to.
            activity_id: The Garmin Connect activity id.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable; a later sync ingests the archive again,
                which stores nothing twice.
        """
        self._state.delete(_incomplete_archive_key(user_id, activity_id))

    def is_archive_incomplete(self, user_id: uuid.UUID, activity_id: int) -> bool:
        """Return whether a sync of an activity's archive stopped before every file was stored or refused.

        Args:
            user_id: The user the activity belongs to.
            activity_id: The Garmin Connect activity id.

        Returns:
            True when the archive has to be ingested again.

        Raises:
            StateBackendUnavailableError: When the shared state is unreachable.
        """
        return self._state.get(_incomplete_archive_key(user_id, activity_id)) is not None


def _incomplete_archive_key(user_id: uuid.UUID, activity_id: int) -> str:
    return core_attempt_state.key(garmin_constants.STATE_NAMESPACE, "incomplete_archive", f"{user_id}:{activity_id}")


def _refresh_claim_key(user_id: uuid.UUID) -> str:
    return core_attempt_state.key(garmin_constants.STATE_NAMESPACE, "token_refresh", str(user_id))
