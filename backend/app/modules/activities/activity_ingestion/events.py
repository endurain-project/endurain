"""Domain event channel names owned by the activity-ingestion sub-domain."""

import uuid
from datetime import date
from typing import ClassVar, Literal

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a bulk import has a batch of its archive left to work through:
# once when the import is accepted, and again at the end of each batch that left
# files over, so every batch is a short job that goes to the back of the queue
# instead of one import holding a worker. Durable-delivery only — without durable
# jobs the import loops in the in-process pool, so no best-effort bus subscriber
# exists for it.
ACTIVITY_BULK_IMPORT_CONTINUE = "activity.bulk_import_continue"


class BulkImportContinuePayload(VersionedPayload):
    """Validated payload for the ``activity.bulk_import_continue`` event.

    Attributes:
        job_id: The ``activity_ingestion_jobs`` row to work the next batch of. The
            owner, archive and resume point are read from the row, never from the
            event.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    job_id: uuid.UUID


# Published when a bulk import ends, succeeded or failed, in the transaction that records its outcome: on the durable
# profile through the outbox, otherwise on the bus after the commit. The user is notified of every end. The modules
# that derive data from activities answer the end of an import that added something with their own reconciliation net,
# so what its burst of events lost does not wait for the scheduled pass.
ACTIVITY_BULK_IMPORT_FINISHED = "activity.bulk_import_finished"


class BulkImportFinishedPayload(VersionedPayload):
    """Validated payload for the ``activity.bulk_import_finished`` event.

    It carries what happened, because a subscriber reports it to the user and the job row may be pruned before it runs.

    Attributes:
        user_id: The user who imported.
        job_id: The ``activity_ingestion_jobs`` row that ended.
        import_source: The name of the format the files were read as.
        outcome: Whether the import ran to its end or failed as a whole.
        error_code: The job's sanitized failure reason; ``None`` when it succeeded.
        files_imported: Files that added something; ``0`` leaves no derived work behind.
        files_skipped: Files that were handled and added nothing.
        files_failed: Files that could not be imported.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
    import_source: str
    outcome: Literal["succeeded", "failed"]
    error_code: str | None = None
    files_imported: int
    files_skipped: int
    files_failed: int


# Published once per accepted undo of a bulk import when durable jobs are enabled; a durable subscriber deletes what
# the import created. Durable-delivery only: without durable jobs the undo runs in the in-process pool.
ACTIVITY_BULK_IMPORT_UNDO_REQUESTED = "activity.bulk_import_undo_requested"


class BulkImportUndoRequestedPayload(VersionedPayload):
    """Validated payload for the ``activity.bulk_import_undo_requested`` event.

    Attributes:
        user_id: The import's owner.
        import_id: The ``activity_ingestion_jobs`` row of the bulk import to undo.
        job_id: The job the undo records its state against.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    import_id: uuid.UUID
    job_id: uuid.UUID


# Published once per accepted upload when durable jobs are enabled; a durable
# subscriber parses the staged file as an independent, retryable job. Like the
# bulk-import channel this is durable-delivery only — the route falls back to
# the background threadpool when JOBS_ENABLED is off, so no best-effort bus
# subscriber exists for it.
ACTIVITY_FILE_UPLOADED = "activity.file_uploaded"


class UploadedFilePayload(VersionedPayload):
    """Validated payload for the ``activity.file_uploaded`` event.

    Carries only the upload job id: the staged path and owner are columns on the
    job row, so the worker reads them under the same ownership check the HTTP
    surface uses and a tampered payload cannot redirect the parse at a file the
    uploader does not own.

    Attributes:
        job_id: The ``activity_ingestion_jobs`` row to process.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    job_id: uuid.UUID


# Published once per accepted provider refresh when durable jobs are enabled; a
# durable subscriber pulls the linked providers. Durable-delivery only, for the
# same reason as the channels above: the route falls back to the background
# threadpool when JOBS_ENABLED is off, so no best-effort bus subscriber exists.
ACTIVITY_REFRESH_REQUESTED = "activity.refresh_requested"


class RefreshRequestedPayload(VersionedPayload):
    """Validated payload for the ``activity.refresh_requested`` event.

    Carries only the job id, for the same reason as
    :class:`UploadedFilePayload`: the owner is a column on the job row, so a
    tampered payload cannot make the worker sync somebody else's providers.

    Attributes:
        job_id: The ``activity_ingestion_jobs`` row to process.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    job_id: uuid.UUID


# Published once when a date-range provider refresh ends, in the transaction that records its outcome: on the
# durable profile through the outbox, otherwise on the bus after the commit. Never for a refresh of the default
# window, an upload or a bulk import. Subscribers react to a fact, so it travels on both profiles.
ACTIVITY_RANGE_REFRESH_FINISHED = "activity.range_refresh_finished"


class RangeRefreshFinishedPayload(VersionedPayload):
    """Validated payload for the ``activity.range_refresh_finished`` event.

    Unlike the work channels above it carries what happened, because a subscriber reports it to the user and the
    job row may be pruned before it runs.

    Attributes:
        user_id: The user who asked for the refresh.
        job_id: The ``activity_ingestion_jobs`` row that ended.
        provider: The provider that was synced.
        start_date: First day of the range the user asked for.
        end_date: Last day of that range, inclusive.
        outcome: Whether the refresh succeeded or failed.
        error_code: The job's sanitized failure reason; ``None`` when it succeeded.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
    provider: str
    start_date: date
    end_date: date
    outcome: Literal["succeeded", "failed"]
    error_code: str | None = None
