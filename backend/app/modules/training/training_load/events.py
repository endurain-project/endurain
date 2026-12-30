"""Domain event channel names owned by the training load."""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published when a user's training load settings were written or restored, so the stored daily loads they measure
# follow.
TRAINING_LOAD_SETTINGS_CHANGED = "training_load.settings_changed"

# Published when the training efforts a bulk import may have lost have been settled, so what is derived from the
# efforts is derived again with them.
TRAINING_LOAD_EFFORTS_CAUGHT_UP = "training_load.efforts_caught_up"


class EffortsCaughtUpPayload(VersionedPayload):
    """Validated payload for the ``training_load.efforts_caught_up`` event.

    The event names no activity and no user: its readers run their own reconciliation net.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1


class SettingsChangedPayload(VersionedPayload):
    """Validated payload for the ``training_load.settings_changed`` event.

    Attributes:
        user_id: The owner of the settings.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    user_id: uuid.UUID
