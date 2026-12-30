"""SQLAlchemy ORM models for activity media records."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Double, ForeignKey, Index, String, false, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ActivityMedia(Base):
    """Photo or video media attached to an activity."""

    __tablename__ = "activity_media"

    __table_args__ = (
        # Read-then-write dedup checks (create_activity_media) race the same way
        # the unique indexes on activity_sources do: two concurrent stores of the same photo can
        # both see "not found" and both insert. NULL hashes stay unconstrained
        # (Postgres treats NULLs as distinct), so media with no computed hash is
        # unaffected.
        Index("uq_activity_media_activity_content_hash", "activity_id", "content_hash", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Activity ID that the activity media belongs",
    )
    media_path: Mapped[str | None] = mapped_column(
        String(length=250),
        unique=True,
        comment="Media path",
    )
    media_type: Mapped[int] = mapped_column(
        nullable=False,
        comment="Media type (1 - photo)",
    )
    content_hash: Mapped[str | None] = mapped_column(
        String(length=64),
        comment="SHA-256 of the media bytes, used to no-op re-imports of the same photo",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="When the media record was created",
    )
    size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        comment="Bytes of the media file as stored; NULL when not known, such as for a missing file",
    )
    webp_unsupported: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="The photo cannot be converted to WebP and keeps its format (true - yes, false - no)",
    )
    latitude: Mapped[float | None] = mapped_column(
        Double,
        comment="Latitude the photo was taken at, in degrees; NULL when its file did not say",
    )
    longitude: Mapped[float | None] = mapped_column(
        Double,
        comment="Longitude the photo was taken at, in degrees; NULL when its file did not say",
    )
    taken_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="When the photo was taken; NULL when its file did not say",
    )


class ActivityMediaReplacedBlob(Base):
    """The key of an old photo blob that a WebP copy replaced, kept until the blob is deleted.

    The conversion records the key in the transaction that repoints the media row, so a crash never forgets an old
    blob. No foreign key: the media row may be deleted before the blob is, and the blob is deleted regardless.

    Attributes:
        id: Primary key.
        storage_key: The old blob's key in the activity-media storage area.
        replaced_at: When the WebP copy replaced it.
    """

    __tablename__ = "activity_media_replaced_blobs"

    __table_args__ = (
        # The conversion lists the blobs replaced before a cutoff, oldest first.
        Index("ix_activity_media_replaced_blobs_replaced_at", "replaced_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    storage_key: Mapped[str] = mapped_column(
        String(length=250),
        nullable=False,
        unique=True,
        comment=(
            "Key of an old blob in the activity-media storage area that a WebP copy replaced, "
            "deleted once no reader holds it"
        ),
    )
    replaced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, comment="When the WebP copy replaced the blob"
    )
