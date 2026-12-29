"""Strava data shapes that are never serialized.

They are what the module exchanges with Strava's token endpoint, the application a sign-in carries until its link
completes, what it hands the profile reader, and the shape its services read a user's Strava rows as.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import TypedDict

from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr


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
class StravaClient:
    """A Strava application's credentials in plain text, held from the sign-in until its link stores them.

    Attributes:
        client_id: The application's client id.
        client_secret: The application's client secret.
    """

    client_id: str
    client_secret: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class StravaProfileStatus:
    """What a user's profile shows of their Strava link.

    Attributes:
        is_linked: Whether a Strava token is stored.
        revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        data_deletion_at: When the Strava data is deleted unless the user relinks, ``None`` while access is intact.
    """

    is_linked: bool
    revoked_at: datetime | None
    data_deletion_at: datetime | None


class StravaIntegration(BaseModel):
    """A user's Strava application and link, as the Strava services read them.

    The secrets stay encrypted; the services decrypt them where they are used.

    Attributes:
        client_id: Encrypted Strava client ID.
        client_secret: Encrypted Strava client secret.
        access_token: Encrypted Strava access token.
        refresh_token: Encrypted Strava refresh token.
        token_expires_at: When the access token expires.
        revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        sync_gear: Whether Strava gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: StrictStr | None = None
    client_secret: StrictStr | None = None
    access_token: StrictStr | None = None
    refresh_token: StrictStr | None = None
    token_expires_at: datetime | None = None
    revoked_at: datetime | None = None
    sync_gear: StrictBool = False
