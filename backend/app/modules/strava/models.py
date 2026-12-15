"""Strava database models: a user's Strava application and the link made through it."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class StravaClients(Base):
    """A user's Strava API application, the only Strava row a client edits.

    It is versioned on its own, so a token refresh or a gear sync setting never stales the version a client read
    before setting the application.

    Attributes:
        id: Primary key, a random UUID.
        user_id: The user the application belongs to (unique).
        client_id: Encrypted Strava client ID.
        client_secret: Encrypted Strava client secret.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "strava_clients"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User the Strava application belongs to",
    )
    client_id: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment="Strava client ID encrypted at rest with Fernet key",
    )
    client_secret: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment="Strava client secret encrypted at rest with Fernet key",
    )
    version: Mapped[int] = mapped_column(
        nullable=False,
        server_default="1",
        default=1,
        comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
    )

    # SQLAlchemy bumps ``version`` on each ORM flush and adds it to the UPDATE's
    # WHERE clause, raising StaleDataError when the row moved underneath.
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012


class StravaLinks(Base):
    """A user's Strava link: the OAuth tokens and the gear sync setting.

    Attributes:
        id: Primary key, a random UUID.
        user_id: The user the link belongs to (unique).
        access_token: Encrypted Strava access token.
        refresh_token: Encrypted Strava refresh token.
        token_expires_at: When the access token expires.
        revoked_at: When Strava refused the refresh token, ``None`` while access is intact.
        sync_gear: Whether Strava gear is synchronised.
    """

    __tablename__ = "strava_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User the Strava link belongs to",
    )
    access_token: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment="Strava token after link process encrypted at rest with Fernet key",
    )
    refresh_token: Mapped[str | None] = mapped_column(
        String(length=512),
        default=None,
        nullable=True,
        comment="Strava refresh token after link process encrypted at rest with Fernet key",
    )
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        nullable=True,
        comment="Strava token expiration date",
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        nullable=True,
        comment="When Strava refused the refresh token; Strava data is deleted after the grace period",
    )
    sync_gear: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default="false",
        comment="Whether Strava gear is to be synced",
    )
