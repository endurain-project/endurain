"""The data shapes the Strava module exchanges with Strava's token endpoint and with composition."""

from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict


class StravaTokens(TypedDict):
    """The tokens Strava returns when an authorization code is exchanged or a token is refreshed.

    Attributes:
        access_token: The short-lived token that authenticates API calls.
        refresh_token: The token the next access token is refreshed with; Strava rotates it.
        expires_at: When the access token expires, in seconds since the epoch.
    """

    access_token: str
    refresh_token: str
    expires_at: int


@dataclass(frozen=True, kw_only=True)
class StravaProfileStatus:
    """What a user's profile shows of their Strava link.

    Attributes:
        is_linked: Whether a Strava token is stored.
        revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        data_deletion_at: When the Strava data is deleted unless the user relinks, ``None`` while access is intact.
        client_version: The Strava application's version, which setting it echoes in ``If-Match``.
    """

    is_linked: bool
    revoked_at: datetime | None
    data_deletion_at: datetime | None
    client_version: int
