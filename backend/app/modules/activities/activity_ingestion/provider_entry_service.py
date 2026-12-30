"""Entry point for provider syncs: store one downloaded activity file.

Garmin Connect downloads a file per activity and hands it here. A file the pipeline
refuses (a :class:`~core.exceptions.DomainError`) is logged and reported as ``None``
so the sync moves on to the next activity. Any other failure, such as a database or
storage outage or a parse that could not run (a
:class:`~core.exceptions.ServiceUnavailableError`), propagates to the provider's window,
which records it, finishes the window and re-raises it so the refresh job is retried. Bulk imports do not come through
here: they work a staged archive in batches (:mod:`bulk_import_service`) and count their own failures.
"""

import uuid
from pathlib import Path

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.pipeline_service as activity_ingestion_pipeline_service

logger = core_logger.get_logger(__name__)


def store_activity_file(
    token_user_id: uuid.UUID,
    file_path: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
    db: Session,
    *,
    source: activity_ingestion_contracts.IngestionSource,
) -> list[activity_schema.ActivityRead] | None:
    """Validate an on-disk activity file and persist it, returning ``None`` when the file is refused.

    Supports .gpx, .tcx, .fit, and .gz files. Must be called from a worker thread
    with no running event loop, because file validation runs a private event loop
    internally.

    Args:
        token_user_id: ID of the user the activity belongs to.
        file_path: Absolute path to the activity file to parse.
        storage: The blob-storage provider the source file is retained in.
        isolation: The isolation provider the file is parsed on.
        db: SQLAlchemy database session.
        source: Where the file came from, and any source-specific metadata.

    Returns:
        List of created activity schema objects, or None if the file was refused
        as unparseable or invalid.

    Raises:
        ServiceUnavailableError: When the parse could not run, or the file's staged row was released before the
            activity referenced it (``StagedFileReleasedError``); neither says anything of the file, so the
            provider's window retries it.
        Exception: Any failure that is not a refusal of the file (a database or
            storage outage, a bug).
    """
    try:
        stored = activity_ingestion_pipeline_service.validate_prepare_and_store_file(
            token_user_id,
            file_path,
            db,
            source=source,
            storage=storage,
            isolation=isolation,
        )
        return stored.activities if stored is not None else None
    except core_exceptions.ServiceUnavailableError:
        raise
    except core_exceptions.DomainError as err:
        # The refusal is swallowed, so the session is rolled back here to stay usable.
        db.rollback()
        logger.error(
            "Error in store_activity_file",
            exc_info=err,
            extra=core_logger.context(file=Path(file_path).name, user_id=token_user_id),
        )
        return None
