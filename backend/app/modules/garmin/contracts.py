"""The shape the Garmin Connect services read a user's link as: never serialized, since it holds the token."""

from typing import Any, Literal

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


class GarminProfileStatus(BaseModel):
    """What a user's profile shows of their Garmin Connect link.

    Attributes:
        is_linked: Whether a Garmin Connect token is stored.
        link_method: How Garmin Connect is linked, ``None`` while it is not. The values of ``GarminLinkMethod``, which
            the users module lists itself because it cannot import Garmin.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_linked: StrictBool
    link_method: Literal["password", "personal_api_key"] | None = None
