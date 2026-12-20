"""Garmin Connect request and response shapes, and the settings its profile archive entry carries."""

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, field_validator

import core.job_status as core_job_status
import modules.auth.schema as auth_schema
import modules.garmin.constants as garmin_constants

# What an ``Authorization`` header value may carry: a key outside it cannot be sent.
_VISIBLE_ASCII = re.compile(r"[\x21-\x7E]+")


class GarminLogin(BaseModel):
    """Credentials a user submits to link Garmin Connect.

    Attributes:
        username: The Garmin Connect username.
        password: The Garmin Connect password.
        is_cn: Whether the account is on Garmin's China region.
        step_up: The caller's step-up verification, which linking needs.
    """

    username: str = Field(min_length=1, max_length=250)
    password: SecretStr = Field(min_length=1, max_length=250)
    is_cn: bool = False
    step_up: auth_schema.StepUpVerification = Field(..., description="Step-up verification authorising the link")

    model_config = ConfigDict(extra="forbid")


class GarminApiKeyLink(BaseModel):
    """A personal API key a user submits to link Garmin Connect.

    The key never appears in a representation or a validation error. It holds visible ASCII only, which an
    ``Authorization`` header carries.

    Attributes:
        api_key: The personal API key.
        is_cn: Whether the account is on Garmin's China region.
        step_up: The caller's step-up verification, which linking needs.
    """

    api_key: SecretStr = Field(min_length=1, max_length=500)
    is_cn: bool = False
    step_up: auth_schema.StepUpVerification = Field(..., description="Step-up verification authorising the link")

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    @field_validator("api_key", mode="before")
    @classmethod
    def _strip_whitespace(cls, value: object) -> object:
        """Drop the whitespace a key is pasted with, before its length is checked.

        Raises:
            ValueError: When the stripped key holds a character other than visible ASCII; the message never
                repeats the key.
        """
        if not isinstance(value, str):
            return value
        key = value.strip()
        if key and not _VISIBLE_ASCII.fullmatch(key):
            raise ValueError("A personal API key holds visible ASCII characters only")
        return key


class MFARequest(BaseModel):
    """The MFA code a user submits to finish a link attempt."""

    mfa_code: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9]+$")

    model_config = ConfigDict(extra="forbid")

    @field_validator("mfa_code", mode="before")
    @classmethod
    def _strip_separators(cls, value: object) -> object:
        """Drop the whitespace and dashes a code is pasted or autofilled with, such as ``123 456``."""
        if isinstance(value, str):
            return "".join(value.split()).replace("-", "")
        return value


class GarminLinkStatus(core_job_status.JobStatus):
    """Where a Garmin Connect link attempt is.

    Attributes:
        kind: Always ``garmin_link``.
        mfa_required: ``true`` while the login waits for a code the user submits through ``POST /garmin/mfa``;
            ``status`` is ``running`` then.
        error_code: Why the attempt failed; set only when ``status`` is ``failed``.
    """

    kind: Literal["garmin_link"]
    mfa_required: bool = Field(default=False, description="The login waits for an MFA code")
    error_code: garmin_constants.LinkFailure | None = Field(default=None, description="Why the attempt failed")


class GarminSyncStatus(core_job_status.JobStatusOpenFailure):
    """Where a queued Garmin Connect gear, health or activity file sync is.

    Attributes:
        kind: What the sync pulls, as its job kind; ``garmin_sync_health_recent`` is the scheduled pull of the last
            day of health data.
        retry_after: When a health range sync waiting for Garmin Connect's rate limit runs again; ``null`` unless
            it waits. ``error_code`` is ``too_many_requests`` when the sync kept meeting the limit and was failed.
        start_date: First day a health range sync fetches; ``null`` for other kinds.
        end_date: Last day a health range sync fetches, inclusive; ``null`` for other kinds.
    """

    kind: Literal["garmin_sync_gear", "garmin_sync_health", "garmin_sync_health_recent", "garmin_sync_activity_file"]
    retry_after: datetime | None = Field(
        default=None, description="When a sync waiting for Garmin's rate limit runs again"
    )
    start_date: date | None = Field(
        default=None, description="First day a health range sync fetches; null for other kinds"
    )
    end_date: date | None = Field(
        default=None, description="Last day a health range sync fetches; null for other kinds"
    )


class GarminProfileSettings(BaseModel):
    """The Garmin Connect settings a profile archive carries: never a token.

    Attributes:
        sync_gear: Whether Garmin Connect gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid")

    sync_gear: StrictBool
