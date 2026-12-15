"""The shape the Garmin Connect services read a user's link as, and the settings its profile archive section carries.

Neither is a request or response body.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool


class GarminLink(BaseModel):
    """A user's Garmin Connect link, as the Garmin services read it.

    Attributes:
        token: The stored token, its secrets encrypted; ``None`` while Garmin Connect is not linked.
        sync_gear: Whether Garmin Connect gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    token: dict[str, Any] | None = None
    sync_gear: StrictBool = False


class GarminProfileSettings(BaseModel):
    """The Garmin Connect settings a profile archive carries: never a token.

    Attributes:
        sync_gear: Whether Garmin Connect gear is synchronised.
    """

    model_config = ConfigDict(extra="forbid")

    sync_gear: StrictBool
