"""Publish the activity-ingestion domain events through the platform publish facade.

Each function knows its channel and correlation metadata and delegates envelope
assembly and the transactional outbox to :mod:`jasil.publisher`. The work
channels are durable-delivery only: the event **is** the work, so each is
published with the caller's commit and a staging failure propagates rather than
being swallowed. ``activity.range_refresh_finished`` and
``activity.bulk_import_finished`` report a fact, so they also travel on the bus
when durable jobs are off.
"""

import uuid
from collections.abc import Callable, Sequence

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.events as activity_ingestion_events


def publish_file_uploaded(job_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, commit: Callable[[], None]) -> None:
    """Publish ``activity.file_uploaded`` so a durable worker imports the staged upload.

    Staged in the transactional outbox on ``db`` and committed with the job row,
    then relayed into a retryable ``processing_jobs`` row.

    Args:
        job_id: The ``activity_ingestion_jobs`` row to process.
        user_id: The uploading user's ID.
        db: The session the job row was created on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = activity_ingestion_events.UploadedFilePayload(job_id=job_id)
    platform_publisher.publish_committing(
        activity_ingestion_events.ACTIVITY_FILE_UPLOADED,
        payload.model_dump(mode="json"),
        source="api:upload",
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_refresh_requested(
    job_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, commit: Callable[[], None]
) -> None:
    """Publish ``activity.refresh_requested`` so a durable worker syncs the providers.

    Args:
        job_id: The ``activity_ingestion_jobs`` row to process.
        user_id: The requesting user's ID.
        db: The session the job row was created on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = activity_ingestion_events.RefreshRequestedPayload(job_id=job_id)
    platform_publisher.publish_committing(
        activity_ingestion_events.ACTIVITY_REFRESH_REQUESTED,
        payload.model_dump(mode="json"),
        source="api:refresh",
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_refresh_requests(
    jobs: list[tuple[uuid.UUID, uuid.UUID]],
    db: Session,
    *,
    commit: Callable[[], None],
) -> None:
    """Publish one ``activity.refresh_requested`` per refresh job in one transaction.

    Used by the scheduled fan-out, which creates a job per linked user: the whole
    batch is staged in the caller's transaction and committed once, instead of a
    commit per user.

    Args:
        jobs: ``(job id, owning user id)`` per refresh job.
        db: The session the job rows were created on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    owner_of = {str(job_id): user_id for job_id, user_id in jobs}
    platform_publisher.publish_many_committing(
        activity_ingestion_events.ACTIVITY_REFRESH_REQUESTED,
        [
            activity_ingestion_events.RefreshRequestedPayload(job_id=job_id).model_dump(mode="json")
            for job_id, _ in jobs
        ],
        source="scheduler:provider_refresh",
        metadata_for=lambda payload: {core_event_metadata.META_USER_ID: str(owner_of[payload["job_id"]])},
        db=db,
        commit=commit,
        schema_version=activity_ingestion_events.RefreshRequestedPayload.SCHEMA_VERSION,
    )


def publish_bulk_import_continue(
    job_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, commit: Callable[[], None]
) -> None:
    """Publish ``activity.bulk_import_continue`` so a worker runs the next batch.

    Staged in the transactional outbox on ``db`` and committed with whatever the
    caller staged — the archive record when an import is accepted, the resume
    point when a batch ends — so a crash cannot leave progress without its
    continuation, or a continuation without its progress.

    Args:
        job_id: The ``activity_ingestion_jobs`` row to continue.
        user_id: The importing user's ID.
        db: The session the job row was staged on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payload = activity_ingestion_events.BulkImportContinuePayload(job_id=job_id)
    platform_publisher.publish_committing(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_CONTINUE,
        payload.model_dump(mode="json"),
        source="api:bulk_import",
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_bulk_import_undo_requested(
    payload: activity_ingestion_events.BulkImportUndoRequestedPayload, db: Session, *, commit: Callable[[], None]
) -> None:
    """Publish ``activity.bulk_import_undo_requested`` so a durable worker undoes a bulk import.

    Args:
        payload: The import to undo, its owner and the undo's job.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    platform_publisher.publish_committing(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_UNDO_REQUESTED,
        payload.model_dump(mode="json"),
        source="api:bulk_import_undo",
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(payload.user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_range_refresh_finished(
    ends: Sequence[activity_ingestion_contracts.RangeRefreshEnd], db: Session, *, commit: Callable[[], None]
) -> None:
    """Publish one ``activity.range_refresh_finished`` per date-range refresh that ended, and commit.

    Staged in the transactional outbox on ``db`` and committed with the terminal write of each job row, so a job
    never ends without its event or the event without its job. Without durable jobs the commit runs first and
    the events are dispatched on the bus after it. With no ends it only commits.

    Args:
        ends: How each refresh ended, read from its job row after the terminal write.
        db: The session the job rows were written on.
        commit: Zero-arg commit callable that ends the caller's transaction.
    """
    payloads = [
        activity_ingestion_events.RangeRefreshFinishedPayload(
            user_id=end.user_id,
            job_id=end.job_id,
            provider=end.provider,
            start_date=end.start_date,
            end_date=end.end_date,
            outcome="succeeded" if end.succeeded else "failed",
            error_code=end.error_code,
        ).model_dump(mode="json")
        for end in ends
    ]
    platform_publisher.publish_many_committing(
        activity_ingestion_events.ACTIVITY_RANGE_REFRESH_FINISHED,
        payloads,
        source="job:range_refresh",
        metadata_for=lambda payload: {core_event_metadata.META_USER_ID: payload["user_id"]},
        db=db,
        commit=commit,
        schema_version=activity_ingestion_events.RangeRefreshFinishedPayload.SCHEMA_VERSION,
    )


def publish_bulk_import_finished(payload: activity_ingestion_events.BulkImportFinishedPayload, db: Session) -> None:
    """Stage ``activity.bulk_import_finished`` in the transaction that ends the import.

    Args:
        payload: Whose import ended and what it did.
        db: The session holding the job's terminal write; the event is published when it commits.
    """
    platform_publisher.publish_on_commit(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        payload.model_dump(mode="json"),
        source="job:bulk_import",
        metadata={core_event_metadata.META_USER_ID: str(payload.user_id)},
        db=db,
        schema_version=payload.SCHEMA_VERSION,
    )
