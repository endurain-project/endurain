"""Inter-module data shapes for server settings.

Separate from ``schema.py`` (the HTTP request/response payloads) because these
are shapes other modules consume, not shapes a client ever sees — keeping them
apart also keeps the generated OpenAPI free of internal types.
"""

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum


@dataclass(frozen=True)
class TileServerSettings:
    """The configured map-tile source, ready to render with.

    Attributes:
        tile_url: Tile URL template, or None when unconfigured.
        background_color: Map canvas background colour, or None when unconfigured.
        api_key: Tile-provider API key, **decrypted**. Decryption happens inside
            the owning module so a consumer never handles the ciphertext or the
            key material.
    """

    tile_url: str | None = None
    background_color: str | None = None
    api_key: str | None = None


@dataclass(frozen=True)
class SessionPolicy:
    """How long tokens and sessions live.

    Attributes:
        access_token_ttl: Lifetime of a new access token.
        refresh_token_ttl: Lifetime of a new refresh token and of the session it renews.
        idle_timeout: Inactivity after which a session ends, or None when the idle timeout is disabled.
        absolute_timeout: Age after which a session ends whatever its activity; always applies.
        api_key_max_lifetime: Longest lifetime of a new API key, and the lifetime it gets when none is asked for.
    """

    access_token_ttl: timedelta
    refresh_token_ttl: timedelta
    idle_timeout: timedelta | None
    absolute_timeout: timedelta
    api_key_max_lifetime: timedelta


class RequireMfa(StrEnum):
    """Which accounts the server requires to have MFA.

    Attributes:
        OFF: No account is required to.
        ADMINISTRATORS: Administrators are.
        EVERYONE: Every account is.
    """

    OFF = "off"
    ADMINISTRATORS = "administrators"
    EVERYONE = "everyone"

    def covers(self, *, is_admin: bool) -> bool:
        """Return whether the requirement applies to an account.

        Args:
            is_admin: Whether the account is an administrator.

        Returns:
            True when the account must have MFA.
        """
        if self is RequireMfa.EVERYONE:
            return True
        return self is RequireMfa.ADMINISTRATORS and is_admin


@dataclass(frozen=True)
class AccessPolicy:
    """What the server decides about a request's credential, read once per request.

    Attributes:
        session: How long tokens and sessions live.
        require_mfa: Which accounts must have MFA.
    """

    session: SessionPolicy
    require_mfa: RequireMfa


class ActivityFileRetention(StrEnum):
    """How long the original activity files are kept.

    Attributes:
        FOREVER: Every file is kept until its activity is deleted.
        DAYS: A file is removed once it has been stored for the configured number of days.
        NONE: No file is kept after its import.
    """

    FOREVER = "forever"
    DAYS = "days"
    NONE = "none"


@dataclass(frozen=True)
class ActivityFileRetentionPolicy:
    """The retention of original activity files, as the ingestion and the daily expiry read it.

    Attributes:
        mode: How long the files are kept.
        days: The age in days at which a file expires; only applies to ``ActivityFileRetention.DAYS``.
    """

    mode: ActivityFileRetention
    days: int

    @property
    def keeps_files(self) -> bool:
        """Whether an import stores its source file."""
        return self.mode is not ActivityFileRetention.NONE

    def expiry_age(self) -> timedelta | None:
        """Return how old a stored file must be to expire.

        Returns:
            The age, zero for ``NONE`` (every stored file expires), or ``None`` when files are kept forever.
        """
        if self.mode is ActivityFileRetention.DAYS:
            return timedelta(days=self.days)
        if self.mode is ActivityFileRetention.NONE:
            return timedelta(0)
        return None
