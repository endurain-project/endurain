"""Domain constants for the profile import job."""

import uuid
from enum import StrEnum

import core.job_status as core_job_status

#: Domain-owned storage area holding an uploaded archive until the import job has read it.
IMPORT_STAGING_AREA = "profile_import_staging"

#: Seconds a client waits before polling a profile import, which validates, stages and writes an archive.
IMPORT_POLL_SECONDS = 5

#: The job name the import's realtime hints carry.
IMPORT_JOB = "profile_import"

#: How long an import's claim and state last. It must exceed the longest legitimate import, and
#: every recorded progress renews the claim, so only a dead worker's claim runs out.
IMPORT_STATE_TTL_SECONDS = 4 * 60 * 60

#: A staged archive older than this is no import's input any more, so the sweep removes it.
IMPORT_STAGED_MAX_AGE_SECONDS = 24 * 60 * 60

#: Who asked for the import, as recorded on the event.
IMPORT_SOURCE_API = "api:profile_import"

#: Uncompressed bytes at which a part of a split archive entry is closed and the next one starts. The record that
#: reaches it closes the part, so a part passes this by at most one record. An import holds one part at a time, and
#: the size leaves a single record tens of megabytes before a part passes the smallest per-entry limit it accepts.
ARCHIVE_PART_TARGET_BYTES = 16 * 1024 * 1024

#: Domain-owned storage area holding a finished export until the user has downloaded it.
EXPORT_STAGING_AREA = "profile_export_staging"

#: Seconds a client waits before polling a profile export, which builds an archive of the user's data.
EXPORT_POLL_SECONDS = 5

#: The job name the export's realtime hints carry.
EXPORT_JOB = "profile_export"

#: How long an export's claim and state last; the download is offered for this long.
EXPORT_STATE_TTL_SECONDS = 2 * 60 * 60

#: A staged export older than this is past its state, so the sweep removes it. It outlasts the state.
EXPORT_STAGED_MAX_AGE_SECONDS = 3 * 60 * 60

#: Who asked for the export, as recorded on the event.
EXPORT_SOURCE_API = "api:profile_export"


def export_staged_key(user_id: uuid.UUID) -> str:
    """Return the storage key of a user's staged export.

    One key per user: a new export replaces the last, and the claim allows one at a time.

    Args:
        user_id: The exporting user.

    Returns:
        The key within :data:`EXPORT_STAGING_AREA`.
    """
    return f"{user_id}.zip"


def import_staged_prefix(user_id: uuid.UUID) -> str:
    """Return the storage key prefix of the archives staged for a user's import.

    Args:
        user_id: The importing user.

    Returns:
        The prefix within :data:`IMPORT_STAGING_AREA`.
    """
    return f"{user_id}/"


class ImportStatus(StrEnum):
    """Where a profile import is.

    ``RUNNING`` is the database part, which is one transaction, so a worker that dies there has
    imported nothing. ``WRITING_FILES`` starts once those rows are committed; a client sees both as ``running``.
    """

    QUEUED = "queued"
    RUNNING = "running"
    WRITING_FILES = "writing_files"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    @property
    def job_state(self) -> core_job_status.JobState:
        """The state a client is told, which does not tell the two running phases apart."""
        if self is ImportStatus.WRITING_FILES:
            return core_job_status.JobState.RUNNING
        return core_job_status.JobState(self.value)


class ImportFailure(StrEnum):
    """Stable, sanitized reasons an import can fail.

    A closed set: the underlying exception text can carry file names and parser internals, so the
    client gets a code it can translate.
    """

    INVALID_FILE = "invalid_file"
    TOO_LARGE = "too_large"
    TOO_MANY_ACTIVITIES = "too_many_activities"
    TIMED_OUT = "timed_out"
    WRONG_ACCOUNT = "wrong_account"
    OLDER_VERSION = "older_version"
    NEWER_VERSION = "newer_version"
    FILES_INCOMPLETE = "files_incomplete"
    PROCESSING_FAILED = "processing_failed"


#: Where a profile export is.
ExportStatus = core_job_status.JobState


class ExportFailure(StrEnum):
    """Stable, sanitized reasons an export can fail.

    A closed set: the underlying exception text can carry internals, so the client gets a code it
    can translate.
    """

    TIMED_OUT = "timed_out"
    PROCESSING_FAILED = "processing_failed"


#: The archive entry naming the release that wrote the archive, as ``[{"release": "<major>.<minor>"}]``. An import
#: reads only an archive of its own release.
ARCHIVE_RELEASE_PATH = "data/archive.json"

#: Transfers run at once on the in-process pool: one, because an archive is held in memory.
TRANSFER_POOL_WORKERS = 1

#: Transfers the in-process pool holds, running and queued, before a new request is refused.
TRANSFER_POOL_MAX_PENDING = 3
