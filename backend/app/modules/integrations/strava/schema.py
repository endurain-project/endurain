"""Strava request and response shapes, and the settings its profile archive entry carries."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

import core.job_status as core_job_status
import modules.auth.schema as auth_schema
import modules.integrations.strava.constants as strava_constants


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
        imported: How many gear entries were created.
        skipped: How many rows of the file created nothing: no name, a name repeated in the file, or a nickname the
            user already has.
    """

    imported: int
    skipped: int


class StravaComponentImportResult(BaseModel):
    """What a Strava components CSV import created.

    Attributes:
        imported: How many components were created.
        skipped: How many rows of the file created nothing: a bike the user does not have or has twice under that
            name, a component type Endurain has no equivalent of, a value too long to store, or a component the bike
            already has (same type, brand and model).
    """

    imported: int
    skipped: int


class StravaSyncStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued Strava link, gear sync or unlink is.

    Attributes:
        kind: The job kind: ``strava_link``, ``strava_gear`` or ``strava_unlink``.
        retry_after: When a gear sync or unlink waiting for Strava's rate limit runs again; ``null`` unless it waits.
            ``error_code`` is ``too_many_requests`` when the sync kept meeting the limit and was failed.
    """

    kind: Literal["strava_link", "strava_gear", "strava_unlink"]
    retry_after: datetime | None = Field(
        default=None, description="When a sync waiting for Strava's rate limit runs again"
    )


class StravaProfileSettings(BaseModel):
    """The Strava settings a profile archive carries: never a token or a credential.

    Attributes:
        sync_gear: Whether Strava gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid")

    sync_gear: StrictBool
