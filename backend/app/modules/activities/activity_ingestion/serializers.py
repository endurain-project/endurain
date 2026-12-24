"""ORM↔schema transformation for activity ingestion jobs.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import uuid
from collections.abc import Iterable, Mapping

import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.models as activity_ingestion_models
import modules.activities.activity_ingestion.schema as activity_ingestion_schema


def to_failed_files(stored: Iterable[Mapping[str, str | None]]) -> list[activity_ingestion_contracts.FailedFile]:
    """Convert the failed files a job row holds.

    Args:
        stored: The row's ``failed_files``.

    Returns:
        The failed files, in the same order.
    """
    return [
        activity_ingestion_contracts.FailedFile(
            name=entry["name"] or "",
            reason=activity_ingestion_constants.FailedFileReason(entry["reason"]) if entry["reason"] else None,
        )
        for entry in stored
    ]


def to_read_schema(
    orm_job: activity_ingestion_models.ActivityIngestionJob,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Convert an ORM ``ActivityIngestionJob`` row to its read schema.

    Args:
        orm_job: The ORM model instance.

    Returns:
        The job's read schema.
    """
    return activity_ingestion_schema.ActivityIngestionJobRead(
        id=orm_job.id,
        kind=activity_ingestion_constants.IngestionJobKind(orm_job.kind).job_kind,
        filename=orm_job.filename,
        import_source=orm_job.import_source,
        files_total=orm_job.files_total,
        files_done=orm_job.files_done,
        files_failed=orm_job.files_failed,
        files_skipped=orm_job.files_skipped,
        rows_unmatched=orm_job.rows_unmatched,
        files_left_out=orm_job.files_left_out,
        gear_created=orm_job.gear_created,
        gear_skipped=orm_job.gear_skipped,
        components_created=orm_job.components_created,
        components_skipped=orm_job.components_skipped,
        health_records=(
            None
            if orm_job.health_records is None
            else [
                activity_ingestion_schema.ImportedHealthRead.model_validate(imported)
                for imported in orm_job.health_records
            ]
        ),
        failed_files=(
            None
            if orm_job.failed_files is None
            else [
                activity_ingestion_schema.FailedFileRead(name=failed.name, reason=failed.reason)
                for failed in to_failed_files(orm_job.failed_files)
            ]
        ),
        provider=orm_job.provider,
        window_start=orm_job.window_start,
        window_end=orm_job.window_end,
        status=activity_ingestion_constants.IngestionJobStatus(orm_job.status).job_state,
        error_code=(
            activity_ingestion_constants.IngestionJobErrorCode(orm_job.error_code) if orm_job.error_code else None
        ),
        activity_ids=[uuid.UUID(activity_id) for activity_id in orm_job.activity_ids or []],
        created_at=orm_job.created_at,
        updated_at=orm_job.updated_at,
        finished_at=orm_job.completed_at,
        retry_after=orm_job.retry_after,
    )
