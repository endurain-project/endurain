"""SQLAlchemy ORM models for the training effort of activities, and the load settings and daily loads of users."""

import uuid
from datetime import date as date_type
from datetime import datetime

from sqlalchemy import (
    REAL,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class TrainingActivityEffort(Base):
    """What one activity's samples say about how hard it was, whatever the athlete's thresholds.

    A row exists when the activity has samples; its fields are all ``None`` when they hold no heart-rate time or moving
    speed. A heart rate the cleaning refused leaves no histogram, so a load is never measured from it.

    Attributes:
        activity_id: Primary key and foreign key to the activity.
        user_id: Foreign key to the users table.
        hr_min_bpm: The lowest bpm of ``hr_seconds``; ``None`` without heart-rate time.
        hr_seconds: The seconds held at each whole bpm from ``hr_min_bpm`` up; ``None`` without heart-rate time.
        normalized_graded_speed: The normalized grade-adjusted moving speed in m/s; ``None`` with less moving time than
            its rolling window, and in a row of a version that did not compute it.
        moving_seconds: The moving time ``normalized_graded_speed`` covers; ``None`` together with it.
        hr_graded_meters: The grade-adjusted meters covered at each bpm of ``hr_seconds``; ``None`` off foot or when no
            moving time has a heart rate.
        hr_moving_seconds: The seconds ``hr_graded_meters`` were covered in, the samples below the moving speed minimum
            or without a speed left out; ``None`` together with it.
        recorded_seconds: The seconds the samples hold whatever their channels, each pause capped at its threshold;
            ``None`` without ``hr_seconds``, and in a row of a version that did not keep it.
        hr_rejected: Whether the samples' heart-rate readings were refused as too little usable time.
        effort_version: The ``EFFORT_VERSION`` that computed the row.
        samples_stored_at: When the samples the row was computed from were stored; ``None`` when they had no stored row.
    """

    __tablename__ = "training_activity_efforts"
    __table_args__ = (
        CheckConstraint(
            "(hr_min_bpm IS NULL) = (hr_seconds IS NULL)",
            name="ck_training_activity_efforts_hr_together",
        ),
        CheckConstraint(
            "NOT hr_rejected OR hr_seconds IS NULL",
            name="ck_training_activity_efforts_hr_rejected_without_histogram",
        ),
        CheckConstraint(
            "(hr_graded_meters IS NULL) = (hr_moving_seconds IS NULL)",
            name="ck_training_activity_efforts_hr_paced_together",
        ),
        CheckConstraint(
            "hr_graded_meters IS NULL OR hr_seconds IS NOT NULL",
            name="ck_training_activity_efforts_hr_paced_with_histogram",
        ),
        CheckConstraint(
            "(normalized_graded_speed IS NULL) = (moving_seconds IS NULL)",
            name="ck_training_activity_efforts_speed_with_moving_seconds",
        ),
        # One way only: a row of a version that did not keep the recorded time has a histogram without it.
        CheckConstraint(
            "recorded_seconds IS NULL OR hr_seconds IS NOT NULL",
            name="ck_training_activity_efforts_recorded_with_histogram",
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
    normalized_graded_speed: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Normalized grade-adjusted moving speed in m/s; NULL with less moving time than its rolling window",
    )
    moving_seconds: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Moving seconds the normalized grade-adjusted speed covers, pauses capped; NULL with it",
    )
    hr_graded_meters: Mapped[list[float] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment="Grade-adjusted meters at each bpm of hr_seconds; NULL off foot or without moving heart-rate time",
    )
    hr_moving_seconds: Mapped[list[float] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment="Seconds of hr_graded_meters; samples below the moving speed or without one left out; NULL with it",
    )
    recorded_seconds: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Seconds held by the samples, whatever their channels, pauses capped; NULL without hr_seconds",
    )
    hr_rejected: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default="false",
        comment="Whether the heart-rate readings were refused as too little usable time; then hr_seconds is NULL",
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


class TrainingLoadSettings(Base):
    """How a user's training load is measured; every user has one row.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to the users table (unique).
        heart_rate_first_sports: The sports with another method whose load is measured by heart rate first.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "training_load_settings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="User ID that the settings belong to",
    )
    heart_rate_first_sports: Mapped[list[str]] = mapped_column(
        ARRAY(String(length=32)),
        nullable=False,
        server_default="{}",
        default=list,
        comment="Sports with another method whose training load is measured by heart rate first",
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


class TrainingLoadDay(Base):
    """The training load of one local day of a user, measured and estimated loads together.

    Written by the recompute of the user's loads, so the daily series reads no activity; a day without a row has no
    load.

    Attributes:
        id: Primary key.
        user_id: Foreign key to the users table.
        date: The local date; one row per user and date.
        load: The sum of the loads of the day's activities.
    """

    __tablename__ = "training_load_days"
    __table_args__ = (UniqueConstraint("user_id", "date", name="uq_training_load_days_user_date"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that the day belongs to",
    )
    date: Mapped[date_type] = mapped_column(Date, nullable=False, comment="Local date of the day")
    load: Mapped[float] = mapped_column(
        Double, nullable=False, comment="Sum of the training loads of the day's activities"
    )


class TrainingLoadDayType(Base):
    """The training load of one activity type on one local day of a user, measured and estimated loads together.

    Written with the day's :class:`TrainingLoadDay` in one transaction. The load of the day is not read from these rows:
    adding the same loads up in groups can give another floating-point total.

    Attributes:
        id: Primary key.
        user_id: Foreign key to the users table.
        date: The local date; one row per user, date and activity type.
        activity_type: Numeric sport type code of the activities.
        load: The sum of the loads of the day's activities of the type.
    """

    __tablename__ = "training_load_day_types"
    __table_args__ = (
        UniqueConstraint("user_id", "date", "activity_type", name="uq_training_load_day_types_user_date_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that the day belongs to",
    )
    date: Mapped[date_type] = mapped_column(Date, nullable=False, comment="Local date of the day")
    activity_type: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, comment="Activity type code, as in activities.activity_type"
    )
    load: Mapped[float] = mapped_column(
        Double, nullable=False, comment="Sum of the training loads of the day's activities of the type"
    )


class TrainingLoadComputation(Base):
    """Whether a user's stored daily loads are current; every user has one row.

    A change of what the loads read adds one to ``requested_version``; a recompute stores the days and sets
    ``computed_version`` to the ``requested_version`` it read before reading the inputs, so a change during it stays
    pending.

    Attributes:
        user_id: Primary key and foreign key to the users table.
        requested_version: Counts the changes of what the loads read.
        computed_version: The ``requested_version`` the stored days were computed at; ``None`` before the first
            recompute.
        computed_at: When the stored days were last computed; ``None`` before the first recompute.
    """

    __tablename__ = "training_load_computations"
    __table_args__ = (
        CheckConstraint(
            "(computed_version IS NULL) = (computed_at IS NULL)",
            name="ck_training_load_computations_computed_together",
        ),
        CheckConstraint(
            "computed_version IS NULL OR computed_version <= requested_version",
            name="ck_training_load_computations_computed_not_ahead",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        comment="User ID whose daily training loads the row tracks",
    )
    requested_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=1,
        server_default="1",
        comment="Counts the changes of what the user's training loads read",
    )
    computed_version: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="requested_version the stored daily loads were computed at; NULL before the first recompute",
    )
    computed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the stored daily loads were last computed; NULL before the first recompute",
    )
