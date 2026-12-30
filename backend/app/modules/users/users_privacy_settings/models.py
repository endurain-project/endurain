"""User privacy settings database models."""

import uuid

from sqlalchemy import ForeignKey, String, false, true
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class UsersPrivacySettings(Base):
    """User privacy settings for activity visibility control.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to users table (unique).
        default_activity_visibility: Default visibility level
            (public, followers, private).
        hide_activity_start_time: Hide activity start time.
        hide_activity_location: Hide activity location.
        hide_activity_map: Hide activity map.
        hide_activity_hr: Hide activity heart rate.
        hide_activity_calories: Hide activity calories.
        hide_activity_power: Hide activity power.
        hide_activity_cadence: Hide activity cadence.
        hide_activity_elevation: Hide activity elevation.
        hide_activity_speed: Hide activity speed.
        hide_activity_pace: Hide activity pace.
        hide_activity_laps: Hide activity laps.
        hide_activity_workout_sets_steps: Hide activity workout
            sets and steps.
        hide_activity_gear: Hide activity gear.
        hide_activity_photos: Hide activity photos.
        discoverable: Appear in other users' username search.
        goal_completions_shared: Show others which activities completed a goal.
        streak_shared: Show others the weekly streak on the profile.
    """

    __tablename__ = "users_privacy_settings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User ID that the privacy settings belongs",
    )
    default_activity_visibility: Mapped[str] = mapped_column(
        String(20),
        default="private",
        nullable=False,
        comment="public, followers, private",
    )
    hide_activity_start_time: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity start time",
    )
    hide_activity_location: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity location",
    )
    hide_activity_map: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity map",
    )
    hide_activity_hr: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity heart rate",
    )
    hide_activity_calories: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity calories",
    )
    hide_activity_power: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity power",
    )
    hide_activity_cadence: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity cadence",
    )
    hide_activity_elevation: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity elevation",
    )
    hide_activity_speed: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity speed",
    )
    hide_activity_pace: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity pace",
    )
    hide_activity_laps: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity laps",
    )
    hide_activity_workout_sets_steps: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity workout sets and steps",
    )
    hide_activity_gear: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity gear",
    )
    hide_activity_photos: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="Hide activity photos",
    )
    discoverable: Mapped[bool] = mapped_column(
        default=True,
        server_default=true(),
        nullable=False,
        comment="Appear in other users' username search",
    )
    goal_completions_shared: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Show others which activities completed a goal",
    )
    streak_shared: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        nullable=False,
        comment="Show others the weekly streak on the profile",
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
