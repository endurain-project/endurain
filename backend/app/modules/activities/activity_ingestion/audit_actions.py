"""Audit actions written by the activity-ingestion package: bulk imports a user queues or undoes.

Ids are stable forever: rows outlive the code. ``details`` carry counts and enumerated values only, never a
file, folder or archive name.

A new bulk-import format adds a value to :class:`BulkImportFormatName`, and a new refusal adds one to
:class:`ImportRefusalReason`; each raises the ``SCHEMA_VERSION`` of the details that name it.
"""

from enum import StrEnum
from typing import ClassVar

import jasil.audit as jasil_audit
from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict


class BulkImportOrigin(StrEnum):
    """Where a bulk import reads its files from.

    Attributes:
        ARCHIVE: An archive the user uploaded.
        SERVER_DIRECTORY: The user's import folder on the server.
        SCHEDULED_SCAN: The same folder, found by the scheduled scan rather than asked for by the user.
    """

    ARCHIVE = "archive"
    SERVER_DIRECTORY = "server_directory"
    SCHEDULED_SCAN = "scheduled_scan"


class BulkImportFormatName(StrEnum):
    """The bulk-import formats a row names: the ``import_source`` a client selects.

    Attributes:
        GENERIC: Plain activity files.
        STRAVA: A Strava export.
        GARMIN: A Garmin export.
    """

    GENERIC = "generic"
    STRAVA = "strava"
    GARMIN = "garmin"


class ImportRefusalReason(StrEnum):
    """Why a bulk import request was refused.

    Attributes:
        ALREADY_RUNNING: The user already has an import running.
        NOT_ALLOWED: The account may not import in bulk.
        NO_IMPORTABLE_FILES: The archive or folder holds no file the import reads.
        MISSING_MANIFEST: The export lacks the file that lists its activities.
        EXPORT_IN_FOLDER: The export was zipped inside a folder instead of at the archive's top level.
        INVALID_ARCHIVE: The upload is not an archive the import accepts: not a ZIP, damaged or unsafe.
        TOO_LARGE: The archive is over a size or member cap.
    """

    ALREADY_RUNNING = "already_running"
    NOT_ALLOWED = "not_allowed"
    NO_IMPORTABLE_FILES = "no_importable_files"
    MISSING_MANIFEST = "missing_manifest"
    EXPORT_IN_FOLDER = "export_in_folder"
    INVALID_ARCHIVE = "invalid_archive"
    TOO_LARGE = "too_large"


class ImportRequestDetails(VersionedPayload):
    """Details of ``activities.import.request``.

    Attributes:
        source: Where the files come from.
        file_count: How many importable files the request found, or None when it is not known until the
            files are packed, or when the request was refused. A manifest's entries without a file are not counted:
            the job reads them, and ``activities.import.complete`` has the full total.
        format: The bulk-import format the request names; None on rows from before it was recorded, and when
            the format is not one of :class:`BulkImportFormatName`.
        reason: Why the request was refused; None on a request that was accepted.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 3

    source: BulkImportOrigin
    file_count: int | None
    format: BulkImportFormatName | None = None
    reason: ImportRefusalReason | None = None


class ImportCompleteDetails(VersionedPayload):
    """Details of ``activities.import.complete``.

    Attributes:
        format: The bulk-import format of the job; None when it is not one of :class:`BulkImportFormatName`.
        files_total: Importable files the job found, with the manifest's entries without a file.
        files_done: Files handled without error, those that added nothing included.
        files_skipped: Of ``files_done``, the files that added nothing because everything in them was stored.
        files_failed: Files that could not be imported.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 1

    format: BulkImportFormatName | None
    files_total: int
    files_done: int
    files_skipped: int
    files_failed: int


class ImportUndoDetails(VersionedPayload):
    """Details of ``activities.import.undo`` and ``activities.import.undo_complete``.

    Attributes:
        activities: Activities the import created: those left when the undo was asked for, or those it deleted.
        gear: The same for gear.
        components: The same for gear components.
        health_records: The same for steps, weight and sleep records.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 1

    activities: int
    gear: int
    components: int
    health_records: int


def format_name(import_source: str) -> BulkImportFormatName | None:
    """Return the enumerated name of a bulk-import format.

    Args:
        import_source: The job's ``import_source``.

    Returns:
        The name, or None when the format is not one an audit row lists.
    """
    try:
        return BulkImportFormatName(import_source)
    except ValueError:
        return None


IMPORT_REQUEST = jasil_audit.AuditAction(
    id="activities.import.request",
    category=jasil_audit.Category.DATA_TRANSFER,
    severity=jasil_audit.Severity.MEDIUM,
    description_key="audit.activities.import.request",
    description_default="A bulk activity import was requested",
    details_model=ImportRequestDetails,
)

IMPORT_COMPLETE = jasil_audit.AuditAction(
    id="activities.import.complete",
    category=jasil_audit.Category.DATA_TRANSFER,
    severity=jasil_audit.Severity.LOW,
    description_key="audit.activities.import.complete",
    description_default="A bulk activity import ended",
    details_model=ImportCompleteDetails,
)

IMPORT_UNDO = jasil_audit.AuditAction(
    id="activities.import.undo",
    category=jasil_audit.Category.DATA_TRANSFER,
    severity=jasil_audit.Severity.MEDIUM,
    description_key="audit.activities.import.undo",
    description_default="The undo of a bulk activity import was requested",
    details_model=ImportUndoDetails,
)

IMPORT_UNDO_COMPLETE = jasil_audit.AuditAction(
    id="activities.import.undo_complete",
    category=jasil_audit.Category.DATA_TRANSFER,
    severity=jasil_audit.Severity.MEDIUM,
    description_key="audit.activities.import.undo_complete",
    description_default="The undo of a bulk activity import ended",
    details_model=ImportUndoDetails,
)

#: Every action this package writes, registered by the composition root.
ACTIONS: tuple[jasil_audit.AuditAction, ...] = (IMPORT_REQUEST, IMPORT_COMPLETE, IMPORT_UNDO, IMPORT_UNDO_COMPLETE)
