"""SQLAlchemy models for health water intake tracking.

This module defines the database models for storing user daily
water intake data, including consumption amount and data source.
"""

import uuid
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

import core.sync as core_sync
from core.database import Base


class HealthWater(core_sync.UpdatedAtMixin, Base):
    """User daily water intake tracking data.

    A user has one row per date and data source: each source keeps its own record, and the
    user's order of sources decides which one is the day's value.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key referencing users.id.
        date: Calendar date for the water intake record.
        amount_ml: Total water consumed in milliliters.
        source: Kind of the data source: ``manual``, ``garmin`` or ``client``.
        data_source_id: Foreign key referencing health_data_sources.id.

    Table:
        health_water
    """

    __tablename__ = "health_water"
    __table_args__ = (
        UniqueConstraint("user_id", "date", "data_source_id", name="uq_health_water_user_date_source"),
        Index("ix_health_water_user_updated_at_id", "user_id", "updated_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the health_water belongs",
    )
    date: Mapped[date_type] = mapped_column(
        nullable=False,
        index=True,
        comment="Health water intake date (date)",
    )
    amount_ml: Mapped[Decimal] = mapped_column(
        Numeric(precision=10, scale=2),
        nullable=False,
        comment="Water consumed in milliliters",
    )
    source: Mapped[str] = mapped_column(
        String(250),
        nullable=False,
        server_default="manual",
        default="manual",
        comment="Source of the health water data",
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("health_data_sources.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Data source that wrote the water intake",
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
