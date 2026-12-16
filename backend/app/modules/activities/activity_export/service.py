"""Application logic for the activity file downloads.

Owner only: anyone else gets 404, as for an activity that does not exist, even for an activity they may see, since a
file carries every stored value whatever the activity hides from others. Each download is audited as data leaving
the system. The database reads end before storage is read or the file is written, so no pooled connection waits on
either.
"""

import contextlib
import tempfile
import uuid
from collections.abc import Iterator
from typing import IO

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_export.audit_actions as activity_export_audit_actions
import modules.activities.activity_export.constants as activity_export_constants
import modules.activities.activity_file_import.constants as activity_file_import_constants
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_streams.integration_service as activity_streams_integration

logger = core_logger.get_logger(__name__)

#: How much of a written file one streamed chunk holds.
_STREAM_CHUNK_BYTES = 64 * 1024


def _owned_activity(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return an activity the requester owns, unmasked.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity.

    Raises:
        NotFoundError: When the activity does not exist or another user owns it.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id != requester_user_id:
        raise core_exceptions.NotFoundError("Activity not found")
    return activity


def _record_download(
    activity: activity_schema.ActivityRead, file_format: activity_export_constants.FileFormat, *, generated: bool
) -> None:
    """Record an activity file download in the audit trail; no transaction spans the download.

    Args:
        activity: The downloaded activity.
        file_format: The file's format.
        generated: Whether the file was written from the stored activity.
    """
    jasil_audit.record_detached(
        activity_export_audit_actions.FILE_DOWNLOAD,
        outcome=jasil_audit.Outcome.SUCCESS,
        target_type="activity",
        target_id=str(activity.id),
        target_owner_id=str(activity.user_id),
        details=activity_export_audit_actions.FileDownloadDetails(file_format=file_format, generated=generated),
    )


def read_original_file(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> tuple[activity_export_constants.FileFormat, bytes]:
    """Read the retained original file of the requester's activity.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The file's format and its bytes.

    Raises:
        NotFoundError: When the activity does not exist, another user owns it, or it has no retained file.
        OriginalFileMissingError: When its file is recorded but the bytes are gone from storage.
    """
    activity = _owned_activity(activity_id, requester_user_id, db)
    ref = activity_file_storage_integration.get_activity_file_ref(activity.id, db)
    # The lookup reads hold a pooled connection until the transaction ends; reading the blob can be slow on object
    # storage.
    db.commit()
    stored = activity_file_storage_integration.read_file(activity.id, ref, storage)
    if stored is None and ref is not None:
        raise core_exceptions.OriginalFileMissingError()
    if stored is None:
        raise core_exceptions.NotFoundError("The activity has no original file")
    extension, data = stored
    file_format = activity_export_constants.FileFormat(extension.removeprefix("."))
    _record_download(activity, file_format, generated=False)
    logger.info(
        "Activity original file downloaded", extra=core_logger.context(activity_id=activity.id, file_format=file_format)
    )
    return file_format, data


def _stored_sessions(
    activity: activity_schema.ActivityRead, db: Session
) -> list[activity_file_import_contracts.StoredSession]:
    """Read the sessions an activity is written as: its legs when it is a multisport activity, else itself.

    Args:
        activity: The activity, unmasked.
        db: Database session.

    Returns:
        Each session's activity with its samples and laps, in time order.
    """
    leg_ids = activity_integration.get_leg_ids_by_parent([activity.id], db).get(activity.id, [])
    legs = [leg for leg_id in leg_ids if (leg := activity_integration.get_activity(leg_id, db)) is not None]
    return [
        activity_file_import_contracts.StoredSession(
            activity=session,
            samples=activity_streams_integration.get_samples(session, db),
            laps=activity_laps_integration.list_laps(session.id, db),
        )
        for session in legs or [activity]
    ]


def _chunks(source: IO[bytes]) -> Iterator[bytes]:
    """Read a written file chunk by chunk, closing it at the end.

    Args:
        source: The file, positioned at its start.

    Yields:
        The file's bytes, a chunk at a time.
    """
    with source:
        while chunk := source.read(_STREAM_CHUNK_BYTES):
            yield chunk


def export_activity(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    export_format: activity_file_import_constants.ExportFormat,
    db: Session,
) -> tuple[Iterator[bytes], int]:
    """Write the requester's activity as a file.

    The file is written to a temporary file first, so a refusal is answered before any byte is sent, and a long
    activity is never held whole in memory.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        export_format: The file format.
        db: Database session.

    Returns:
        The file, chunk by chunk, and its size in bytes.

    Raises:
        NotFoundError: When the activity does not exist or another user owns it.
        InvalidInputError: When the format is GPX and the activity has no position to write.
    """
    activity = _owned_activity(activity_id, requester_user_id, db)
    sessions = _stored_sessions(activity, db)
    # Writing a long activity takes a while; the reads are done, so their pooled connection goes back first.
    db.commit()
    with contextlib.ExitStack() as on_failure:
        target = on_failure.enter_context(tempfile.TemporaryFile())
        activity_file_import_integration.encode_stored_activity(export_format, activity, sessions, target)
        size = target.tell()
        target.seek(0)
        # Written: the stream closes the file once it is sent.
        on_failure.pop_all()
    _record_download(activity, activity_export_constants.FileFormat(export_format), generated=True)
    logger.info(
        "Activity written as a file for download",
        extra=core_logger.context(activity_id=activity.id, file_format=export_format.value, size_bytes=size),
    )
    return _chunks(target), size
