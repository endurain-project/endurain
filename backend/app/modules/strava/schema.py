"""Strava request and response shapes."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt, StrictStr

import core.job_status as core_job_status
import modules.auth.schema as auth_schema
import modules.strava.constants as strava_constants


class StravaClientCredentials(BaseModel):
    """A user's Strava API application credentials.

    Attributes:
        client_id: The Strava application's client id.
        client_secret: The Strava application's client secret.
        step_up: The caller's step-up verification, which replacing the client needs.
    """

    model_config = ConfigDict(extra="forbid")

    client_id: int = Field(gt=0)
    client_secret: SecretStr = Field(min_length=1, max_length=255)
    step_up: auth_schema.StepUpVerification = Field(..., description="Step-up verification authorising the change")


class StravaLinkRequest(BaseModel):
    """The OAuth callback values that complete a Strava link.

    Attributes:
        state: The one-time state stored before the OAuth round-trip.
        code: The authorization code Strava returned.
        scope: The comma-separated scopes Strava reports as granted.
    """

    model_config = ConfigDict(extra="forbid")

    state: str = Field(min_length=strava_constants.OAUTH_STATE_MIN_LENGTH, max_length=128)
    code: str = Field(min_length=1, max_length=255)
    scope: str = Field(min_length=1, max_length=255)


class StravaState(BaseModel):
    """The one-time state the browser round-trips through Strava.

    Attributes:
        state: The opaque state, to be sent to Strava and handed back with the authorization code.
    """

    state: str


class StravaGearImportType(StrEnum):
    """The gear types a Strava export file carries; the values are the ``GearType`` wire values.

    Attributes:
        BIKE: ``bikes.csv``.
        SHOES: ``shoes.csv``.
    """

    BIKE = "bike"
    SHOES = "shoes"


class StravaGearImportResult(BaseModel):
    """What a Strava gear CSV import created.

    Attributes:
        imported: How many gear entries the upload produced.
    """

    imported: int


class StravaSyncStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued Strava link, gear sync or unlink is.

    Attributes:
        kind: The job kind: ``strava_link``, ``strava_gear`` or ``strava_unlink``.
    """

    kind: Literal["strava_link", "strava_gear", "strava_unlink"]


class StravaIntegrationRead(BaseModel):
    """A user's Strava application and link, as the Strava services read them.

    The secrets stay encrypted; the services decrypt them where they are used.

    Attributes:
        client_id: Encrypted Strava client ID.
        client_secret: Encrypted Strava client secret.
        client_version: The application's optimistic-concurrency counter.
        access_token: Encrypted Strava access token.
        refresh_token: Encrypted Strava refresh token.
        token_expires_at: When the access token expires.
        revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        sync_gear: Whether Strava gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: StrictStr | None = None
    client_secret: StrictStr | None = None
    client_version: StrictInt = Field(ge=1)
    access_token: StrictStr | None = None
    refresh_token: StrictStr | None = None
    token_expires_at: datetime | None = None
    revoked_at: datetime | None = None
    sync_gear: StrictBool = False


class StravaProfileSettings(BaseModel):
    """The Strava settings a profile archive carries: never a token or a credential.

    Attributes:
        sync_gear: Whether Strava gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid")

    sync_gear: StrictBool
