"""Domain event channel names owned by the COROS module."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

COROS_UNLINK_REQUESTED = "coros.unlink_requested"


class UnlinkRequestedPayload(VersionedPayload):
    """Validated payload for the ``coros.unlink_requested`` event.

    Attributes:
        user_id: The user whose COROS account to unlink.
        job_id: The job the unlink records its state against.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    job_id: uuid.UUID
