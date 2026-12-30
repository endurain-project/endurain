"""User streak settings database models."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, false
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

import modules.users.users_streaks.constants as streaks_constants
from core.database import Base


class UsersStreakSettings(Base):
    """What a week needs to keep a user's streak; every user has one row.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to the users table (unique).
        enabled: Whether the user keeps a streak.
        target_unit: What the target counts, days with an activity or activities.
        min_per_week: The days or activities a week needs.
        activity_types: The stored activity types that count; empty when every type does.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "users_streak_settings"
    __table_args__ = (
        CheckConstraint(
            "(target_unit = 'days' AND min_per_week BETWEEN 1 AND 7) "
            "OR (target_unit = 'activities' AND min_per_week BETWEEN 1 AND 21)",
            name="ck_users_streak_settings_target",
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
    enabled: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=false(),
        default=False,
        comment="Whether the user keeps a weekly streak (true - yes, false - no)",
    )
    target_unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=streaks_constants.StreakTargetUnit.DAYS.value,
        default=streaks_constants.StreakTargetUnit.DAYS.value,
        comment="What the weekly target counts (days, activities)",
    )
    min_per_week: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default="1",
        default=1,
        comment="Days with an activity, or activities, that a week needs to keep the weekly streak",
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
