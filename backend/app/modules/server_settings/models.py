"""ORM model for the singleton server settings row."""

from sqlalchemy import BigInteger, CheckConstraint, Float, String, false, text, true
from sqlalchemy.orm import Mapped, mapped_column

import modules.server_settings.constants as server_settings_constants
from core.database import Base


class ServerSettings(Base):
    """Server-wide configuration settings.

    Attributes:
        id: Primary key (always 1, singleton pattern).
        units: Measurement units (metric, imperial).
        public_shareable_links: Allow public shareable links.
        public_shareable_links_user_info: Show user info on
            public links.
        login_photo_set: Login photo has been configured.
        currency: Currency type (euro, dollar, pound).
        num_records_per_page: Default pagination size.
        signup_enabled: Allow user registration.
        signup_sso_enabled: Allow identity providers to create accounts at first sign-in.
        signup_require_admin_approval: Require approval for
            new signups.
        signup_require_email_verification: Require email
            verification for new signups.
        sso_enabled: Enable SSO/IdP login.
        local_login_enabled: Allow local login.
        sso_auto_redirect: Auto-redirect to SSO.
        tileserver_url: Map tile server URL template.
        tileserver_attribution: Map tile attribution.
        tileserver_api_key: API key for tile server (encrypted).
        tileserver_regenerate_thumbnails_on_change: Regenerate
            thumbnails when tile server settings change.
        map_background_color: Map background hex color.
        password_length_regular_users: Min password length
            for regular users.
        password_length_admin_users: Min password length for
            admin users.
        password_breach_check_enabled: Refuse new passwords found in a known data breach.
        require_mfa: Which accounts must have MFA (off, administrators, everyone).
        geocoding_service: Reverse-geocoding service.
        geocoding_host: Geocoding service host (NULL - default host).
        geocoding_path: Path of the geocoding service before /reverse (NULL - none).
        geocoding_use_https: Address the geocoding host over HTTPS.
        geocoding_rate_limit: Geocoding requests per second.
        geocoding_api_key: API key for the geocoding service (encrypted).
        geocoding_api_key_header: Header a Nominatim or Photon service reads the key from (NULL - no key is sent).
        session_idle_timeout_enabled: Enforce the session idle timeout; the absolute timeout always applies.
        session_idle_timeout_hours: Hours of inactivity that end a session.
        session_absolute_timeout_hours: Hours after which a session ends.
        access_token_expire_minutes: Access token lifetime in minutes.
        refresh_token_expire_days: Refresh token lifetime in days.
        api_key_max_lifetime_days: Longest lifetime of a new API key, and its default, in days.
        read_notification_retention_days: Days after which read notifications are purged (0 - never).
        activity_file_retention: How long original activity files are kept (forever, days, none).
        activity_file_retention_days: Days after which an original activity file is removed, when retention is days.
        audit_retention_days: Days after which the audit trail is pruned (0 - never).
        audit_legal_hold: Suspend all pruning of the audit trail.
        event_log_retention_days: Days after which event log records are pruned (0 - never).
        jobs_retention_days: Days after which finished job records, ingestion job records included, and failed
            bulk-import files are deleted (0 - never).
        bulk_import_folder_scan_enabled: Import the files users put in their bulk-import folders without being asked.
        activity_photos_webp_enabled: Store activity photos as WebP; never switched off again.
        activity_detail_days: Days back an account's activity detail is served, unless the account has its own
            (0 - no limit).
        health_detail_days: Days back an account's health data is served, unless the account has its own
            (0 - no limit).
        media_quota_bytes: Bytes an account's activity media may take, unless the account has its own (0 - no limit).
        bulk_import_allowed: Whether an account may import history in bulk, unless the account has its own.
        default_activity_visibility: Default activity visibility a new account starts with.
        default_hide_activity_start_time: New accounts hide the start time from others.
        default_hide_activity_location: New accounts hide the location from others.
        default_hide_activity_map: New accounts hide the map from others.
        default_hide_activity_hr: New accounts hide heart rate from others.
        default_hide_activity_calories: New accounts hide calories from others.
        default_hide_activity_power: New accounts hide power from others.
        default_hide_activity_cadence: New accounts hide cadence from others.
        default_hide_activity_elevation: New accounts hide elevation from others.
        default_hide_activity_speed: New accounts hide speed from others.
        default_hide_activity_pace: New accounts hide pace from others.
        default_hide_activity_laps: New accounts hide laps from others.
        default_hide_activity_workout_sets_steps: New accounts hide workout sets, steps and climbs from others.
        default_hide_activity_gear: New accounts hide gear from others.
        default_hide_activity_photos: New accounts hide photos from others.
        default_discoverable: Whether a new account starts in other users' username search.
        default_goal_completions_shared: Whether a new account shows others which activities completed a goal.
        default_streak_shared: Whether a new account shows others its weekly streak.
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
    """

    __tablename__ = "server_settings"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        default=1,
        nullable=False,
    )
    units: Mapped[str] = mapped_column(
        String(20),
        default="metric",
        nullable=False,
        comment="Units (metric, imperial)",
    )
    public_shareable_links: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Allow public shareable links (true - yes, false - no)",
    )
    public_shareable_links_user_info: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Allow show user info on public shareable links (true - yes, false - no)",
    )
    login_photo_set: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Is login photo set (true - yes, false - no)",
    )
    currency: Mapped[str] = mapped_column(
        String(20),
        default="euro",
        nullable=False,
        comment="Currency (euro, dollar, pound)",
    )
    num_records_per_page: Mapped[int] = mapped_column(
        default=25,
        nullable=False,
        comment="Number of records per page in lists",
    )
    signup_enabled: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Allow user sign-up registration (true - yes, false - no)",
    )
    signup_sso_enabled: Mapped[bool] = mapped_column(
        default=False,
        server_default=text("false"),
        nullable=False,
        comment="Allow identity providers to create accounts at first sign-in (true - yes, false - no)",
    )
    signup_require_admin_approval: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
        comment="Require admin approval for new sign-ups (true - yes, false - no)",
    )
    signup_require_email_verification: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
        comment="Require email verification for new sign-ups (true - yes, false - no)",
    )
    sso_enabled: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Enable SSO/IdP login (true - yes, false - no)",
    )
    local_login_enabled: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
        comment="Allow local username/password login (true - yes, false - no)",
    )
    sso_auto_redirect: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Auto-redirect to SSO if only one IdP (true - yes, false - no)",
    )
    tileserver_url: Mapped[str] = mapped_column(
        default=server_settings_constants.DEFAULT_TILE_URL,
        nullable=False,
        comment="URL template for the map tileserver",
    )
    tileserver_attribution: Mapped[str] = mapped_column(
        default=server_settings_constants.DEFAULT_TILE_ATTRIBUTION,
        nullable=False,
        comment="Attribution string for the map tileserver",
    )
    tileserver_api_key: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment=("API key encrypted for the tile server"),
    )
    tileserver_regenerate_thumbnails_on_change: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment=("Delete and regenerate all activity thumbnails when tile server settings change"),
    )
    map_background_color: Mapped[str] = mapped_column(
        default="#dddddd",
        nullable=False,
        comment="Background color for the map (hex format)",
    )
    password_length_regular_users: Mapped[int] = mapped_column(
        default=15,
        server_default=text("15"),
        nullable=False,
        comment="Minimum password length for regular users",
    )
    password_length_admin_users: Mapped[int] = mapped_column(
        default=15,
        server_default=text("15"),
        nullable=False,
        comment="Minimum password length for admin users",
    )
    password_breach_check_enabled: Mapped[bool] = mapped_column(
        default=False,
        server_default=text("false"),
        nullable=False,
        comment="Refuse new passwords found in a known data breach (true - yes, false - no)",
    )
    require_mfa: Mapped[str] = mapped_column(
        String(20),
        default="off",
        server_default="off",
        nullable=False,
        comment="Require MFA of accounts without it (off, administrators, everyone)",
    )

    geocoding_service: Mapped[str] = mapped_column(
        String(20),
        default="nominatim",
        server_default="nominatim",
        nullable=False,
        comment="Reverse-geocoding service (nominatim, photon, geocode)",
    )
    geocoding_host: Mapped[str | None] = mapped_column(
        String(253),
        default=None,
        nullable=True,
        comment="Host of the geocoding service (NULL - the service's default host)",
    )
    geocoding_path: Mapped[str | None] = mapped_column(
        String(255),
        default=None,
        nullable=True,
        comment="Path of the geocoding service before /reverse (NULL - none)",
    )
    geocoding_use_https: Mapped[bool] = mapped_column(
        default=True,
        server_default=text("true"),
        nullable=False,
        comment="Address the geocoding host over HTTPS (true - yes, false - no)",
    )
    geocoding_rate_limit: Mapped[float] = mapped_column(
        Float,
        default=1.0,
        server_default=text("1.0"),
        nullable=False,
        comment="Maximum geocoding requests per second (0 disables throttling)",
    )
    geocoding_api_key: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment="API key encrypted for the geocoding service",
    )
    geocoding_api_key_header: Mapped[str | None] = mapped_column(
        String(100),
        default=None,
        nullable=True,
        comment="Header a Nominatim or Photon service reads the API key from (NULL - no key is sent)",
    )

    session_idle_timeout_enabled: Mapped[bool] = mapped_column(
        default=False,
        server_default=text("false"),
        nullable=False,
        comment="Enforce the session idle timeout (true - yes, false - no); the absolute timeout always applies",
    )
    session_idle_timeout_hours: Mapped[int] = mapped_column(
        default=1,
        server_default=text("1"),
        nullable=False,
        comment="Hours of inactivity after which a session ends",
    )
    session_absolute_timeout_hours: Mapped[int] = mapped_column(
        default=720,
        server_default=text("720"),
        nullable=False,
        comment="Hours after which a session ends whatever its activity",
    )
    access_token_expire_minutes: Mapped[int] = mapped_column(
        default=15,
        server_default=text("15"),
        nullable=False,
        comment="Access token lifetime in minutes",
    )
    refresh_token_expire_days: Mapped[int] = mapped_column(
        default=7,
        server_default=text("7"),
        nullable=False,
        comment="Refresh token lifetime in days",
    )
    api_key_max_lifetime_days: Mapped[int] = mapped_column(
        default=365,
        server_default=text("365"),
        nullable=False,
        comment="Longest lifetime of a new API key, and its default, in days",
    )

    read_notification_retention_days: Mapped[int] = mapped_column(
        default=90,
        server_default=text("90"),
        nullable=False,
        comment="Days after which read notifications are purged (0 - never)",
    )
    activity_file_retention: Mapped[str] = mapped_column(
        String(10),
        default="forever",
        server_default="forever",
        nullable=False,
        comment="How long original activity files are kept (forever, days, none)",
    )
    activity_file_retention_days: Mapped[int] = mapped_column(
        default=365,
        server_default=text("365"),
        nullable=False,
        comment="Days after which an original activity file is removed when retention is days",
    )
    audit_retention_days: Mapped[int] = mapped_column(
        default=server_settings_constants.DEFAULT_AUDIT_RETENTION_DAYS,
        server_default=text(str(server_settings_constants.DEFAULT_AUDIT_RETENTION_DAYS)),
        nullable=False,
        comment="Days after which the audit trail is pruned (0 - never)",
    )
    audit_legal_hold: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Suspend all pruning of the audit trail (true - yes, false - no)",
    )
    event_log_retention_days: Mapped[int] = mapped_column(
        default=server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS,
        server_default=text(str(server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS)),
        nullable=False,
        comment="Days after which event log records are pruned (0 - never)",
    )
    bulk_import_folder_scan_enabled: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Import the files in the users' bulk-import folders on a schedule (true - yes, false - no)",
    )
    activity_photos_webp_enabled: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Store activity photos as WebP; never switched off again (true - yes, false - no)",
    )
    activity_detail_days: Mapped[int] = mapped_column(
        default=0,
        server_default=text("0"),
        nullable=False,
        comment="Days back an account's activity detail is served, unless the account has its own (0 - no limit)",
    )
    health_detail_days: Mapped[int] = mapped_column(
        default=0,
        server_default=text("0"),
        nullable=False,
        comment="Days back an account's health data is served, unless the account has its own (0 - no limit)",
    )
    media_quota_bytes: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default=text("0"),
        nullable=False,
        comment="Bytes an account's activity media may take, unless the account has its own (0 - no limit)",
    )
    bulk_import_allowed: Mapped[bool] = mapped_column(
        default=True,
        server_default=true(),
        nullable=False,
        comment="Whether an account may import in bulk, unless the account has its own (true - yes, false - no)",
    )
    default_activity_visibility: Mapped[str] = mapped_column(
        String(20),
        default="private",
        server_default="private",
        nullable=False,
        comment="Default activity visibility a new account starts with (public, followers, private)",
    )
    default_hide_activity_start_time: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides the start time from others (true - yes, false - no)",
    )
    default_hide_activity_location: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides the location from others (true - yes, false - no)",
    )
    default_hide_activity_map: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides the map from others (true - yes, false - no)",
    )
    default_hide_activity_hr: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides heart rate from others (true - yes, false - no)",
    )
    default_hide_activity_calories: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides calories from others (true - yes, false - no)",
    )
    default_hide_activity_power: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides power from others (true - yes, false - no)",
    )
    default_hide_activity_cadence: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides cadence from others (true - yes, false - no)",
    )
    default_hide_activity_elevation: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides elevation from others (true - yes, false - no)",
    )
    default_hide_activity_speed: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides speed from others (true - yes, false - no)",
    )
    default_hide_activity_pace: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides pace from others (true - yes, false - no)",
    )
    default_hide_activity_laps: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides laps from others (true - yes, false - no)",
    )
    default_hide_activity_workout_sets_steps: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides workout sets, steps and climbs from others (true - yes, false - no)",
    )
    default_hide_activity_gear: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides gear from others (true - yes, false - no)",
    )
    default_hide_activity_photos: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account hides photos from others (true - yes, false - no)",
    )
    default_discoverable: Mapped[bool] = mapped_column(
        default=True,
        server_default=true(),
        nullable=False,
        comment="Whether a new account starts in other users' username search (true - yes, false - no)",
    )
    default_goal_completions_shared: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account shows others which activities completed a goal (true - yes, false - no)",
    )
    default_streak_shared: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Whether a new account shows others its weekly streak (true - yes, false - no)",
    )
    jobs_retention_days: Mapped[int] = mapped_column(
        default=server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS,
        server_default=text(str(server_settings_constants.DEFAULT_RECORD_RETENTION_DAYS)),
        nullable=False,
        comment="Days after which finished job records and failed bulk-import files are deleted (0 - never)",
    )

    version: Mapped[int] = mapped_column(
        nullable=False,
        server_default="1",
        default=1,
        comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
    )

    # SQLAlchemy bumps ``version`` on each ORM flush and adds it to the UPDATE's
    # WHERE clause, raising StaleDataError when the row moved underneath.
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012

    __table_args__ = (
        CheckConstraint("id = 1", name="single_row_check"),
        CheckConstraint(
            "read_notification_retention_days BETWEEN 0 AND 3650", name="read_notification_retention_days_check"
        ),
        CheckConstraint("session_idle_timeout_hours BETWEEN 1 AND 8760", name="session_idle_timeout_hours_check"),
        CheckConstraint(
            "session_absolute_timeout_hours BETWEEN 1 AND 8760", name="session_absolute_timeout_hours_check"
        ),
        CheckConstraint("access_token_expire_minutes BETWEEN 1 AND 1440", name="access_token_expire_minutes_check"),
        CheckConstraint("refresh_token_expire_days BETWEEN 1 AND 365", name="refresh_token_expire_days_check"),
        CheckConstraint("api_key_max_lifetime_days BETWEEN 1 AND 3650", name="api_key_max_lifetime_days_check"),
        CheckConstraint(
            "session_absolute_timeout_hours >= session_idle_timeout_hours", name="session_absolute_not_below_idle_check"
        ),
        CheckConstraint("geocoding_rate_limit BETWEEN 0 AND 100", name="geocoding_rate_limit_check"),
        CheckConstraint("geocoding_service IN ('nominatim', 'photon', 'geocode')", name="geocoding_service_check"),
        CheckConstraint("activity_file_retention IN ('forever', 'days', 'none')", name="activity_file_retention_check"),
        CheckConstraint("activity_file_retention_days BETWEEN 1 AND 3650", name="activity_file_retention_days_check"),
        CheckConstraint(
            "audit_retention_days = 0 OR audit_retention_days BETWEEN 30 AND 3650", name="audit_retention_days_check"
        ),
        CheckConstraint("event_log_retention_days BETWEEN 0 AND 36500", name="event_log_retention_days_check"),
        CheckConstraint("activity_detail_days BETWEEN 0 AND 36500", name="activity_detail_days_check"),
        CheckConstraint("health_detail_days BETWEEN 0 AND 36500", name="health_detail_days_check"),
        CheckConstraint("media_quota_bytes >= 0", name="media_quota_bytes_check"),
        CheckConstraint("jobs_retention_days BETWEEN 0 AND 36500", name="jobs_retention_days_check"),
        CheckConstraint("require_mfa IN ('off', 'administrators', 'everyone')", name="require_mfa_check"),
        CheckConstraint(
            "default_activity_visibility IN ('public', 'followers', 'private')",
            name="default_activity_visibility_check",
        ),
    )


class MailSettings(Base):
    """Outgoing mail server configuration.

    Attributes:
        id: Primary key (always 1, singleton pattern).
        host: Mail server hostname; NULL means mail is disabled.
        port: Mail server port.
        security: Connection security (starttls, ssl, none).
        username: Authentication username.
        password: Authentication password (encrypted).
        from_address: Sender address; the username is used when NULL.
        version: Optimistic-concurrency counter, also sent as the ``ETag``.
    """

    __tablename__ = "mail_settings"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        default=1,
        nullable=False,
    )
    host: Mapped[str | None] = mapped_column(
        String(253),
        default=None,
        nullable=True,
        comment="Mail server hostname (NULL - mail disabled)",
    )
    port: Mapped[int] = mapped_column(
        default=587,
        server_default=text("587"),
        nullable=False,
        comment="Mail server port",
    )
    security: Mapped[str] = mapped_column(
        String(10),
        default="starttls",
        server_default="starttls",
        nullable=False,
        comment="Connection security (starttls, ssl, none)",
    )
    username: Mapped[str | None] = mapped_column(
        String(320),
        default=None,
        nullable=True,
        comment="Mail server authentication username",
    )
    password: Mapped[str | None] = mapped_column(
        String(512),
        default=None,
        nullable=True,
        comment="Mail server authentication password (encrypted)",
    )
    from_address: Mapped[str | None] = mapped_column(
        String(320),
        default=None,
        nullable=True,
        comment="Sender address (NULL - the username is used)",
    )

    version: Mapped[int] = mapped_column(
        nullable=False,
        server_default="1",
        default=1,
        comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
    )

    # SQLAlchemy bumps ``version`` on each ORM flush and adds it to the UPDATE's
    # WHERE clause, raising StaleDataError when the row moved underneath.
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012

    __table_args__ = (
        CheckConstraint("id = 1", name="mail_settings_single_row_check"),
        CheckConstraint("security IN ('starttls', 'ssl', 'none')", name="mail_settings_security_check"),
    )
