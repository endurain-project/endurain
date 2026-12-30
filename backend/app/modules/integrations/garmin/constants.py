"""Garmin Connect constants and closed vocabularies."""

from enum import StrEnum

import core.job_status as core_job_status
import core.sync_range as core_sync_range

PROVIDER_NAME = "garmin"

#: The namespace of Garmin Connect's rate limits, refresh claims and incomplete archives in the shared state. It is not
#: the provider's name: an incomplete archive marked before the name changed is read for 30 days.
STATE_NAMESPACE = "garminconnect"

#: How many days one activity list call may cover: both link methods list activities by date, paged, with no span
#: cap, so a range is walked in checkpoint-sized chunks.
ACTIVITY_WINDOW = core_sync_range.WindowLimit(None)

#: The name the Garmin export layout registers under with bulk import.
BULK_IMPORT_FORMAT_NAME = "garmin"

#: How the members of a Garmin export that list its activities end; the export splits the list over numbered parts.
BULK_IMPORT_SUMMARY_SUFFIX = "_summarizedActivities.json"

#: How the member of a Garmin export that lists the gear and what each piece was used for ends.
BULK_IMPORT_GEAR_SUFFIX = "_gear.json"

#: The members of a Garmin export that hold its health history, as patterns of their file name: the summary of each day
#: (steps, resting heart rate), the nights, the health status of each night (overnight HRV) and the weigh-ins among
#: other measurements. The export splits all but the last over the time they cover.
BULK_IMPORT_DAYS_PATTERN = "UDSFile_*.json"
BULK_IMPORT_NIGHTS_PATTERN = "*_sleepData.json"
BULK_IMPORT_HEALTH_STATUS_PATTERN = "*_healthStatusData.json"
BULK_IMPORT_BODY_PATTERN = "*_userBioMetrics.json"

#: The most JSON values of a Garmin export an import holds in memory at once, some hundreds of MiB at worst. A summary
#: part of a few hundred activities has about 500,000 and five years of health history about 450,000.
BULK_IMPORT_MAX_JSON_VALUES = 2_000_000

#: The ZIPs of a Garmin export that hold its activity files, among the watch's other files. The export's other ZIPs,
#: such as device backups, are never opened, so their content is not inspected either.
BULK_IMPORT_NESTED_ARCHIVES = ("DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_*.zip",)

#: Garmin Connect's activity types that say less than an activity file does (lap or open water, road or gravel, indoor
#: or not), so one of them never replaces the type of a file of the same sport.
GENERIC_ACTIVITY_TYPES = frozenset({"cycling", "swimming", "running", "walking", "casual_walking"})

#: The directory under ``FILES_DIR`` each user's Garmin export is dropped in, one subdirectory per user.
BULK_IMPORT_DIR_NAME = "garmin_import"

#: Seconds an activity file's start may differ from its summary entry's start and still be that entry.
BULK_IMPORT_START_TOLERANCE_SECONDS = 60

#: The key of Garmin Connect's section of a profile archive, which holds the gear sync setting as ``data/<key>.json``.
PROFILE_ARCHIVE_KEY = "garmin_integration"

#: The path under which both link methods serve the archive of an activity's original file, by activity id.
ORIGINAL_FILE_PATH = "/download-service/files/activity"

#: How many bytes of a downloaded archive are held in memory at a time.
DOWNLOAD_CHUNK_BYTES = 1024 * 1024

#: The host of Garmin Connect's Personal API for accounts on garmin.com.
PERSONAL_API_HOST = "https://personal.connectapi.garmin.com"

#: The host of Garmin Connect's Personal API for accounts on garmin.cn.
PERSONAL_API_HOST_CN = "https://personal.connectapi.garmin.cn"

#: The path, under a Personal API host, where a personal API key is exchanged for a 24 hour access token.
PERSONAL_API_KEY_EXCHANGE_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"

#: Seconds a Personal API call may take before it fails.
PERSONAL_API_HTTP_TIMEOUT_SECONDS = 30

#: Activities asked for in one Personal API page, which is also the step of the page offset.
PERSONAL_API_PAGE_SIZE = 99

#: The job kind of a link attempt.
LINK_JOB = "garmin_link"

#: Seconds a client waits before polling a Garmin Connect link attempt (a login takes a few seconds).
LINK_POLL_SECONDS = 2

#: Seconds a client waits before polling a Garmin Connect gear or activity file sync.
SYNC_POLL_SECONDS = 5

# A login waits this long for the user's MFA code. The stores' lifetimes must exceed it so a live
# attempt never expires under the poller.
MFA_WAIT_SECONDS = 180

# Lifetime of a link attempt's claim and state: the MFA wait plus a login that is slow to answer.
LINK_TTL_SECONDS = MFA_WAIT_SECONDS + 240

# How long a refresh waits after Garmin Connect answers 429, which reports no reset time.
RATE_LIMIT_COOLDOWN_SECONDS = 15 * 60

# A token refresh is one HTTP call of at most 30 seconds, so its claim expires after twice that.
TOKEN_REFRESH_CLAIM_TTL_SECONDS = 60

# How long an activity's archive stays marked incomplete, so a sync that lists the activity again fetches it again.
INCOMPLETE_ARCHIVE_TTL_SECONDS = 30 * 24 * 60 * 60

# How long a sync waits for another process's token refresh before it is deferred, and how often it looks.
TOKEN_REFRESH_WAIT_SECONDS = 10
TOKEN_REFRESH_POLL_SECONDS = 0.5

#: How many days one health call may cover: the strictest endpoint of the two link methods, the Personal API's
#: daily steps (28 days; its sleep takes 31, and a password link fetches sleep a day at a time).
HEALTH_WINDOW = core_sync_range.WindowLimit(28)

#: How many days, today included, the scheduled health pull reads: a watch that syncs a day or two late leaves no gap.
HEALTH_RECENT_DAYS = 3

#: The event source recorded on a queued sync.
SYNC_SOURCE_API = "api:garmin_sync"


class SyncKind(StrEnum):
    """What a queued Garmin Connect sync pulls.

    Attributes:
        GEAR: The gear.
        HEALTH: A range of health data, only in a sync queued before the shared health sync existed, which runs it.
        ACTIVITY_FILE: One activity's original file.
    """

    GEAR = "gear"
    HEALTH = "health"
    ACTIVITY_FILE = "activity_file"


#: Where a queued sync is; shared by every provider's sync state.
SyncStatus = core_job_status.JobState


def job_name(kind: SyncKind) -> str:
    """Name the job kind of a queued sync.

    Args:
        kind: What the sync pulls.

    Returns:
        The job kind, such as ``garmin_sync_gear``.
    """
    return f"garmin_sync_{kind.value}"


class GarminLinkMethod(StrEnum):
    """How a Garmin Connect account is linked: with its username and password, or with a personal API key.

    A stored token without a ``method`` is a username and password link.
    """

    PASSWORD = "password"
    PERSONAL_API_KEY = "personal_api_key"


class LinkFailure(StrEnum):
    """Why a Garmin Connect link attempt failed, for the client to word."""

    INVALID_CREDENTIALS = "invalid_credentials"
    INCORRECT_MFA = "incorrect_mfa"
    INVALID_API_KEY = "invalid_api_key"
    TOO_MANY_REQUESTS = "too_many_requests"
    INTERNAL = "internal"
