"""SQLAlchemy ORM model for the training effort of activities."""

import uuid
from datetime import datetime

from sqlalchemy import REAL, CheckConstraint, DateTime, Double, ForeignKey, SmallInteger
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class TrainingActivityEffort(Base):
    """What one activity's samples say about how hard it was, whatever the athlete's thresholds.

    A row exists when the activity has samples; its fields are all ``None`` when they hold no heart-rate time or moving
    speed.

    Attributes:
        activity_id: Primary key and foreign key to the activity.
        user_id: Foreign key to the users table.
        hr_min_bpm: The lowest bpm of ``hr_seconds``; ``None`` without heart-rate time.
        hr_seconds: The seconds held at each whole bpm from ``hr_min_bpm`` up; ``None`` without heart-rate time.
        graded_speed: The grade-adjusted moving speed in m/s; ``None`` without moving speed samples.
        effort_version: The ``EFFORT_VERSION`` that computed the row.
        samples_stored_at: When the samples the row was computed from were stored; ``None`` when they had no stored row.
    """

    __tablename__ = "training_activity_efforts"
    __table_args__ = (
        CheckConstraint(
            "(hr_min_bpm IS NULL) = (hr_seconds IS NULL)",
            name="ck_training_activity_efforts_hr_together",
        ),
    )

    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Activity the effort belongs to",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the activity belongs to",
    )
    hr_min_bpm: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Lowest heart rate of hr_seconds, in bpm; NULL when the activity has no heart-rate time",
    )
    hr_seconds: Mapped[list[float] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment=("Seconds held at each whole bpm from hr_min_bpm up; NULL when the activity has no heart-rate time"),
    )
    graded_speed: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Grade-adjusted moving speed in m/s; NULL when the activity has no moving speed samples",
    )
    effort_version: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="Version of the algorithm that computed the row",
    )
    samples_stored_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the samples the effort was computed from were stored; NULL when they had no stored row",
    )
