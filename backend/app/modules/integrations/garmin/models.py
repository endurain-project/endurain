"""Garmin Connect database models: a user's Garmin Connect link."""

import uuid
from typing import Any

from sqlalchemy import JSON, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class GarminLinks(Base):
    """A user's Garmin Connect link: the stored token and the gear sync setting.

    Attributes:
        id: Primary key, a random UUID.
        user_id: The user the link belongs to (unique).
        token: The Garmin Connect token, its secrets encrypted at rest with the Fernet key; SQL ``NULL`` while
            Garmin Connect is not linked.
        sync_gear: Whether Garmin Connect gear is synchronised.
    """

    __tablename__ = "garmin_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User the Garmin Connect link belongs to",
    )
    # ``none_as_null`` stores ``None`` as SQL NULL rather than a JSON ``null``, so "not linked" is ``IS NULL``.
    token: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True),
        default=None,
        nullable=True,
        comment="Garmin Connect token, its secrets encrypted at rest with Fernet key",
    )
    sync_gear: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default="false",
        comment="Whether Garmin Connect gear is to be synced",
    )
