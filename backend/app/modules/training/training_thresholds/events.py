"""Domain event channel names owned by training thresholds."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a user's entered threshold values changed (one was recorded, moved or deleted), so what is detected
# from the user's activities follows.
TRAINING_THRESHOLDS_ENTERED_CHANGED = "training_thresholds.entered_changed"


class EnteredThresholdsChangedPayload(VersionedPayload):
    """Validated payload for the ``training_thresholds.entered_changed`` event.

    Attributes:
        user_id: The owner of the entered values.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID


# Published when the values detected from a user's activities changed (one was inserted, updated or deleted), so the
# loads measured against them follow.
TRAINING_THRESHOLDS_DETECTED_CHANGED = "training_thresholds.detected_changed"


class DetectedThresholdsChangedPayload(VersionedPayload):
    """Validated payload for the ``training_thresholds.detected_changed`` event.

    Attributes:
        user_id: The owner of the detected values.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
