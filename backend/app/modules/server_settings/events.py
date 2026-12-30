"""Domain events published by server settings."""

from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict, Field

TILE_SETTINGS_CHANGED = "server_settings.tile_settings_changed"

#: Published when an administrator switches on the storage of activity photos as WebP.
ACTIVITY_PHOTOS_WEBP_ENABLED = "server_settings.activity_photos_webp_enabled"


class TileSettingsChangedPayload(VersionedPayload):
    """Validated payload for a tile-server settings change."""

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    changed_fields: list[str] = Field(default_factory=list)
    regenerate_thumbnails: bool = False


class ActivityPhotosWebpEnabledPayload(VersionedPayload):
    """Validated payload for the switch to WebP activity photos, which names nothing: it is never switched back."""

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1
