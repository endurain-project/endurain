"""SQLAlchemy ORM model for training thresholds."""

import uuid
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class TrainingThreshold(Base):
    """One dated value of one of an athlete's thresholds, for all sports or one sport.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to the users table.
        metric: Which threshold (a ``ThresholdMetric`` value).
        sport: The sport it is specific to (a ``TrainingSport`` value), or ``None`` for all sports.
        value: The value, in the metric's unit: bpm, watts, seconds per km or seconds per 100 m.
        effective_from: The first day the value applies.
        source: Where the value came from: ``entered`` by the athlete or ``detected`` from an activity.
        activity_id: Foreign key to the activity a detected value came from; ``None`` for an entered value.
        version: Optimistic-concurrency counter, surfaced to clients as the ETag.
    """

    __tablename__ = "training_thresholds"
    __table_args__ = (
        CheckConstraint(
            "metric IN ('max_hr', 'resting_hr', 'threshold_hr', 'ftp', 'threshold_pace', 'css')",
            name="ck_training_thresholds_metric",
        ),
        CheckConstraint("source IN ('entered', 'detected')", name="ck_training_thresholds_source"),
        CheckConstraint(
            "(source = 'detected') = (activity_id IS NOT NULL)",
            name="ck_training_thresholds_detected_activity",
        ),
        Index(
            "uq_training_thresholds_sport",
            "user_id",
            "metric",
            "sport",
            "effective_from",
            unique=True,
            postgresql_where=text("sport IS NOT NULL"),
        ),
        Index(
            "uq_training_thresholds_all_sports",
            "user_id",
            "metric",
            "effective_from",
            unique=True,
            postgresql_where=text("sport IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the threshold belongs to",
    )
    metric: Mapped[str] = mapped_column(
        String(length=32),
        nullable=False,
        comment="Threshold metric (max_hr, resting_hr, threshold_hr, ftp, threshold_pace, css)",
    )
    sport: Mapped[str | None] = mapped_column(
        String(length=32),
        nullable=True,
        comment="Sport the threshold is specific to; NULL for all sports",
    )
    value: Mapped[int] = mapped_column(
        nullable=False,
        comment="Value in the metric's unit: bpm (heart rates), W (ftp), s/km (threshold_pace), s/100m (css)",
    )
    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        comment="First day the value applies",
    )
    source: Mapped[str] = mapped_column(
        String(length=16),
        nullable=False,
        server_default="entered",
        default="entered",
        comment="Where the value came from: entered by the athlete or detected from an activity",
    )
    activity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="Activity a detected value came from; NULL for an entered value",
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
