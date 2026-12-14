"""Domain event channel names owned by health weight."""

import uuid
from datetime import date
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a user's weight record was created, changed or deleted, so what is derived from the weight on a day
# (estimated calories) follows.
HEALTH_WEIGHT_CHANGED = "health_weight.changed"


class WeightChangedPayload(VersionedPayload):
    """Validated payload for the ``health_weight.changed`` event.

    Attributes:
        user_id: The records' owner.
        dates: The dates whose record was created, changed or deleted; an edit that moved a record names both.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
    dates: list[date]
