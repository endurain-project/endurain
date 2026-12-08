"""Audit actions written by the activity-social package: an owner or an administrator removing another user's comment.

Ids are stable forever: rows outlive the code. ``details`` carry ids only, never a comment body or a name.
"""

import uuid
from typing import ClassVar

import jasil.audit as jasil_audit
from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict


class CommentModerateDetails(VersionedPayload):
    """Details of ``activities.comment.moderate`` and ``activities.comment.admin_remove``.

    Attributes:
        activity_id: The activity the comment was on.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 1

    activity_id: uuid.UUID


COMMENT_MODERATE = jasil_audit.AuditAction(
    id="activities.comment.moderate",
    category=jasil_audit.Category.DATA_CHANGE,
    severity=jasil_audit.Severity.LOW,
    description_key="audit.activities.comment.moderate",
    description_default="An activity owner deleted another user's comment",
    details_model=CommentModerateDetails,
)

COMMENT_ADMIN_REMOVE = jasil_audit.AuditAction(
    id="activities.comment.admin_remove",
    category=jasil_audit.Category.ADMIN,
    severity=jasil_audit.Severity.MEDIUM,
    description_key="audit.activities.comment.admin_remove",
    description_default="An administrator deleted a user's comment",
    details_model=CommentModerateDetails,
)

#: Every action this package writes, registered by the composition root.
ACTIONS: tuple[jasil_audit.AuditAction, ...] = (COMMENT_MODERATE, COMMENT_ADMIN_REMOVE)
