"""Domain constants for activity ingestion jobs."""

import uuid
from enum import StrEnum
from typing import Literal, Self

import core.job_status as core_job_status

#: Storage area holding the files a bulk import could not read, for the operator.
BULK_IMPORT_ERROR_STORAGE_AREA = "bulk_import_errors"


def bulk_import_error_root(user_id: uuid.UUID) -> str:
    """Return the storage path that holds one user's failed bulk-import files.

    ``StorageProvider.delete_prefix`` takes this path, not a prefix ending in ``/``: it removes the object at the path
    and every object under ``<path>/``, so another user's keys are never reached.

    Args:
        user_id: The user the failed files belong to.

    Returns:
        The path, ``"<user_id>"``.
    """
    return str(user_id)


def bulk_import_error_prefix(user_id: uuid.UUID) -> str:
    """Return the key prefix under which one user's failed bulk-import files are stored.

    Args:
        user_id: The user the failed files belong to.

    Returns:
        The prefix, ``"<user_id>/"``.
    """
    return f"{bulk_import_error_root(user_id)}/"


#: Seconds a scheduled fan-out waits for a free slot in the local pool before it fails a refresh. The pool
#: holds far fewer jobs than a large install has linked users, so the overflow waits for the jobs ahead to finish.
SCHEDULED_SLOT_WAIT_SECONDS = 300

#: The most uploads one user may have open (pending, processing or deferred) at once.
MAX_OPEN_UPLOADS_PER_USER = 10

#: The job kinds a client reads for an ingestion job, as ``GET /jobs/{job_id}`` names them.
JobKindName = Literal["activity_upload", "activity_refresh", "activity_bulk_import"]


class IngestionJobKind(StrEnum):
    """What kind of ingestion the job performs."""

    UPLOAD = "upload"
    REFRESH = "refresh"
    BULK_IMPORT = "bulk_import"

    @property
    def job_kind(self) -> JobKindName:
        """The kind a client reads: the stored kind under the ``activity_`` prefix."""
        return _JOB_KIND_NAMES[self]

    @classmethod
    def from_job_kind(cls, job_kind: str) -> Self:
        """Return the stored kind a client-facing job kind names.

        Args:
            job_kind: A client-facing kind such as ``activity_upload``.

        Returns:
            The stored kind.

        Raises:
            ValueError: When ``job_kind`` names no ingestion kind.
        """
        return cls(job_kind.removeprefix(_JOB_KIND_PREFIX))


_JOB_KIND_PREFIX = "activity_"

_JOB_KIND_NAMES: dict[IngestionJobKind, JobKindName] = {
    IngestionJobKind.UPLOAD: "activity_upload",
    IngestionJobKind.REFRESH: "activity_refresh",
    IngestionJobKind.BULK_IMPORT: "activity_bulk_import",
}


#: Seconds a client waits before polling a job of each kind: an upload parses in seconds, a refresh or an
#: archive import takes longer.
JOB_POLL_SECONDS: dict[IngestionJobKind, int] = {
    IngestionJobKind.UPLOAD: 2,
    IngestionJobKind.REFRESH: 5,
    IngestionJobKind.BULK_IMPORT: 5,
}


def job_poll_seconds(job_kind: str) -> int:
    """Return the seconds a client waits before the first poll of a job it reads under ``job_kind``.

    Args:
        job_kind: The client-facing kind of the job, such as ``activity_upload``.

    Returns:
        The wait in seconds.

    Raises:
        ValueError: When ``job_kind`` names no ingestion kind.
    """
    return JOB_POLL_SECONDS[IngestionJobKind.from_job_kind(job_kind)]


class IngestionJobStatus(StrEnum):
    """Lifecycle states an ingestion job's row records; a client reads them as a :class:`JobState`."""

    PENDING = "pending"
    PROCESSING = "processing"
    DEFERRED = "deferred"
    COMPLETED = "completed"
    FAILED = "failed"

    @property
    def job_state(self) -> core_job_status.JobState:
        """The state a client is told: a deferred refresh is queued again, and ``retry_after`` says when."""
        return _JOB_STATES[self]


_JOB_STATES = {
    IngestionJobStatus.PENDING: core_job_status.JobState.QUEUED,
    IngestionJobStatus.PROCESSING: core_job_status.JobState.RUNNING,
    IngestionJobStatus.DEFERRED: core_job_status.JobState.QUEUED,
    IngestionJobStatus.COMPLETED: core_job_status.JobState.SUCCEEDED,
    IngestionJobStatus.FAILED: core_job_status.JobState.FAILED,
}


def statuses_for_state(state: core_job_status.JobState) -> list[IngestionJobStatus]:
    """Return the stored statuses a client reads as a job state.

    Args:
        state: The state a client filters by.

    Returns:
        The stored statuses that map to it.
    """
    return [status for status, mapped in _JOB_STATES.items() if mapped == state]


#: The kind an undo of a bulk import reports to a client.
IMPORT_UNDO_JOB = "activity_bulk_import_undo"

#: Seconds a client waits before polling an undo again while it runs.
IMPORT_UNDO_POLL_SECONDS = 2

#: How long an undo's claim and state last without progress.
IMPORT_UNDO_STATE_TTL_SECONDS = 60 * 60

#: Activities an undo deletes per transaction, each of which holds the owner's matching lock.
IMPORT_UNDO_BATCH_SIZE = 200

#: The source recorded on the events of the activities an undo deletes.
IMPORT_UNDO_SOURCE = "job:bulk_import_undo"


class ImportItemKind(StrEnum):
    """What a bulk import's item is; the last three are the kinds of a health record."""

    ACTIVITY = "activity"
    GEAR = "gear"
    COMPONENT = "component"
    STEPS = "steps"
    WEIGHT = "weight"
    SLEEP = "sleep"


class ImportItemKeptReason(StrEnum):
    """Why undoing a bulk import leaves one of its items alone.

    Attributes:
        NOT_CREATED: The activity or health record was there before the import, which only added to it.
        MULTISPORT_LEG: The activity became a leg of a multisport activity.
        LATER_IMPORT: A later bulk import added to the activity or health record.
        OTHER_SOURCE: The activity also came from somewhere else, such as a provider's sync or an upload, or a sync
            changed the health record since.
        GEAR_IN_USE: An activity that stays carries the gear.
        GEAR_HAS_OTHER_COMPONENTS: The gear holds a component the import did not create.
        GEAR_KEPT: The component is on a gear of the import that stays.
    """

    NOT_CREATED = "not_created"
    MULTISPORT_LEG = "multisport_leg"
    LATER_IMPORT = "later_import"
    OTHER_SOURCE = "other_source"
    GEAR_IN_USE = "gear_in_use"
    GEAR_HAS_OTHER_COMPONENTS = "gear_has_other_components"
    GEAR_KEPT = "gear_kept"


class ImportItemOutcome(StrEnum):
    """What a bulk import did to an activity, a gear, a gear component or a health record it recorded as an item.

    Attributes:
        CREATED: The import created it, and undoing the import deletes it.
        ATTACHED: The owner had the activity or health record; the import only added a source to the activity, or the
            values the record lacked.
        REPLACED: The owner had the activity; the import recomputed it from a better recording.
        REGROUPED: The import stored a multisport activity around activities the owner had, which became its legs.
    """

    CREATED = "created"
    ATTACHED = "attached"
    REPLACED = "replaced"
    REGROUPED = "regrouped"


class IngestionJobErrorCode(StrEnum):
    """Stable, sanitized reasons an ingestion job can fail.

    Deliberately a closed set. The underlying exception text can carry
    filesystem paths, parser internals and provider tokens, so the client is
    given a code it can translate instead of a message the server happened to
    produce.
    """

    UNSUPPORTED_FORMAT = "unsupported_format"
    INVALID_FILE = "invalid_file"
    MISSING_MANIFEST = "missing_manifest"
    UNKNOWN_EXPORT_LAYOUT = "unknown_export_layout"
    INVALID_GEAR_FILE = "invalid_gear_file"
    NO_ACTIVITIES_FOUND = "no_activities_found"
    PROCESSING_FAILED = "processing_failed"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    TOO_MANY_REQUESTS = "too_many_requests"


class FailedFileReason(StrEnum):
    """Why a bulk import could not import one file, or one activity its export lists without a file.

    A closed set, for the reason :class:`IngestionJobErrorCode` is one, and in its words where they mean the same.

    Attributes:
        UNSUPPORTED_FORMAT: The file is of a type Endurain does not read.
        INVALID_FILE: The file is damaged, or it or the activity has values that are not valid.
        NO_ACTIVITIES_FOUND: The file can be read but holds no recorded activity.
        PROCESSING_FAILED: Anything else; the server's log says what.
    """

    UNSUPPORTED_FORMAT = "unsupported_format"
    INVALID_FILE = "invalid_file"
    NO_ACTIVITIES_FOUND = "no_activities_found"
    PROCESSING_FAILED = "processing_failed"


class RestoreOutcome(StrEnum):
    """What restoring an activity's original file, fetched again from where it came from, did.

    Attributes:
        RESTORED: The file is retained again: its lost blob was written back, or the activity (a group of legs stored
            on their own before groups regrouped under a new multisport activity) took it and was recomputed from it.
        PRESENT: The activity still has its file; nothing was written.
        NO_MATCH: The file cannot be read or holds no session that starts where the activity does; nothing was kept.
        CHANGED: The activity is gone, is a leg (its file is its multisport activity's), or changed while the file was
            read; nothing was kept.
    """

    RESTORED = "restored"
    PRESENT = "present"
    NO_MATCH = "no_match"
    CHANGED = "changed"
