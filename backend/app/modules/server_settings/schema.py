"""Request and response shapes for server settings."""

import re
from enum import Enum
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

import core.geocoding as core_geocoding
import core.mail as core_mail
import core.portal_links as core_portal_links
import core.route_map as core_route_map
import core.sanitization as core_sanitization
import modules.activities.activity.constants as activity_constants
import modules.auth.schema as auth_schema
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.contracts as server_settings_contracts


class Units(Enum):
    """An enumeration representing measurement units.

    Attributes:
        METRIC: Metric system (e.g., meters, kilograms).
        IMPERIAL: Imperial system (e.g., miles, pounds).
    """

    METRIC = "metric"
    IMPERIAL = "imperial"


class Currency(Enum):
    """An enumeration representing supported currencies.

    Attributes:
        EURO: Represents the Euro currency.
        DOLLAR: Represents the US Dollar currency.
        POUND: Represents the British Pound currency.
    """

    EURO = "euro"
    DOLLAR = "dollar"
    POUND = "pound"


class ServerSettingsBase(BaseModel):
    """Pydantic model for server settings configuration.

    This model defines all configurable server settings for the Endurain application,
    including units, currency, authentication methods, map configuration, and password policies.

    Attributes:
        units (Units): Unit system for measurements (METRIC or IMPERIAL).
        public_shareable_links (StrictBool): Enable/disable public shareable links.
        public_shareable_links_user_info (StrictBool): Show user info on public shareable links.
        currency (Currency): Currency type (EURO, DOLLAR, or POUND).
        num_records_per_page (StrictInt): Number of records per page in lists (1-100).
        signup_enabled (StrictBool): Allow new user registration.
        sso_enabled (StrictBool): Enable SSO/IdP authentication.
        local_login_enabled (StrictBool): Allow local username/password authentication.
        sso_auto_redirect (StrictBool): Automatically redirect to SSO when exactly one identity provider is
            enabled and local login is disabled.
        tileserver_url (StrictStr): URL template for map tile server with coordinate placeholders.
        tileserver_attribution (StrictStr): Attribution string for map tile server.
        map_background_color (StrictStr): Hex color code for map background (#RRGGBB format).
        password_length_regular_users (StrictInt): Minimum password length for regular users (8-128).
        password_length_admin_users (StrictInt): Minimum password length for admin users (8-128).

    Validators:
        - validate_tileserver_url: Ensures tile server URL is secure, uses proper protocol, contains required
          placeholders, and blocks dangerous patterns.
        - validate_attribution: Sanitizes attribution string to prevent XSS attacks.

    Model Config:
        - Validates on assignment.
        - Forbids extra fields.
        - Uses enum values in serialization.
        - Supports ORM attribute mapping.
    """

    units: Units = Field(..., description="Units (metric, imperial)")
    public_shareable_links: StrictBool = Field(..., description="Allow public shareable links (true - yes, false - no)")
    public_shareable_links_user_info: StrictBool = Field(
        ...,
        description="Allow show user info on public shareable links (true - yes, false - no)",
    )
    currency: Currency = Field(..., description="Currency (euro, dollar, pound)")
    num_records_per_page: StrictInt = Field(
        ...,
        ge=1,
        le=100,
        description="Number of records per page in lists",
    )
    signup_enabled: StrictBool = Field(..., description="Allow user sign-up registration (true - yes, false - no)")
    sso_enabled: StrictBool = Field(
        ...,
        description="Enable SSO/IdP login (true - yes, false - no)",
    )
    local_login_enabled: StrictBool = Field(
        ..., description="Allow local username/password login (true - yes, false - no)"
    )
    sso_auto_redirect: StrictBool = Field(
        ..., description="Auto-redirect to SSO if only one IdP (true - yes, false - no)"
    )
    tileserver_url: StrictStr = Field(
        max_length=2048,
        min_length=1,
        description="URL template for the map tileserver",
    )
    tileserver_attribution: StrictStr = Field(
        max_length=1024,
        min_length=1,
        description="Attribution string for the map tileserver",
    )
    map_background_color: StrictStr = Field(
        max_length=7,
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description=("Background color for the map (hex format)"),
    )
    tileserver_regenerate_thumbnails_on_change: StrictBool = Field(
        ...,
        description=("Delete and regenerate all activity thumbnails when tile server settings change"),
    )
    password_length_regular_users: StrictInt = Field(
        ..., ge=8, le=128, description="Minimum password length for regular users"
    )
    password_length_admin_users: StrictInt = Field(
        ..., ge=8, le=128, description="Minimum password length for admin users"
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
        use_enum_values=True,
    )

    @field_validator("tileserver_url")
    @classmethod
    def validate_tileserver_url(cls, value: str) -> str:
        """Validate tile server URL for security and correctness.

        Args:
            value: Tile server URL template.

        Returns:
            Validated URL.

        Raises:
            ValueError: If URL is invalid or insecure.
        """
        if not value:
            return value

        # Must use http or https protocol
        if not re.match(r"^https?://", value, re.IGNORECASE):
            raise ValueError("Tile server URL must use http:// or https://")

        # Enforce HTTPS except for localhost
        if value.lower().startswith("http://") and not re.match(
            r"^http://(localhost|127\.0\.0\.1)(:|/)",
            value,
            re.IGNORECASE,
        ):
            raise ValueError("Tile server URL must use https:// (http:// only allowed for localhost)")

        # Must be a MapLibre style, or contain the tile coordinate placeholders
        required = [] if core_route_map.is_map_style_url(value) else ["{z}", "{x}", "{y}"]
        missing = [p for p in required if p not in value]
        if missing:
            missing_str = ", ".join(missing)
            raise ValueError(f"Tile server URL must contain placeholders: {missing_str}")

        # Block dangerous patterns
        dangerous = [
            r"javascript:",
            r"data:",
            r"vbscript:",
            r"file:",
            r"<script",
            r"onerror",
            r"onclick",
        ]

        for pattern in dangerous:
            if re.search(pattern, value, re.IGNORECASE):
                msg = f"Tile server URL contains disallowed: {pattern}"
                raise ValueError(msg)

        return value

    @field_validator("tileserver_attribution")
    @classmethod
    def validate_attribution(cls, value: str) -> str:
        """Sanitize tileserver attribution to prevent XSS.

        Args:
            value: Raw attribution string.

        Returns:
            Sanitized string with only safe HTML.
        """
        return core_sanitization.sanitize_attribution(value) or ""


#: Bare ``host[:port]`` authority: a hostname, IPv4 address or bracketed IPv6 literal, no scheme or path.
_GEOCODING_HOST_PATTERN = re.compile(r"^([A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?$")

#: The paths the platform accepts: segments of unreserved characters, none of them ``.`` or ``..``.
_GEOCODING_PATH_PATTERN = re.compile(r"(?:/(?!\.{1,2}(?:/|\Z))[A-Za-z0-9._~-]+)*")
#: The characters an HTTP header name may hold.
_HEADER_NAME_PATTERN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
#: The headers of the geocoding request itself, lower-cased, which the platform lets no credential replace.
_RESERVED_GEOCODING_HEADERS = frozenset({"host", "user-agent", "content-length", "transfer-encoding", "connection"})
_GEOCODING_PATH_DESCRIPTION = "Path of the geocoding service before /reverse, e.g. /v1/photon (empty - none)"
_GEOCODING_API_KEY_HEADER_DESCRIPTION = (
    "Header a Nominatim or Photon service reads the API key from, e.g. X-Api-Key (empty - no key is sent)"
)


class ServerSettingsGeocoding(BaseModel):
    """The reverse-geocoding fields, kept off the public settings model.

    A separate mixin rather than part of :class:`ServerSettingsBase`, which the public
    settings inherit: the geocoding host of a self-hosted instance is not for anonymous visitors.

    Attributes:
        geocoding_service: The reverse-geocoding service.
        geocoding_host: Host (and optional port) of the service; empty for the service's default host.
        geocoding_path: Path of the service before ``/reverse``; empty for none.
        geocoding_use_https: Address the host over HTTPS.
        geocoding_rate_limit: Maximum requests per second (0 disables throttling).
        geocoding_api_key_header: Header a Nominatim or Photon service reads the API key from; empty sends no key.
    """

    geocoding_service: core_geocoding.GeocodingService = Field(
        ..., description="Reverse-geocoding service (nominatim, photon, geocode)"
    )
    geocoding_host: StrictStr | None = Field(
        ...,
        max_length=253,
        description="Host of the geocoding service, e.g. nominatim.example.org:8080 (empty - the service's default)",
    )
    geocoding_path: StrictStr | None = Field(..., max_length=255, description=_GEOCODING_PATH_DESCRIPTION)
    geocoding_use_https: StrictBool = Field(
        ..., description="Address the geocoding host over HTTPS (true - yes, false - no)"
    )
    geocoding_rate_limit: float = Field(
        ..., ge=0, le=100, description="Maximum geocoding requests per second (0 disables throttling)"
    )
    geocoding_api_key_header: StrictStr | None = Field(
        ..., max_length=100, description=_GEOCODING_API_KEY_HEADER_DESCRIPTION
    )

    @field_validator("geocoding_host", mode="after")
    @classmethod
    def validate_geocoding_host(cls, value: str | None) -> str | None:
        """Normalise the geocoding host and refuse anything but ``host[:port]``.

        Args:
            value: The submitted host.

        Returns:
            The lower-cased host, or None when blank.

        Raises:
            ValueError: If the value carries a scheme, path or other characters.
        """
        value = (value or "").strip().lower()
        if not value:
            return None
        if not _GEOCODING_HOST_PATTERN.fullmatch(value):
            raise ValueError("Geocoding host must be a hostname or IP address with an optional port")
        return value

    @field_validator("geocoding_path", mode="after")
    @classmethod
    def validate_geocoding_path(cls, value: str | None) -> str | None:
        """Normalise the geocoding path to a leading slash and no trailing one, and refuse anything but a plain path.

        Args:
            value: The submitted path.

        Returns:
            The normalised path, or None when blank.

        Raises:
            ValueError: If the value carries a query, an empty or dot segment, or other characters.
        """
        value = (value or "").strip().rstrip("/")
        if not value:
            return None
        if not value.startswith("/"):
            value = f"/{value}"
        if not _GEOCODING_PATH_PATTERN.fullmatch(value):
            raise ValueError("Geocoding path must hold only letters, digits and -._~ between single slashes")
        return value

    @field_validator("geocoding_api_key_header", mode="after")
    @classmethod
    def validate_geocoding_api_key_header(cls, value: str | None) -> str | None:
        """Refuse a header name the geocoding request cannot carry the API key in.

        Args:
            value: The submitted header name.

        Returns:
            The header name, or None when blank.

        Raises:
            ValueError: If the value is not a header name, or names a header of the request itself.
        """
        value = (value or "").strip()
        if not value:
            return None
        if not _HEADER_NAME_PATTERN.fullmatch(value):
            raise ValueError("Geocoding API key header must be a valid header name")
        if value.lower() in _RESERVED_GEOCODING_HEADERS:
            raise ValueError("Geocoding API key header must not be a header of the request itself")
        return value


def require_access_token_below_idle_timeout(
    idle_timeout_enabled: bool, idle_timeout_hours: int, access_token_expire_minutes: int
) -> None:
    """Refuse an access token that lives as long as the enforced idle timeout.

    The idle timeout counts from the last refresh, which the client does only after an access token expires, so
    a lifetime at or above the idle timeout can end the session of a user who is active.

    Args:
        idle_timeout_enabled: Whether the idle timeout is enforced; nothing is refused while it is not.
        idle_timeout_hours: The idle timeout in hours.
        access_token_expire_minutes: The access token lifetime in minutes.

    Raises:
        ValueError: If the idle timeout is enforced and the access token lifetime is not shorter than it.
    """
    if idle_timeout_enabled and access_token_expire_minutes >= idle_timeout_hours * 60:
        raise ValueError("The access token lifetime must be shorter than the idle timeout")


class ServerSettingsSessionPolicy(BaseModel):
    """The session and token policy fields, kept off the public settings model.

    Attributes:
        session_idle_timeout_enabled: Enforce the idle session timeout; the absolute timeout always applies.
        session_idle_timeout_hours: Hours of inactivity that end a session (1-8760).
        session_absolute_timeout_hours: Hours after which a session ends (1-8760, not below the idle timeout).
        access_token_expire_minutes: Access token lifetime in minutes (1-1440).
        refresh_token_expire_days: Refresh token lifetime in days (1-365).
        api_key_max_lifetime_days: Longest lifetime of a new API key, and its default, in days (1-3650).
    """

    session_idle_timeout_enabled: StrictBool = Field(
        ...,
        description="Enforce the session idle timeout (true - yes, false - no); the absolute timeout always applies",
    )
    session_idle_timeout_hours: StrictInt = Field(
        ..., ge=1, le=8760, description="Hours of inactivity after which a session ends"
    )
    session_absolute_timeout_hours: StrictInt = Field(
        ..., ge=1, le=8760, description="Hours after which a session ends whatever its activity"
    )
    access_token_expire_minutes: StrictInt = Field(..., ge=1, le=1440, description="Access token lifetime in minutes")
    refresh_token_expire_days: StrictInt = Field(..., ge=1, le=365, description="Refresh token lifetime in days")
    api_key_max_lifetime_days: StrictInt = Field(
        ..., ge=1, le=3650, description="Longest lifetime of a new API key, and its default, in days"
    )

    @model_validator(mode="after")
    def validate_absolute_timeout(self) -> ServerSettingsSessionPolicy:
        """Refuse an absolute timeout shorter than the idle timeout.

        Returns:
            The validated model.

        Raises:
            ValueError: If the absolute timeout is below the idle timeout.
        """
        if self.session_absolute_timeout_hours < self.session_idle_timeout_hours:
            raise ValueError("The absolute session timeout cannot be shorter than the idle timeout")
        return self


def _keep_audit_trail_above_the_floor(days: int) -> int:
    """Refuse an audit retention the database would not apply.

    Raises:
        ValueError: If the retention is neither 0 nor at least the shortest one.
    """
    if 0 < days < server_settings_constants.MIN_AUDIT_RETENTION_DAYS:
        raise ValueError(
            f"must be 0 (keep everything) or at least {server_settings_constants.MIN_AUDIT_RETENTION_DAYS} days"
        )
    return days


#: How long the audit trail is kept, in days: 0 keeps everything, otherwise 30 to 3650.
AuditRetentionDays = Annotated[StrictInt, Field(ge=0, le=3650), AfterValidator(_keep_audit_trail_above_the_floor)]

_AUDIT_RETENTION_DAYS_DESCRIPTION = (
    "Days after which the audit trail is pruned: 0 keeps everything, otherwise 30 to 3650. A shorter retention also "
    "deletes the days already recorded, for good"
)
_BULK_IMPORT_FOLDER_SCAN_DESCRIPTION = (
    "Import the activity files in each active user's bulk-import folder every hour, and remove them from the folder "
    "once they are staged (true - yes, false - no)"
)
_ACTIVITY_PHOTOS_WEBP_DESCRIPTION = (
    "Store activity photos as WebP: new photos are stored as WebP, and the stored ones are converted in the background "
    "and their old files deleted. The conversion cannot be undone, so once true it stays true (true - yes, false - no)"
)
_AUDIT_LEGAL_HOLD_DESCRIPTION = "Suspend all pruning of the audit trail (true - yes, false - no)"

#: How long the event log or the job history is kept, in days: 0 keeps everything, up to the platform's own limit.
RecordRetentionDays = Annotated[StrictInt, Field(ge=0, le=36500)]

_EVENT_LOG_RETENTION_DAYS_DESCRIPTION = (
    "Days after which the records of the event log, kept for diagnostics, are pruned: 0 keeps everything"
)
_JOBS_RETENTION_DAYS_DESCRIPTION = (
    "Days after which the records of finished background jobs are pruned: 0 keeps everything. It also decides when "
    "finished import job records and the files that failed in a bulk import are deleted, for good"
)

#: How many days back an account's data is served: 0 sets no limit.
DetailDays = Annotated[StrictInt, Field(ge=0, le=36500)]

#: How many bytes the activity media of an account may take: 0 sets no limit.
MediaQuotaBytes = Annotated[StrictInt, Field(ge=0, le=server_settings_constants.MAX_MEDIA_QUOTA_BYTES)]

_ACTIVITY_DETAIL_DAYS_DESCRIPTION = (
    "Days back the detail of an account's activities (map, charts, original file and export) is served, counted from "
    "the day an activity was recorded: 0 sets no limit. An account may have its own value"
)
_HEALTH_DETAIL_DAYS_DESCRIPTION = (
    "Days back the health data of an account is served, counted from the day of a record: 0 sets no limit. An account "
    "may have its own value"
)
_MEDIA_QUOTA_BYTES_DESCRIPTION = (
    "Bytes the activity media of an account may take: 0 sets no limit. An account may have its own value"
)
_BULK_IMPORT_ALLOWED_DESCRIPTION = (
    "Allow accounts to import history in bulk (true - yes, false - no). An account may have its own value"
)


class ServerSettingsRetention(BaseModel):
    """The data retention fields, kept off the public settings model.

    Attributes:
        read_notification_retention_days: Days after which read notifications are purged (0 disables pruning).
        activity_file_retention: How long original activity files are kept (forever, days, none).
        activity_file_retention_days: Days after which an original activity file is removed (1-3650); applies
            when ``activity_file_retention`` is ``days``.
        audit_retention_days: Days after which the audit trail is pruned (0 keeps everything, otherwise 30-3650).
        audit_legal_hold: Suspend all pruning of the audit trail.
        event_log_retention_days: Days after which event log records are pruned (0-36500, 0 keeps everything).
        jobs_retention_days: Days after which finished job records, ingestion job records included, and failed
            bulk-import files are deleted (0-36500, 0 keeps everything).
    """

    read_notification_retention_days: StrictInt = Field(
        ..., ge=0, le=3650, description="Days after which read notifications are purged (0 - never)"
    )
    activity_file_retention: server_settings_contracts.ActivityFileRetention = Field(
        ...,
        description=(
            "How long original activity files are kept: forever, days or none. A shorter retention also removes "
            "the files already stored, at the next daily run, and an activity whose file is gone is not recomputed "
            "by a later analysis version or exported with its original file"
        ),
    )
    activity_file_retention_days: StrictInt = Field(
        ...,
        ge=1,
        le=3650,
        description="Days after which an original activity file is removed, counted from when it was stored; "
        "applies when the retention is days",
    )
    audit_retention_days: AuditRetentionDays = Field(..., description=_AUDIT_RETENTION_DAYS_DESCRIPTION)
    audit_legal_hold: StrictBool = Field(..., description=_AUDIT_LEGAL_HOLD_DESCRIPTION)
    event_log_retention_days: RecordRetentionDays = Field(..., description=_EVENT_LOG_RETENTION_DAYS_DESCRIPTION)
    jobs_retention_days: RecordRetentionDays = Field(..., description=_JOBS_RETENTION_DAYS_DESCRIPTION)


_KEPT_WHEN_OMITTED = "Kept as stored when a change omits it"


class ServerSettingsPrivacyDefaults(BaseModel):
    """The privacy settings a new account starts with, kept off the public settings model.

    Each is named after the privacy setting it is the default of. An account that exists keeps its own settings.
    They have default factories, not defaults: a client written for v0.22 does not send them, a write applies only the
    fields that were set, and the published schema must not promise a value an omitted field never gets.

    Attributes:
        default_activity_visibility: Default activity visibility.
        default_hide_activity_start_time: Hide the start time from others.
        default_hide_activity_location: Hide the location from others.
        default_hide_activity_map: Hide the map from others.
        default_hide_activity_hr: Hide heart rate from others.
        default_hide_activity_calories: Hide calories from others.
        default_hide_activity_power: Hide power from others.
        default_hide_activity_cadence: Hide cadence from others.
        default_hide_activity_elevation: Hide elevation from others.
        default_hide_activity_speed: Hide speed from others.
        default_hide_activity_pace: Hide pace from others.
        default_hide_activity_laps: Hide laps from others.
        default_hide_activity_workout_sets_steps: Hide workout sets, steps and climbs from others.
        default_hide_activity_gear: Hide gear from others.
        default_hide_activity_photos: Hide photos from others.
        default_discoverable: Appear in other users' username search.
        default_goal_completions_shared: Show others which activities completed a goal.
        default_streak_shared: Show others the weekly streak on the profile.
    """

    default_activity_visibility: activity_constants.ActivityVisibility = Field(
        default_factory=lambda: activity_constants.ActivityVisibility.PRIVATE,
        description=f"Default activity visibility a new account starts with. {_KEPT_WHEN_OMITTED}",
    )
    default_hide_activity_start_time: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide the start time from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_location: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide the location from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_map: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide the map from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_hr: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide heart rate from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_calories: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide calories from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_power: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide power from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_cadence: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide cadence from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_elevation: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide elevation from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_speed: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide speed from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_pace: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide pace from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_laps: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide laps from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_workout_sets_steps: StrictBool = Field(
        default_factory=bool,
        description=f"Does a new account hide workout sets, steps and climbs from others. {_KEPT_WHEN_OMITTED}",
    )
    default_hide_activity_gear: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide gear from others. {_KEPT_WHEN_OMITTED}"
    )
    default_hide_activity_photos: StrictBool = Field(
        default_factory=bool, description=f"Does a new account hide photos from others. {_KEPT_WHEN_OMITTED}"
    )
    default_discoverable: StrictBool = Field(
        default_factory=lambda: True,
        description=f"Does a new account start in other users' username search. {_KEPT_WHEN_OMITTED}",
    )
    default_goal_completions_shared: StrictBool = Field(
        default_factory=bool,
        description=f"Does a new account show others which activities completed a goal. {_KEPT_WHEN_OMITTED}",
    )
    default_streak_shared: StrictBool = Field(
        default_factory=bool,
        description=f"Does a new account show others its weekly streak. {_KEPT_WHEN_OMITTED}",
    )


class ServerSettingsEdit(
    ServerSettingsBase,
    ServerSettingsGeocoding,
    ServerSettingsSessionPolicy,
    ServerSettingsRetention,
    ServerSettingsPrivacyDefaults,
):
    """Request body for editing the server settings.

    A full replacement: every setting is required except the API keys, which are never returned, and the audit
    retention, legal hold, event log retention, job retention, bulk-import folder scan, activity photos as WebP,
    account limits, privacy defaults, geocoding path and geocoding API key header, which a client written for v0.22 does
    not know.
    Omitting one of those keeps its stored value, because a write applies only the fields that were set. The row id and
    the login-photo flag are not here: the id is fixed (singleton) and the flag is set only by the login-photo upload
    and delete routes, so a stale form can never reset it.

    Attributes:
        tileserver_api_key: Plain-text API key for the tile server; stored encrypted
            and never returned. Omit it to keep the stored key; send null or an
            empty string to remove it.
        signup_sso_enabled: Allow identity providers to create accounts at first sign-in
            (true - yes, false - no).
        signup_require_admin_approval: Require admin approval for new sign-ups
            (true - yes, false - no).
        signup_require_email_verification: Require email verification for new
            sign-ups (true - yes, false - no).
        password_breach_check_enabled: Refuse a new password found in a known data breach, checked against
            the Have I Been Pwned range API (true - yes, false - no).
        require_mfa: Which accounts must have MFA (off, administrators, everyone).
        geocoding_api_key: Plain-text API key for the geocoding service; same
            write-only semantics as ``tileserver_api_key``.
        geocoding_path: Path of the geocoding service before ``/reverse``; omit it to keep the stored value.
        geocoding_api_key_header: Header a Nominatim or Photon service reads the API key from; omit it to keep the
            stored value.
        audit_retention_days: Days after which the audit trail is pruned; omit it to keep the stored value.
        audit_legal_hold: Suspend all pruning of the audit trail; omit it to keep the stored value.
        event_log_retention_days: Days after which event log records are pruned; omit it to keep the stored value.
        jobs_retention_days: Days after which finished job records and failed bulk-import files are deleted; omit it
            to keep the stored value.
        bulk_import_folder_scan_enabled: Import the files in the users' bulk-import folders every hour; omit it to
            keep the stored value.
        activity_photos_webp_enabled: Store activity photos as WebP, which cannot be switched off again; omit it to
            keep the stored value.
        activity_detail_days: Days back the activity detail of an account without its own value is served; omit it to
            keep the stored value.
        health_detail_days: Days back the health data of an account without its own value is served; omit it to keep
            the stored value.
        media_quota_bytes: Bytes the activity media of an account without its own value may take; omit it to keep the
            stored value.
        bulk_import_allowed: Whether an account without its own value may import in bulk; omit it to keep the stored
            value.
    """

    # Capped so the Fernet token (about 1.37x the plain length) fits the 512-char column.
    tileserver_api_key: StrictStr | None = Field(
        default=None,
        max_length=256,
        description="API key for the tile server (write-only); omit to keep, null or empty to remove",
    )
    geocoding_api_key: StrictStr | None = Field(
        default=None,
        max_length=256,
        description="API key for the geocoding service (write-only); omit to keep, null or empty to remove",
    )
    # Default factories, as below: an omitted field keeps the stored value.
    geocoding_path: StrictStr | None = Field(
        default_factory=lambda: None,
        max_length=255,
        description=f"{_GEOCODING_PATH_DESCRIPTION}. Omit to keep the stored value",
    )
    geocoding_api_key_header: StrictStr | None = Field(
        default_factory=lambda: None,
        max_length=100,
        description=f"{_GEOCODING_API_KEY_HEADER_DESCRIPTION}. Omit to keep the stored value",
    )
    signup_sso_enabled: StrictBool = Field(
        ...,
        description=(
            "Allow identity providers to create accounts at first sign-in; a provider must also allow it "
            "(true - yes, false - no)"
        ),
    )
    signup_require_admin_approval: StrictBool = Field(
        ...,
        description="Require admin approval for new sign-ups (true - yes, false - no)",
    )
    signup_require_email_verification: StrictBool = Field(
        ...,
        description="Require email verification for new sign-ups (true - yes, false - no)",
    )
    password_breach_check_enabled: StrictBool = Field(
        ...,
        description=(
            "Refuse a new password found in a known data breach, checked against the Have I Been Pwned range API "
            "with a 5-character hash prefix; allowed when the service is unreachable (true - yes, false - no)"
        ),
    )
    require_mfa: server_settings_contracts.RequireMfa = Field(
        ...,
        description=(
            "Which accounts must have MFA: off, administrators or everyone. An account it covers without MFA can "
            "only enrol it and sign out"
        ),
    )
    # A default factory, not a default: the published schema must not promise a value an omitted field never gets.
    audit_retention_days: AuditRetentionDays = Field(
        default_factory=lambda: server_settings_constants.DEFAULT_AUDIT_RETENTION_DAYS,
        description=f"{_AUDIT_RETENTION_DAYS_DESCRIPTION}. Omit to keep the stored value",
    )
    audit_legal_hold: StrictBool = Field(
        default_factory=bool, description=f"{_AUDIT_LEGAL_HOLD_DESCRIPTION}. Omit to keep the stored value"
    )
    event_log_retention_days: RecordRetentionDays = Field(
        default_factory=lambda: server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS,
        description=f"{_EVENT_LOG_RETENTION_DAYS_DESCRIPTION}. Omit to keep the stored value",
    )
    jobs_retention_days: RecordRetentionDays = Field(
        default_factory=lambda: server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS,
        description=f"{_JOBS_RETENTION_DAYS_DESCRIPTION}. Omit to keep the stored value",
    )
    bulk_import_folder_scan_enabled: StrictBool = Field(
        default_factory=bool, description=f"{_BULK_IMPORT_FOLDER_SCAN_DESCRIPTION}. Omit to keep the stored value"
    )
    activity_photos_webp_enabled: StrictBool = Field(
        default_factory=bool, description=f"{_ACTIVITY_PHOTOS_WEBP_DESCRIPTION}. Omit to keep the stored value"
    )
    activity_detail_days: DetailDays = Field(
        default_factory=int, description=f"{_ACTIVITY_DETAIL_DAYS_DESCRIPTION}. Omit to keep the stored value"
    )
    health_detail_days: DetailDays = Field(
        default_factory=int, description=f"{_HEALTH_DETAIL_DAYS_DESCRIPTION}. Omit to keep the stored value"
    )
    media_quota_bytes: MediaQuotaBytes = Field(
        default_factory=int, description=f"{_MEDIA_QUOTA_BYTES_DESCRIPTION}. Omit to keep the stored value"
    )
    bulk_import_allowed: StrictBool = Field(
        default_factory=lambda: True, description=f"{_BULK_IMPORT_ALLOWED_DESCRIPTION}. Omit to keep the stored value"
    )

    @field_validator("geocoding_api_key", mode="after")
    @classmethod
    def validate_geocoding_api_key(cls, value: str | None) -> str | None:
        """Refuse an API key a request header cannot carry.

        Args:
            value: The submitted key.

        Returns:
            The key, unchanged.

        Raises:
            ValueError: If the key is not printable ASCII or has space around it.
        """
        if value and not (value.isascii() and value.isprintable() and value == value.strip()):
            raise ValueError("Geocoding API key must be printable ASCII with no space around it")
        return value


class ServerSettingsEditRequest(ServerSettingsEdit):
    """The body of ``PUT /server-settings``: the settings and, when needed, the administrator's step-up.

    Attributes:
        step_up: The administrator's own step-up verification, or null when no security-relevant setting changes;
            it is never a setting. The key is always sent, as a ``PUT`` body states the whole resource.
    """

    step_up: auth_schema.StepUpVerification | None = Field(
        ...,
        description=(
            "The administrator's step-up verification, required when a security-relevant setting changes; "
            "null otherwise"
        ),
    )

    @model_validator(mode="after")
    def validate_access_token_lifetime(self) -> ServerSettingsEditRequest:
        """Refuse an access token lifetime that is not shorter than the enforced idle timeout.

        The check belongs to the request, not to the shared session policy fields: a stored row that predates it
        must still read, and the administrator edits it into validity.

        Returns:
            The validated model.

        Raises:
            ValueError: If the idle timeout is enforced and the access token lifetime is not shorter than it.
        """
        require_access_token_below_idle_timeout(
            self.session_idle_timeout_enabled, self.session_idle_timeout_hours, self.access_token_expire_minutes
        )
        return self

    def to_edit(self) -> ServerSettingsEdit:
        """Return the settings the client sent, without the step-up.

        Returns:
            The settings as a :class:`ServerSettingsEdit`, with the same fields set.
        """
        return ServerSettingsEdit.model_validate(self.model_dump(exclude={"step_up"}, exclude_unset=True))


class ServerSettingsRead(ServerSettingsEdit):
    """The settings row as stored, for in-process use only.

    Never a response model: the tile API key is the stored (encrypted) value.
    Clients get :class:`ServerSettingsAdminRead` or :class:`ServerSettingsReadPublic`.

    Attributes:
        id: Unique identifier (always 1, singleton pattern).
        login_photo_set: Whether a custom login photo is configured.
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
    """

    # Wider than the edit cap: the stored value is the Fernet token, which this model also reads.
    tileserver_api_key: StrictStr | None = Field(
        default=None,
        max_length=512,
        description="API key for the tile server",
    )
    geocoding_api_key: StrictStr | None = Field(
        default=None,
        max_length=512,
        description="API key for the geocoding service",
    )
    id: StrictInt = Field(..., description="Unique identifier for server settings (always 1)")
    login_photo_set: StrictBool = Field(..., description="Is login photo set (true - yes, false - no)")
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter")


class ServerSettingsAdminRead(
    ServerSettingsBase,
    ServerSettingsGeocoding,
    ServerSettingsSessionPolicy,
    ServerSettingsRetention,
    ServerSettingsPrivacyDefaults,
):
    """Complete server settings response for admins; API keys are never returned.

    Attributes:
        id: Unique identifier (always 1, singleton pattern).
        login_photo_set: Whether a custom login photo is configured.
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
        tileserver_api_key_set: Whether a tile API key is stored.
        geocoding_api_key_set: Whether a geocoding API key is stored.
        signup_sso_enabled: Allow identity providers to create accounts at first sign-in.
        signup_require_admin_approval: Require admin approval for new sign-ups.
        signup_require_email_verification: Require email verification for new sign-ups.
        password_breach_check_enabled: Refuse a new password found in a known data breach.
        require_mfa: Which accounts must have MFA (off, administrators, everyone).
        bulk_import_folder_scan_enabled: Import the files in the users' bulk-import folders every hour.
        activity_photos_webp_enabled: Store activity photos as WebP; never switched off again.
        activity_detail_days: Days back the activity detail of an account without its own value is served.
        health_detail_days: Days back the health data of an account without its own value is served.
        media_quota_bytes: Bytes the activity media of an account without its own value may take.
        bulk_import_allowed: Whether an account without its own value may import in bulk.
        step_up_fields: The settings whose change needs the administrator's step-up; read-only.
        logs_viewer_enabled: Whether the server log can be read through the API on this deployment; read-only.
        admin_console_url: Admin console to link to (ADMIN_CONSOLE_URL), empty outside the distributed profile;
            read-only.
    """

    # The server always sends the privacy defaults, which only a change may omit.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: StrictInt = Field(..., description="Unique identifier for server settings (always 1)")
    login_photo_set: StrictBool = Field(..., description="Is login photo set (true - yes, false - no)")
    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter")
    tileserver_api_key_set: StrictBool = Field(
        ..., description="Is a tile server API key stored (true - yes, false - no)"
    )
    geocoding_api_key_set: StrictBool = Field(..., description="Is a geocoding API key stored (true - yes, false - no)")
    signup_sso_enabled: StrictBool = Field(
        ...,
        description=(
            "Allow identity providers to create accounts at first sign-in; a provider must also allow it "
            "(true - yes, false - no)"
        ),
    )
    signup_require_admin_approval: StrictBool = Field(
        ...,
        description="Require admin approval for new sign-ups (true - yes, false - no)",
    )
    signup_require_email_verification: StrictBool = Field(
        ...,
        description="Require email verification for new sign-ups (true - yes, false - no)",
    )
    password_breach_check_enabled: StrictBool = Field(
        ...,
        description=(
            "Refuse a new password found in a known data breach, checked against the Have I Been Pwned range API "
            "with a 5-character hash prefix; allowed when the service is unreachable (true - yes, false - no)"
        ),
    )
    require_mfa: server_settings_contracts.RequireMfa = Field(
        ...,
        description=(
            "Which accounts must have MFA: off, administrators or everyone. An account it covers without MFA can "
            "only enrol it and sign out"
        ),
    )
    bulk_import_folder_scan_enabled: StrictBool = Field(..., description=_BULK_IMPORT_FOLDER_SCAN_DESCRIPTION)
    activity_photos_webp_enabled: StrictBool = Field(..., description=_ACTIVITY_PHOTOS_WEBP_DESCRIPTION)
    activity_detail_days: DetailDays = Field(..., description=_ACTIVITY_DETAIL_DAYS_DESCRIPTION)
    health_detail_days: DetailDays = Field(..., description=_HEALTH_DETAIL_DAYS_DESCRIPTION)
    media_quota_bytes: MediaQuotaBytes = Field(..., description=_MEDIA_QUOTA_BYTES_DESCRIPTION)
    bulk_import_allowed: StrictBool = Field(..., description=_BULK_IMPORT_ALLOWED_DESCRIPTION)
    step_up_fields: list[StrictStr] = Field(
        ..., description="The settings whose change needs the administrator's step-up"
    )
    logs_viewer_enabled: StrictBool = Field(
        ..., description="Can the server log be read through the API (true - yes, false - no)"
    )
    admin_console_url: str | None = Field(
        ...,
        description="Admin console to link to in the settings menu; null when unset or when the profile is not "
        "`distributed`",
    )


class ServerSettingsReadPublic(ServerSettingsBase):
    """Public-facing schema for unauthenticated server settings access.

    Provides only public-safe server settings. Used for the public API
    endpoint that doesn't require authentication.

    Inherits all safe fields from ServerSettingsBase but explicitly
    excludes admin-level configuration fields. The email-verification
    requirement is public because the sign-up form depends on it and the
    sign-up response already discloses it; admin approval stays admin-only.

    Attributes:
        signup_require_email_verification: Whether a new sign-up must verify its email
            address, which is also when the password is chosen.
        login_photo_set: Whether a custom login photo is configured.
        allowed_redirect_uris: Exact redirect addresses (ALLOWED_REDIRECT_URIS) that
            SSO redirects may target, so the frontend validates the same allow-list
            as the backend.
        mail_configured: Whether a mail server is set, so the sign-in page offers a
            password reset only when one can be sent.
        account_portal_links: External links for the settings menu (ACCOUNT_PORTAL_LINKS);
            empty outside the distributed profile.
    """

    login_photo_set: StrictBool = Field(..., description="Is login photo set (true - yes, false - no)")
    signup_require_email_verification: StrictBool = Field(
        ...,
        description="Require email verification for new sign-ups (true - yes, false - no)",
    )
    allowed_redirect_uris: list[str] = Field(
        ...,
        description="Exact addresses SSO redirects may target",
    )
    mail_configured: StrictBool = Field(
        ...,
        description="Is a mail server set, so password reset emails can be sent (true - yes, false - no)",
    )
    account_portal_links: list[core_portal_links.AccountPortalLink] = Field(
        ...,
        description="External links to show in the settings menu, in order",
    )


class LoginPhotoRead(BaseModel):
    """The login photo after an upload.

    Attributes:
        version: The server settings version that identifies the stored photo; the public photo route
            sends it as the ``ETag``.
    """

    version: StrictInt = Field(..., ge=1, description="Version that identifies the stored photo")


class TileMapsTemplate(BaseModel):
    """Schema representing available tile map templates.

    Attributes:
        name: Human-readable name of the tile map template.
        url_template: URL template for fetching map tiles.
        attribution: HTML string for map attribution.
        requires_api_key_frontend: Indicates if an API key is required on the
            frontend to use the tile map.
        requires_api_key_backend: Indicates if an API key is required on the
            backend to use the tile map.
    """

    template_id: StrictStr = Field(
        ...,
        min_length=1,
        description=("Template identifier (e.g., 'openstreetmap', 'stadia_outdoors')"),
    )
    name: StrictStr = Field(..., min_length=1, description="Human-readable name of the tile map template")
    url_template: StrictStr = Field(..., min_length=1, description="URL template for fetching map tiles")
    attribution: StrictStr = Field(..., min_length=1, description="HTML string for map attribution")
    map_background_color: StrictStr = Field(
        max_length=7,
        min_length=7,
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description=("Hex color code for map background (e.g., #dddddd)"),
    )
    requires_api_key_frontend: StrictBool = Field(
        ...,
        description=("Indicates if an API key is required on the frontend to use the tile map"),
    )
    requires_api_key_backend: StrictBool = Field(
        ...,
        description=("Indicates if an API key is required on the backend to use the tile map"),
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )


class MailSettingsEdit(BaseModel):
    """Request body for editing the mail server settings.

    A full replacement except for the password.

    Attributes:
        host: Mail server hostname; empty or null disables mail.
        port: Mail server port.
        security: Connection security.
        username: Authentication username.
        from_address: Sender address; the username is used when empty.
        password: Plain-text password; stored encrypted and never returned. Omit it
            to keep the stored password; send null or an empty string to remove it.
    """

    host: StrictStr | None = Field(..., max_length=253, description="Mail server hostname (empty - mail disabled)")
    port: StrictInt = Field(..., ge=1, le=65535, description="Mail server port")
    security: core_mail.MailSecurity = Field(..., description="Connection security (starttls, ssl, none)")
    username: StrictStr | None = Field(..., max_length=320, description="Mail server authentication username")
    from_address: StrictStr | None = Field(
        ..., max_length=320, description="Sender address (empty - the username is used)"
    )
    # Capped so the Fernet token (about 1.37x the plain length) fits the 512-char column.
    password: StrictStr | None = Field(
        default=None,
        max_length=256,
        description="Mail server password (write-only); omit to keep, null or empty to remove",
    )

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    @field_validator("host", "username", "from_address", mode="after")
    @classmethod
    def _empty_to_none(cls, value: str | None) -> str | None:
        """Treat a blank string as unset.

        Args:
            value: The submitted value.

        Returns:
            The stripped value, or None when it is blank.
        """
        return (value.strip() or None) if value is not None else None


class MailSettingsEditRequest(MailSettingsEdit):
    """The body of ``PUT /server-settings/email/settings``: the mail settings and the administrator's step-up.

    Attributes:
        step_up: The administrator's own step-up verification; it is never a mail setting.
    """

    step_up: auth_schema.StepUpVerification = Field(
        ..., description="The administrator's step-up verification, required to edit the mail settings"
    )

    def to_edit(self) -> MailSettingsEdit:
        """Return the mail settings the client sent, without the step-up.

        Returns:
            The settings as a :class:`MailSettingsEdit`, with the same fields set.
        """
        return MailSettingsEdit.model_validate(self.model_dump(exclude={"step_up"}, exclude_unset=True))


class MailSettingsRead(MailSettingsEdit):
    """The mail settings row as stored, for in-process use only.

    Never a response model: the password is the stored (encrypted) value.

    Attributes:
        id: Unique identifier (always 1, singleton pattern).
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid", use_enum_values=True)

    # Wider than the edit cap: the stored value is the Fernet token, which this model also reads.
    password: StrictStr | None = Field(default=None, max_length=512, description="Mail server password")
    id: StrictInt = Field(..., description="Unique identifier for mail settings (always 1)")
    version: StrictInt = Field(default=1, ge=1, description="Optimistic-concurrency counter")


class EmailStatus(BaseModel):
    """Whether outgoing email is usable, and why not when it is not.

    Attributes:
        configured: True when the mail settings are valid and email can be sent.
        problems: Reasons email is disabled. Names settings, never their values.
    """

    configured: bool
    problems: list[str]


class MailSettingsAdminRead(BaseModel):
    """Mail server settings response for admins; the password is never returned.

    Attributes:
        id: Unique identifier (always 1, singleton pattern).
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
        host: Mail server hostname, or null when mail is disabled.
        port: Mail server port.
        security: Connection security.
        username: Authentication username.
        from_address: Sender address, or null when the username is used.
        password_set: Whether a password is stored.
        email_status: Whether outgoing email is usable with these settings; read-only.
    """

    id: StrictInt
    version: StrictInt = Field(..., ge=1, description="Optimistic-concurrency counter")
    host: StrictStr | None
    port: StrictInt
    security: core_mail.MailSecurity
    username: StrictStr | None
    from_address: StrictStr | None
    password_set: StrictBool = Field(..., description="Is a mail server password stored (true - yes, false - no)")
    email_status: EmailStatus = Field(..., description="Whether outgoing email is usable with these settings")

    model_config = ConfigDict(use_enum_values=True)
