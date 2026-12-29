"""SQLAlchemy ORM model for health sleep records."""

import uuid
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

import core.sync as core_sync
from core.database import Base


class HealthSleep(core_sync.UpdatedAtMixin, Base):
    """User sleep tracking data with metrics and quality scores.

    A user has one row per date and data source: each source keeps its own record, and the
    user's order of sources decides which one is the day's value.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to users table.
        date: Calendar date of sleep session.
        sleep_start_time_gmt: Sleep start in GMT.
        sleep_end_time_gmt: Sleep end in GMT.
        sleep_start_time_local: Clock time the sleep started at, where the person slept; it has no zone.
        sleep_end_time_local: Clock time the sleep ended at, where the person slept; it has no zone.
        total_sleep_seconds: Total sleep duration.
        nap_time_seconds: Nap duration.
        unmeasurable_sleep_seconds: Unmeasurable sleep.
        deep_sleep_seconds: Deep sleep duration.
        light_sleep_seconds: Light sleep duration.
        rem_sleep_seconds: REM sleep duration.
        awake_sleep_seconds: Awake time during sleep.
        avg_heart_rate: Average heart rate.
        min_heart_rate: Minimum heart rate.
        max_heart_rate: Maximum heart rate.
        avg_spo2_percent: Average SpO2 percentage.
        lowest_spo2_percent: Lowest SpO2 reading.
        highest_spo2_percent: Highest SpO2 reading.
        avg_respiration: Average respiration rate.
        lowest_respiration: Lowest respiration.
        highest_respiration: Highest respiration.
        avg_stress_level: Average stress level.
        awake_count: Times awakened.
        restless_moments_count: Restless moments.
        sleep_score_overall: Overall score (0-100).
        sleep_score_duration: Duration score label.
        sleep_score_quality: Quality score label.
        sleep_score_origin: Who computed the scores: ``provider``, the source itself, or ``endurain``.
        garminconnect_sleep_id: Garmin Connect ID.
        sleep_stages: Sleep stage intervals (JSON).
        source: Who wrote the record: ``manual``, ``client`` or the provider's name.
        data_source_id: Foreign key referencing health_data_sources.id.
        hrv_status: HRV status.
        overnight_hrv_ms: Average overnight HRV (rMSSD) in milliseconds.
        overnight_hrv_sdnn_ms: Average overnight HRV (SDNN) in milliseconds.
        resting_heart_rate: Resting heart rate.
        avg_skin_temp_deviation: Skin temp deviation.
        avg_skin_temp_celsius: Absolute skin temperature.
        awake_count_score: Awake count score.
        rem_percentage_score: REM percentage score.
        deep_percentage_score: Deep percentage score.
        light_percentage_score: Light percentage score.
        avg_sleep_stress: Average sleep stress.
        sleep_stress_score: Sleep stress score.
    """

    __tablename__ = "health_sleep"
    __table_args__ = (
        UniqueConstraint("user_id", "date", "data_source_id", name="uq_health_sleep_user_date_source"),
        CheckConstraint("sleep_score_origin IN ('provider', 'endurain')", name="ck_health_sleep_score_origin"),
        Index("ix_health_sleep_user_updated_at_id", "user_id", "updated_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the health_sleep belongs",
    )
    date: Mapped[date_type] = mapped_column(
        nullable=False,
        index=True,
        comment="Calendar date of the sleep session",
    )
    sleep_start_time_gmt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Start time of sleep in GMT",
    )
    sleep_end_time_gmt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="End time of sleep in GMT",
    )
    sleep_start_time_local: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
        comment="Clock time the sleep started at, where the person slept",
    )
    sleep_end_time_local: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
        comment="Clock time the sleep ended at, where the person slept",
    )
    total_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Total duration of sleep in seconds",
    )
    nap_time_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Duration of naps in seconds",
    )
    unmeasurable_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Unmeasurable sleep duration in seconds",
    )
    deep_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Duration of deep sleep in seconds",
    )
    light_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Duration of light sleep in seconds",
    )
    rem_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Duration of REM sleep in seconds",
    )
    awake_sleep_seconds: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Duration of awake time in seconds",
    )
    avg_heart_rate: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average heart rate during sleep",
    )
    min_heart_rate: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Minimum heart rate during sleep",
    )
    max_heart_rate: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Maximum heart rate during sleep",
    )
    avg_spo2_percent: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
        comment="Average SpO2 oxygen saturation percentage",
    )
    lowest_spo2_percent: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Lowest SpO2 reading during sleep",
    )
    highest_spo2_percent: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Highest SpO2 reading during sleep",
    )
    avg_respiration: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
        comment="Average respiration rate",
    )
    lowest_respiration: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
        comment="Lowest respiration rate",
    )
    highest_respiration: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
        comment="Highest respiration rate",
    )
    avg_stress_level: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average stress level during sleep",
    )
    awake_count: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Number of times awakened during sleep",
    )
    restless_moments_count: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Count of restless moments",
    )
    sleep_score_overall: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Overall sleep score (0-100)",
    )
    sleep_score_duration: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Sleep duration score (e.g., GOOD, EXCELLENT, POOR)",
    )
    sleep_score_quality: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Sleep quality score",
    )
    sleep_score_origin: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
        comment="Who computed the sleep scores: provider (the source itself) or endurain",
    )
    garminconnect_sleep_id: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="External Garmin Connect sleep ID",
    )
    sleep_stages: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON,
        nullable=True,
        comment="List of sleep stage intervals as JSON",
    )
    source: Mapped[str] = mapped_column(
        String(250),
        nullable=False,
        server_default="manual",
        default="manual",
        comment="Source of the health sleep data",
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("health_data_sources.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Data source that wrote the sleep",
    )
    hrv_status: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Heart rate variability status",
    )
    overnight_hrv_ms: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=1),
        nullable=True,
        comment="Average overnight heart rate variability (rMSSD) in milliseconds",
    )
    overnight_hrv_sdnn_ms: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=1),
        nullable=True,
        comment="Average overnight heart rate variability (SDNN) in milliseconds",
    )
    resting_heart_rate: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Resting heart rate during sleep",
    )
    avg_skin_temp_deviation: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=10, scale=2),
        nullable=True,
        comment="Average skin temperature deviation during sleep in Celsius",
    )
    avg_skin_temp_celsius: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=4, scale=1),
        nullable=True,
        comment="Average skin temperature during sleep in Celsius",
    )
    awake_count_score: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Awake count score",
    )
    rem_percentage_score: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="REM sleep percentage score",
    )
    deep_percentage_score: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Deep sleep percentage score",
    )
    light_percentage_score: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Light sleep percentage score",
    )
    avg_sleep_stress: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average sleep stress level",
    )
    sleep_stress_score: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Sleep stress score",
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
