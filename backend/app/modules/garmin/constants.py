"""Garmin Connect constants and closed vocabularies."""

from enum import StrEnum

import core.job_status as core_job_status

PROVIDER_NAME = "garminconnect"

#: The name the Garmin export layout registers under with bulk import.
BULK_IMPORT_FORMAT_NAME = "garmin"

#: How the members of a Garmin export that list its activities end; the export splits the list over numbered parts.
BULK_IMPORT_SUMMARY_SUFFIX = "_summarizedActivities.json"

#: The directory under ``FILES_DIR`` each user's Garmin export is dropped in, one subdirectory per user.
BULK_IMPORT_DIR_NAME = "garmin_import"

#: Seconds an activity file's start may differ from its summary entry's start and still be that entry.
BULK_IMPORT_START_TOLERANCE_SECONDS = 60

#: The key of Garmin Connect's section of a profile archive, which holds the gear sync setting as ``data/<key>.json``.
PROFILE_ARCHIVE_KEY = "garmin_integration"

#: The profile archive entry that held every provider's settings before each provider had its own section.
LEGACY_PROFILE_ARCHIVE_ENTRY = "data/user_integrations.json"

#: The field of :data:`LEGACY_PROFILE_ARCHIVE_ENTRY` that holds Garmin Connect's gear sync setting.
LEGACY_PROFILE_SYNC_GEAR_FIELD = "garminconnect_sync_gear"

#: The job kind of a link attempt.
LINK_JOB = "garmin_link"

#: Seconds a client waits before polling a Garmin Connect link attempt (a login takes a few seconds).
LINK_POLL_SECONDS = 2

#: Seconds a client waits before polling a Garmin Connect gear, health or activity file sync.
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

# How long the scheduled pull waits for a pool slot before it stops: it runs on the scheduler
# thread, so it can wait for the pool to drain where a request is refused at once.
SCHEDULED_SLOT_WAIT_SECONDS = 600

# Event sources recorded on a queued sync, by who asked for it.
SYNC_SOURCE_API = "api:garmin_sync"
SYNC_SOURCE_SCHEDULER = "scheduler:garmin_health_sync"

# Longest health range one request may ask for: each day is a Garmin round trip.
MAX_HEALTH_RANGE_DAYS = 31


class SyncKind(StrEnum):
    """What a queued Garmin Connect sync pulls: the gear, a range of health data, or one activity's original file."""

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


class LinkFailure(StrEnum):
    """Why a Garmin Connect link attempt failed, for the client to word."""

    INVALID_CREDENTIALS = "invalid_credentials"
    INCORRECT_MFA = "incorrect_mfa"
    TOO_MANY_REQUESTS = "too_many_requests"
    INTERNAL = "internal"
