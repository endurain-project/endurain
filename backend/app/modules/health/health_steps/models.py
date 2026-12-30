"""SQLAlchemy ORM model for health steps records."""

import uuid
from datetime import date as date_type

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

import core.sync as core_sync
from core.database import Base


class HealthSteps(core_sync.UpdatedAtMixin, Base):
    """SQLAlchemy model representing daily step count data for users.

    A user has one row per date and data source: each source keeps its own count, and the
    user's order of sources decides which one is the day's value.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key referencing users.id.
        date: Calendar date for which the step count is recorded.
        steps: Total number of steps taken on the date.
        source: Kind of the data source: ``manual``, ``garmin`` or ``client``.
        data_source_id: Foreign key referencing health_data_sources.id.

    Table:
        health_steps
    """

    __tablename__ = "health_steps"
    __table_args__ = (
        UniqueConstraint("user_id", "date", "data_source_id", name="uq_health_steps_user_date_source"),
        Index("ix_health_steps_user_updated_at_id", "user_id", "updated_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the health_steps belongs",
    )
    date: Mapped[date_type] = mapped_column(
        nullable=False,
        index=True,
        comment="Health steps date (date)",
    )
    steps: Mapped[int] = mapped_column(
        nullable=False,
        comment="Number of steps taken",
    )
    source: Mapped[str] = mapped_column(
        String(250),
        nullable=False,
        server_default="manual",
        default="manual",
        comment="Source of the health steps data",
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("health_data_sources.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Data source that wrote the steps",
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
