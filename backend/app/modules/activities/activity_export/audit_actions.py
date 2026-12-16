"""Audit actions written by the activity file downloads: an activity's data leaving the system.

Ids are stable forever: rows outlive the code. ``details`` carry enumerated values only.
"""

from typing import ClassVar

import jasil.audit as jasil_audit
from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

import modules.activities.activity_export.constants as activity_export_constants


class FileDownloadDetails(VersionedPayload):
    """Details of ``activities.file.download``.

    Attributes:
        file_format: The downloaded file's format.
        generated: Whether the file was written from the stored activity, as opposed to its retained original.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 1

    file_format: activity_export_constants.FileFormat
    generated: bool


FILE_DOWNLOAD = jasil_audit.AuditAction(
    id="activities.file.download",
    category=jasil_audit.Category.DATA_TRANSFER,
    severity=jasil_audit.Severity.LOW,
    description_key="audit.activities.file.download",
    description_default="A user downloaded an activity file",
    details_model=FileDownloadDetails,
)

#: Every action this package writes, registered by the composition root.
ACTIONS: tuple[jasil_audit.AuditAction, ...] = (FILE_DOWNLOAD,)
