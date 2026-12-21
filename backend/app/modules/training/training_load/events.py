"""Domain event channel names owned by the training load."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a user's training load settings were written or restored, so the stored daily loads they measure
# follow.
TRAINING_LOAD_SETTINGS_CHANGED = "training_load.settings_changed"


class SettingsChangedPayload(VersionedPayload):
    """Validated payload for the ``training_load.settings_changed`` event.

    Attributes:
        user_id: The owner of the settings.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
