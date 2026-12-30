"""Domain event channel names owned by health sleep."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a user's sleep record was created, changed or deleted, so what is derived from the nights (the
# resting heart rate a training load is measured against) follows.
HEALTH_SLEEP_CHANGED = "health_sleep.changed"


class SleepChangedPayload(VersionedPayload):
    """Validated payload for the ``health_sleep.changed`` event.

    Attributes:
        user_id: The records' owner.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
