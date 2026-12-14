"""Domain event channel names owned by users."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published once per accepted account deletion when durable jobs are enabled; a durable subscriber
# runs it on a worker. Durable-delivery only: without durable jobs the deletion runs on the module's
# in-process pool, so no best-effort bus subscriber exists for it.
USERS_DELETION_REQUESTED = "users.deletion_requested"
# Published once per other active administrator when an administrator gives a user administrator access, so each is
# told.
USERS_ADMIN_PROMOTED = "users.admin_promoted"
# Published when a user's birthdate or gender changed, so what is derived from them (estimated calories) follows.
USERS_BODY_PROFILE_CHANGED = "users.body_profile_changed"


class DeletionRequestedPayload(VersionedPayload):
    """Validated payload for the ``users.deletion_requested`` event.

    Attributes:
        user_id: The user whose account and data are erased.
        job_id: The job the erasure records its state against.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID


class AdminPromotedPayload(VersionedPayload):
    """Validated payload for the ``users.admin_promoted`` event.

    Attributes:
        user_id: The user who was given administrator access.
        admin_user_id: The administrator who is told.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    admin_user_id: uuid.UUID


class BodyProfileChangedPayload(VersionedPayload):
    """Validated payload for the ``users.body_profile_changed`` event.

    Attributes:
        user_id: The user whose birthdate or gender changed.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
