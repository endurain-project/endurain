"""User streak settings database models."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class UsersStreakSettings(Base):
    """What a week needs to keep a user's streak; every user has one row.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to the users table (unique).
        min_active_days_per_week: The days a week that need an activity.
        activity_types: The stored activity types that count; empty when every type does.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "users_streak_settings"
    __table_args__ = (
        CheckConstraint(
            "min_active_days_per_week BETWEEN 1 AND 7",
            name="ck_users_streak_settings_min_active_days_per_week",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User ID that the settings belong to",
    )
    min_active_days_per_week: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default="1",
        default=1,
        comment="Days a week that need an activity to keep the weekly streak",
    )
    activity_types: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger),
        nullable=False,
        server_default="{}",
        default=list,
        comment="Activity types that count towards the streak; empty when every type counts",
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
