"""Strava constants and closed vocabularies."""

from enum import StrEnum

import core.job_status as core_job_status
import core.sync_range as core_sync_range
import modules.activities.activity.constants as activity_constants

PROVIDER_NAME = "strava"

#: How many days one activity list call may cover: Strava filters by ``after``/``before`` with no span cap, so a
#: range is walked in checkpoint-sized chunks.
ACTIVITY_WINDOW = core_sync_range.WindowLimit(None)

#: The name the Strava export layout registers under with bulk import.
BULK_IMPORT_FORMAT_NAME = "strava"

#: The member of a Strava export that lists its activities.
BULK_IMPORT_ACTIVITIES_FILE = "activities.csv"

#: The members of a Strava export that list its gear and bike components; each is optional.
BULK_IMPORT_BIKES_FILE = "bikes.csv"
BULK_IMPORT_SHOES_FILE = "shoes.csv"
BULK_IMPORT_COMPONENTS_FILE = "components.csv"

#: Most photos one activity takes from an export's manifest; Strava's own limit is far lower, so a longer list is
#: hostile or corrupt.
BULK_IMPORT_MAX_PHOTOS_PER_ACTIVITY = 50

#: The languages Strava is offered in, as CLDR locales, with the regional ones that write dates differently.
EXPORT_LANGUAGES = (
    "en", "en_GB", "cs", "da", "de", "es", "es_419", "fr", "id", "it", "ja", "ms", "nb", "nl", "pl", "pt", "pt_BR",
    "ru", "sv", "th", "tr", "vi", "zh_Hans", "zh_Hant",
)  # fmt: skip

#: The directory under ``FILES_DIR`` each user's Strava export is dropped in, one subdirectory per user.
BULK_IMPORT_DIR_NAME = "strava_import"

#: The name a shoe with no name in a Strava gear export gets, followed by a number that keeps it unique.
UNNAMED_SHOE_NICKNAME_PREFIX = "Unnamed Shoe "

#: Largest gear CSV accepted: a gear list is a few hundred rows at most.
GEAR_CSV_MAX_BYTES = 2 * 1024 * 1024

#: The Endurain bike component type of each component type Strava's ``components.csv`` names, keyed by the name
#: casefolded with its whitespace collapsed. Strava's component types not listed here are not imported.
COMPONENT_TYPES_BY_STRAVA_NAME: dict[str, str] = {
    "bottom bracket": "bottom_bracket",
    "cassette": "cassette",
    "chain": "chain",
    "chainrings": "chainrings",
    "crankset": "crankset",
    "fork": "fork",
    "frame": "frame",
    "front brake": "front_break",
    "front brake cable": "front_break_cable",
    "front brake lever": "front_break_lever",
    "front brake pads": "front_break_pads",
    "front brake rotor": "front_break_rotor",
    "front derailleur": "front_derailleur",
    "front shifter cable": "front_shifter_cable",
    "front shock": "front_shock",
    "front tire": "front_tire",
    "front wheel": "front_wheel",
    "handlebar": "handlebar",
    "headset": "headset",
    "pedals": "pedals",
    "rear brake": "back_break",
    "rear brake cable": "back_break_cable",
    "rear brake lever": "back_break_lever",
    "rear brake pads": "back_break_pads",
    "rear brake rotor": "back_break_rotor",
    "rear derailleur": "rear_derailleur",
    "rear shifter cable": "rear_shifter_cable",
    "rear shock": "rear_shock",
    "rear tire": "back_tire",
    "rear wheel": "back_wheel",
    "saddle": "saddle",
    "seatpost": "seatpost",
    "shift levers": "shift_levers",
    "stem": "stem",
}

#: The OAuth scopes a Strava link needs, comma-separated as Strava lists them; the web client requests exactly these.
REQUIRED_OAUTH_SCOPES = ("read", "profile:read_all", "activity:read_all")

#: Seconds a request to Strava may take before it is abandoned; stravalib sets no timeout of its own.
HTTP_TIMEOUT_SECONDS = 30

#: Seconds the user has to finish the Strava consent screen before the one-time state expires.
OAUTH_STATE_TTL_SECONDS = 10 * 60

# Bytes of randomness in a server-issued OAuth state; a state shorter than its encoding is refused.
OAUTH_STATE_BYTES = 32
OAUTH_STATE_MIN_LENGTH = 32

#: Seconds a token refresh claim lasts if its holder dies before releasing it.
TOKEN_REFRESH_CLAIM_TTL_SECONDS = 60

# Activities an unlink deletes per transaction, so a large account never holds every row lock at once.
UNLINK_DELETE_BATCH_SIZE = 500

#: Users whose Strava data is deleted per pass of the revoked-access job.
REVOKED_DELETE_PAGE_SIZE = 50

#: Days after Strava refuses a user's refresh token before their Strava API data is deleted, unless they relink.
REVOKED_DATA_GRACE_DAYS = 7

#: The key of Strava's section of a profile archive, which holds the gear sync setting as ``data/<key>.json``.
PROFILE_ARCHIVE_KEY = "strava_integration"

# Event sources recorded on a queued sync, by who asked for it.
SYNC_SOURCE_API = "api:strava_sync"
SYNC_SOURCE_SCHEDULER = "scheduler:strava_sync"

#: Minutes between two passes that queue again the gear syncs and unlinks whose rate limit cleared: Strava's
#: short limit resets every 15 minutes.
SYNC_REDISPATCH_MINUTES = 5


class SyncKind(StrEnum):
    """What a queued Strava sync does."""

    LINK = "link"
    GEAR = "gear"
    UNLINK = "unlink"


#: Seconds a client waits before polling a queued sync of each kind: a link is one token exchange.
SYNC_POLL_SECONDS: dict[SyncKind, int] = {SyncKind.LINK: 2, SyncKind.GEAR: 5, SyncKind.UNLINK: 5}


def job_kind(kind: SyncKind) -> str:
    """Name the job kind of a queued sync.

    Args:
        kind: What the sync does.

    Returns:
        The job kind, such as ``strava_link``.
    """
    return f"{PROVIDER_NAME}_{kind.value}"


def activity_type_for_sport_name(name: str) -> activity_constants.ActivityType | None:
    """Map a Strava sport's display name, as its export writes it, to the activity type it is.

    The name is English and matched ignoring case, spaces and hyphens. A name Endurain has no type for is not made a
    workout, unlike :func:`~modules.activities.activity.constants.define_activity_type`.

    Args:
        name: The sport's display name, such as ``Mountain Bike Ride`` or ``E-Bike Ride``.

    Returns:
        The activity type, or None when the name matches none.
    """
    type_id = activity_constants.ACTIVITY_NAME_TO_ID.get("".join(name.casefold().split()).replace("-", ""))
    return None if type_id is None else activity_constants.ActivityType.from_stored(type_id)


#: Where a queued sync is; shared by every provider's sync state.
SyncStatus = core_job_status.JobState
