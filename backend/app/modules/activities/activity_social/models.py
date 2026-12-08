"""Activity kudos and comments ORM models.

Both tables keep ``activity_owner_id``, a copy of ``activities.user_id`` taken at insert (an activity's owner never
changes), so the cleanup of the interactions between two users is one indexed ``DELETE`` that joins no other table.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ActivityKudos(Base):
    """ORM model representing one user's kudos on an activity."""

    __tablename__ = "activity_kudos"
    __table_args__ = (
        UniqueConstraint("activity_id", "user_id", name="uq_activity_kudos_activity_user"),
        CheckConstraint("user_id <> activity_owner_id", name="ck_activity_kudos_not_owner"),
        Index("ix_activity_kudos_activity_created", "activity_id", "created_at", "id"),
        Index("ix_activity_kudos_owner_user", "activity_owner_id", "user_id"),
        Index("ix_activity_kudos_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=False,
        comment="Activity ID that the kudos was given to",
    )
    activity_owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that owns the activity, copied from the activity when the kudos was given",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that gave the kudos",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="When the kudos was given",
    )


class ActivityComment(Base):
    """ORM model representing one user's comment on an activity."""

    __tablename__ = "activity_comments"
    __table_args__ = (
        Index("ix_activity_comments_activity_created", "activity_id", "created_at", "id"),
        Index("ix_activity_comments_owner_user", "activity_owner_id", "user_id"),
        Index("ix_activity_comments_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=False,
        comment="Activity ID that the comment was left on",
    )
    activity_owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that owns the activity, copied from the activity when the comment was left",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that wrote the comment",
    )
    body: Mapped[str] = mapped_column(
        String(length=1000),
        nullable=False,
        comment="Plain-text comment body, 1 to 1000 characters, stored as written",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="When the comment was left",
    )
