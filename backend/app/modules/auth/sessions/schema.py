"""User session schemas."""

import uuid
from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
)

import core.pagination as core_pagination
import modules.auth.constants as auth_constants


class UserSessionsBase(BaseModel):
    """Base user session schema with safe fields.

    Attributes:
        id: Unique session identifier.
        ip_address: Client IP address.
        device_type: Device type.
        operating_system: Operating system name.
        operating_system_version: OS version string.
        browser: Browser name.
        browser_version: Browser version string.
        created_at: Session creation timestamp.
        last_activity_at: Last activity timestamp.
        expires_at: Session expiration timestamp.
        app_redirect_uri: The native-app redirect address the session was handed to, or null.
        app_id: Reverse-domain name of the app the session was signed in with, or null.
        app_name: The name the app gave itself, or null.
    """

    id: uuid.UUID = Field(..., description="Unique session identifier")
    ip_address: StrictStr = Field(..., max_length=45, description="Client IP address")
    device_type: StrictStr = Field(..., max_length=45, description="Device type")
    operating_system: StrictStr = Field(..., max_length=45, description="Operating system")
    operating_system_version: StrictStr = Field(..., max_length=45, description="OS version")
    browser: StrictStr = Field(..., max_length=45, description="Browser name")
    browser_version: StrictStr = Field(..., max_length=45, description="Browser version")
    created_at: datetime = Field(..., description="Session creation timestamp")
    last_activity_at: datetime = Field(..., description="Last activity timestamp")
    expires_at: datetime = Field(..., description="Session expiration timestamp")
    app_redirect_uri: StrictStr | None = Field(
        None,
        max_length=500,
        description="Redirect address of the native app the session was signed in through, or null",
    )
    app_id: StrictStr | None = Field(
        None,
        max_length=255,
        description="Reverse-domain name of the app the session was signed in with, as the app claims it; "
        "null when it did not name itself",
    )
    app_name: StrictStr | None = Field(
        None, max_length=100, description="Name the app gave itself at the sign-in, or null; unverified text"
    )

    model_config = ConfigDict(from_attributes=True)


class UserSessionsRead(UserSessionsBase):
    """User session read schema for API responses.

    Extends base with user_id and the current-session marker. Excludes sensitive fields
    like refresh_token.

    Attributes:
        user_id: User ID that owns this session.
        is_current: Whether the session is the caller's own.
    """

    user_id: uuid.UUID = Field(..., description="User ID that owns this session")
    is_current: StrictBool = Field(False, description="Whether this is the session the request is made from")


#: One page of a user's sessions.
UserSessionsPage = core_pagination.Page[UserSessionsRead]


class UserSessionsInternal(UserSessionsBase):
    """Internal user session schema with all fields.

    Used for CRUD operations. Includes sensitive fields like
    refresh_token that should never be
    exposed in API responses.

    Attributes:
        user_id: User ID that owns this session.
        refresh_token: Hashed session refresh token.
        oauth_state_id: Link to OAuth state for PKCE.
        tokens_exchanged: Prevents duplicate mobile token
            exchange.
        token_family_id: UUID for token family reuse
            detection.
        rotation_count: Number of times refresh token
            rotated.
        last_rotation_at: Timestamp of last token rotation.
        client_type: The client the session was created for.
        auth_time: When the user signed in.
        amr: Authentication methods of the sign-in.
        device_hash: SHA-256 hex digest of the known-device id the session signed in from, or null.
    """

    user_id: uuid.UUID = Field(..., description="User ID that owns this session")
    refresh_token: StrictStr | None = Field(None, description="Hashed session refresh token")
    oauth_state_id: StrictStr | None = Field(
        None,
        max_length=64,
        description="Link to OAuth state for PKCE validation",
    )
    tokens_exchanged: StrictBool = Field(
        default=False,
        description="Prevents duplicate token exchange for mobile",
    )
    token_family_id: uuid.UUID = Field(
        ...,
        description="UUID identifying token family for reuse detection",
    )
    rotation_count: StrictInt = Field(
        default=0,
        ge=0,
        description="Number of times refresh token has been rotated",
    )
    last_rotation_at: datetime | None = Field(None, description="Timestamp of last token rotation")
    client_type: auth_constants.ClientType = Field(..., description="Client type the session was created for")
    auth_time: datetime = Field(..., description="When the user signed in")
    amr: list[StrictStr] = Field(..., description="Authentication methods of the sign-in (RFC 8176 values)")
    device_hash: StrictStr | None = Field(
        None,
        max_length=64,
        description="SHA-256 hex digest of the known-device id the session signed in from",
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
    )
