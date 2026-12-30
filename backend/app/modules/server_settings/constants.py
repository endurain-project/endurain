"""Constants for server settings."""

from typing import TypedDict

#: Storage area and key of the custom login-page photo. On the local backend the area is the
#: ``{DATA_DIR}/server_images`` directory. The area holds this one fixed key, so its lifecycle needs no
#: sweep: the delete route removes the blob once the settings row clears the flag, a delete the storage
#: backend refuses leaves a blob the next upload overwrites at the same key, and a leftover is invisible
#: while the flag is clear — one server-branding image, not user data.
LOGIN_PHOTO_STORAGE_AREA = "server_images"
LOGIN_PHOTO_STORAGE_KEY = "login.webp"

#: Side, in pixels, of the stored login photo: an upload is cropped to its centred square, reduced to this size and
#: stored as WebP, and an upload whose shorter side is under it is refused.
LOGIN_PHOTO_SIZE = 1000

#: Largest accepted login-photo upload, in bytes. The login page shows it full-bleed to
#: every anonymous visitor, so it is capped well below the generic image upload limit.
LOGIN_PHOTO_MAX_BYTES = 5 * 1024 * 1024

#: The tile source a fresh install starts with, and the built-in OpenStreetMap preset.
DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
DEFAULT_TILE_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

#: Tile domains the CSP ``img-src`` and ``connect-src`` directives always allow, here and in the ``endurain-web`` image
#: (docker/web/default.conf.template).
DEFAULT_ALLOWED_TILE_DOMAINS: list[str] = [
    "https://*.openstreetmap.org",  # OpenStreetMap
    "https://*.stadiamaps.com",  # Stadia Maps
]

#: The settings that govern who can sign up or sign in, whether MFA is required, how long a session or token lives,
#: whether public links reveal their owner, where the server sends its own requests (the geocoding service and the
#: tile server, which the server dials with the stored API keys), how long the original activity files, the audit
#: trail and the job history, which the failed bulk-import files follow, are kept, whether the activity photos are
#: converted to WebP, which deletes the ones it replaces, the limits of every account without its own, and the privacy
#: settings a new account starts with. Changing the stored value of any of them needs the administrator's step-up, so a
#: stolen access token cannot weaken authentication, expose users, redirect outgoing requests, limit every account, or
#: have users' files or the evidence in the audit trail deleted for good. The write-only API keys,
#: the geocoding rate limit, appearance, paging, the public-links switch and the retention of notifications and of the
#: event log are not here.
SECURITY_FIELDS: frozenset[str] = frozenset(
    {
        "signup_enabled",
        "signup_sso_enabled",
        "signup_require_admin_approval",
        "signup_require_email_verification",
        "sso_enabled",
        "sso_auto_redirect",
        "local_login_enabled",
        "password_length_regular_users",
        "password_length_admin_users",
        "password_breach_check_enabled",
        "require_mfa",
        "session_idle_timeout_enabled",
        "session_idle_timeout_hours",
        "session_absolute_timeout_hours",
        "access_token_expire_minutes",
        "refresh_token_expire_days",
        "api_key_max_lifetime_days",
        "public_shareable_links_user_info",
        "geocoding_service",
        "geocoding_host",
        "geocoding_path",
        "geocoding_use_https",
        "geocoding_api_key_header",
        "tileserver_url",
        "activity_file_retention",
        "activity_file_retention_days",
        "audit_retention_days",
        "audit_legal_hold",
        "jobs_retention_days",
        "activity_photos_webp_enabled",
        "activity_detail_days",
        "health_detail_days",
        "media_quota_bytes",
        "bulk_import_allowed",
        "default_activity_visibility",
        "default_hide_activity_start_time",
        "default_hide_activity_location",
        "default_hide_activity_map",
        "default_hide_activity_hr",
        "default_hide_activity_calories",
        "default_hide_activity_power",
        "default_hide_activity_cadence",
        "default_hide_activity_elevation",
        "default_hide_activity_speed",
        "default_hide_activity_pace",
        "default_hide_activity_laps",
        "default_hide_activity_workout_sets_steps",
        "default_hide_activity_gear",
        "default_hide_activity_photos",
        "default_discoverable",
        "default_goal_completions_shared",
        "default_streak_shared",
    }
)

#: Days the audit trail is kept until an administrator changes it.
DEFAULT_AUDIT_RETENTION_DAYS = 90
#: Shortest audit retention, in days: the database refuses to drop any part of the trail younger than this.
MIN_AUDIT_RETENTION_DAYS = 30
#: Days the event log and the job history are kept until an administrator changes them.
DEFAULT_RECORD_RETENTION_DAYS = 90

#: Largest media quota, in bytes: the largest whole number every JSON client reads exactly.
MAX_MEDIA_QUOTA_BYTES = 2**53 - 1


class TileMapsTemplateFields(TypedDict):
    """The fields of a built-in tile map template, keyed by its template id in ``TILE_MAPS_TEMPLATES``."""

    name: str
    url_template: str
    attribution: str
    map_background_color: str
    requires_api_key_frontend: bool
    requires_api_key_backend: bool


TILE_MAPS_TEMPLATES: dict[str, TileMapsTemplateFields] = {
    "openstreetmap": {
        "name": "OpenStreetMap",
        "url_template": DEFAULT_TILE_URL,
        "attribution": DEFAULT_TILE_ATTRIBUTION,
        "map_background_color": "#e8e8e8",
        "requires_api_key_frontend": False,
        "requires_api_key_backend": False,
    },
    "alidade_smooth": {
        "name": "Stadia Maps Alidade Smooth",
        "url_template": "https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png",
        "attribution": (
            '&copy; <a href="https://stadiamaps.com/" target="_blank">Stadia Maps</a> &copy; <a '
            'href="https://openmaptiles.org/" target="_blank">OpenMapTiles</a> &copy; <a '
            'href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>'
        ),
        "map_background_color": "#f5f5f5",
        "requires_api_key_frontend": False,
        "requires_api_key_backend": True,
    },
    "alidade_smooth_dark": {
        "name": "Stadia Maps Alidade Smooth Dark",
        "url_template": "https://tiles.stadiamaps.com/tiles/alidade_smooth_dark/{z}/{x}/{y}{r}.png",
        "attribution": (
            '&copy; <a href="https://stadiamaps.com/" target="_blank">Stadia Maps</a> &copy; <a '
            'href="https://openmaptiles.org/" target="_blank">OpenMapTiles</a> &copy; <a '
            'href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>'
        ),
        "map_background_color": "#2a2a2a",
        "requires_api_key_frontend": False,
        "requires_api_key_backend": True,
    },
    "alidade_satellite": {
        "name": "Stadia Maps Alidade Satellite",
        "url_template": "https://tiles.stadiamaps.com/tiles/alidade_satellite/{z}/{x}/{y}.jpg",
        "attribution": (
            "&copy; CNES, Distribution Airbus DS, &copy; Airbus DS, &copy; PlanetObserver (Contains Copernicus Data) | "
            '&copy; <a href="https://stadiamaps.com/" target="_blank">Stadia Maps</a> &copy; <a '
            'href="https://openmaptiles.org/" target="_blank">OpenMapTiles</a> &copy; <a '
            'href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>'
        ),
        "map_background_color": "#1a1a1a",
        "requires_api_key_frontend": True,
        "requires_api_key_backend": True,
    },
    "stadia_outdoors": {
        "name": "Stadia Maps Outdoors",
        "url_template": "https://tiles.stadiamaps.com/tiles/outdoors/{z}/{x}/{y}{r}.png",
        "attribution": (
            '&copy; <a href="https://stadiamaps.com/" target="_blank">Stadia Maps</a> &copy; <a '
            'href="https://openmaptiles.org/" target="_blank">OpenMapTiles</a> &copy; <a '
            'href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>'
        ),
        "map_background_color": "#e0e0e0",
        "requires_api_key_frontend": False,
        "requires_api_key_backend": True,
    },
}

#: The switch that converts the activity photos to WebP, which is never switched off again.
ACTIVITY_PHOTOS_WEBP_FIELD = "activity_photos_webp_enabled"

#: Settings that change what a map renders, so a change to one regenerates the thumbnails.
MAP_FIELDS = frozenset({"tileserver_url", "tileserver_api_key", "map_background_color"})

API_KEY_FIELD = "tileserver_api_key"
API_KEY_LABEL = "tile API key"
GEOCODING_API_KEY_FIELD = "geocoding_api_key"
GEOCODING_API_KEY_LABEL = "geocoding API key"

#: Write-only secret field name to what it is called in messages.
SECRET_FIELDS = {API_KEY_FIELD: API_KEY_LABEL, GEOCODING_API_KEY_FIELD: GEOCODING_API_KEY_LABEL}
GEOCODING_FIELDS = frozenset(
    {
        "geocoding_service",
        "geocoding_host",
        "geocoding_path",
        "geocoding_use_https",
        "geocoding_rate_limit",
        "geocoding_api_key",
        "geocoding_api_key_header",
    }
)

MAIL_CREDENTIAL_FIELD = "password"
MAIL_CREDENTIAL_LABEL = "SMTP password"
