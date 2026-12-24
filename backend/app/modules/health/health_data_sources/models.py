"""SQLAlchemy ORM models for the sources of health data and their order per metric."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

import core.sync as core_sync
from core.database import Base


class HealthDataSource(core_sync.UpdatedAtMixin, Base):
    """A writer of a user's health records.

    A user has one ``manual`` and at most one ``garmin`` source, and one ``client`` source per API key that wrote a
    record. A client source outlives its key, because its records do.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key referencing users.id.
        kind: ``manual``, ``garmin`` or ``client``.
        name: The user's label for a client source.
        api_key_id: The API key a client source writes with.
        created_at: When the source was created.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "health_data_sources"
    __table_args__ = (
        CheckConstraint("kind IN ('manual', 'garmin', 'client')", name="ck_health_data_sources_kind"),
        CheckConstraint("api_key_id IS NULL OR kind = 'client'", name="ck_health_data_sources_api_key_client"),
        CheckConstraint("name IS NULL OR kind = 'client'", name="ck_health_data_sources_name_client"),
        UniqueConstraint("api_key_id", name="uq_health_data_sources_api_key_id"),
        Index(
            "uq_health_data_sources_user_kind",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("kind IN ('manual', 'garmin')"),
        ),
        Index("ix_health_data_sources_user_updated_at_id", "user_id", "updated_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the data source belongs to",
    )
    kind: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="Who writes: manual (the app), garmin (the Garmin Connect sync) or client (an API key)",
    )
    name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="The user's label for a client source; NULL without one"
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users_api_keys.id", ondelete="SET NULL"),
        nullable=True,
        comment="API key a client source writes with; NULL when it has none",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, comment="When the data source was created"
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


class HealthSourcePriority(core_sync.UpdatedAtMixin, Base):
    """The order a user puts their data sources in for one metric.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key referencing users.id.
        metric: The metric the order applies to.
        data_source_ids: The saved order, first wins; empty for the default order.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "health_source_priorities"
    __table_args__ = (
        CheckConstraint("metric IN ('steps', 'weight', 'water', 'sleep')", name="ck_health_source_priorities_metric"),
        UniqueConstraint("user_id", "metric", name="uq_health_source_priorities_user_metric"),
        Index("ix_health_source_priorities_user_updated_at_id", "user_id", "updated_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="User ID that the priority belongs to"
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False, comment="Health metric the sources are ordered for")
    data_source_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid),
        nullable=False,
        server_default="{}",
        default=list,
        comment="The user's order of data sources, first wins; empty for the default order",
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
