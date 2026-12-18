"""Pydantic schemas for the activity ingestion job surface."""

import uuid
from datetime import datetime

from pydantic import Field

import core.job_status as core_job_status
import modules.activities.activity_ingestion.constants as activity_ingestion_constants


class ActivityIngestionJobRead(core_job_status.JobStatus):
    """An accepted ingestion request and the current state of its import.

    One shape for all kinds, so a client has a single thing to poll: an upload, a
    bulk-import file and a provider refresh differ in how the activities are
    obtained, not in what the caller needs to know about progress.

    Attributes:
        id: Job identifier, returned by the route that accepted the request.
        kind: Whether this job imports an upload, imports one dropped
            bulk-import file, or syncs from providers.
        filename: Original client filename; only set for uploads and
            bulk-import files.
        import_source: For a bulk import, the archive format it reads.
        files_total: For a bulk import, importable files in its archive.
        files_done: For a bulk import, files imported so far.
        files_failed: For a bulk import, files that could not be imported. A
            finished import with failures still ends ``succeeded``.
        provider: The one provider a refresh syncs; ``None`` when it syncs every
            linked provider.
        window_start: Start of the range a date-range refresh syncs; ``None`` for a refresh of the last day and
            for any other kind.
        window_end: End of that range; ``None`` under the same conditions.
        status: Current lifecycle state. A refresh waiting for a provider's rate limit to clear is ``queued``
            with ``retry_after`` set.
        retry_after: When a deferred refresh runs again.
        error_code: Sanitized failure reason when ``status`` is ``failed``; ``too_many_requests`` when a refresh kept
            meeting a provider's rate limit without progress and was given up.
        activity_ids: Ids created by the import once it completes.
        created_at: When the request was accepted.
        updated_at: When the job last changed state.
        finished_at: When the job reached a terminal state.
    """

    id: uuid.UUID
    kind: activity_ingestion_constants.JobKindName
    filename: str | None = None
    import_source: str | None = None
    files_total: int | None = None
    files_done: int | None = None
    files_failed: int | None = None
    provider: str | None = None
    window_start: datetime | None = Field(
        default=None, description="The range a refresh syncs; null for a refresh of the last day"
    )
    window_end: datetime | None = Field(
        default=None, description="The range a refresh syncs; null for a refresh of the last day"
    )
    error_code: activity_ingestion_constants.IngestionJobErrorCode | None = None
    retry_after: datetime | None = None
    activity_ids: list[uuid.UUID] = Field(default=[])
    created_at: datetime
    updated_at: datetime
