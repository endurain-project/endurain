"""One holder at a time for a refresh, over the platform ``StateProvider``.

A provider that rotates its refresh token on every refresh rejects the second of two concurrent refreshes, and one
with reuse detection revokes the grant, so only the holder of a claim refreshes the token. Data derived from a user's
records, such as their stored daily training loads, is recomputed by the holder alone, so a burst of changes does not
replay it on every worker. Each claim stores an owner token only its holder knows, and a release deletes the claim
only while it still holds that token: a holder whose claim expired mid-refresh and was taken by another frees nothing.
A claim its holder never releases expires on its own.

An unreachable state is raised, not absorbed: whether a refresh may go ahead without a claim is the caller's
decision. A caller that goes ahead holds :data:`UNRECORDED_OWNER`, whose release frees nothing. The caller builds
the key, so the storage key of each claim stays its own.
"""

import uuid
from typing import Final

import jasil.providers as platform_providers

#: The owner token of a refresh that went ahead without a recorded claim; no stored claim equals it.
UNRECORDED_OWNER: Final = b""


def claim(state: platform_providers.StateProvider, key: str, ttl_seconds: int) -> bytes | None:
    """Claim the right to refresh what a key names.

    Args:
        state: The platform state provider.
        key: The claim's storage key, which names what to refresh.
        ttl_seconds: Seconds until a claim that is never released expires.

    Returns:
        The owner token to give to :func:`release`, or ``None`` when another holder has the claim.

    Raises:
        StateBackendUnavailableError: When the shared state is unreachable.
    """
    owner = uuid.uuid4().bytes
    return owner if state.set_if_absent(key, owner, ttl_seconds) else None


def release(state: platform_providers.StateProvider, key: str, owner: bytes) -> None:
    """Release a claim while its holder still has it.

    Args:
        state: The platform state provider.
        key: The claim's storage key.
        owner: The owner token :func:`claim` returned, or :data:`UNRECORDED_OWNER`.

    Raises:
        StateBackendUnavailableError: When the shared state is unreachable; the claim then expires on its own.
    """
    state.delete_if_equals(key, owner)
