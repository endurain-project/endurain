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

    A user has one ``manual`` source, at most one ``provider`` source per provider, and one ``client`` source per app
    or API key that wrote a record and per app it read the data from. A client source outlives its key, because its
    records do.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key referencing users.id.
        kind: ``manual``, ``provider`` or ``client``.
        provider: The name of the provider whose sync writes with a provider source.
        name: The user's label of a client source.
        api_key_id: The API key a client source writes with.
        app_id: Reverse-domain name of the app a client source belongs to, as the app claims it.
        app_name: The name the app gave itself; without an ``app_id``, the name the API key had.
        origin_app: Package name or bundle id of the app the data was read from, as the sender claims it.
        origin_name: Its readable name.
        created_at: When the source was created.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "health_data_sources"
    __table_args__ = (
        CheckConstraint("kind IN ('manual', 'provider', 'client')", name="ck_health_data_sources_kind"),
        CheckConstraint("(kind = 'provider') = (provider IS NOT NULL)", name="ck_health_data_sources_provider"),
        CheckConstraint(
            "provider ~ '^[a-z][a-z0-9_]{0,31}$' AND provider NOT IN ('manual', 'client')",
            name="ck_health_data_sources_provider_name",
        ),
        CheckConstraint(
            "kind = 'client' OR (app_id IS NULL AND origin_app IS NULL AND origin_name IS NULL)",
            name="ck_health_data_sources_app_client",
        ),
        CheckConstraint("app_id IS NULL OR api_key_id IS NULL", name="ck_health_data_sources_app_or_key"),
        CheckConstraint("api_key_id IS NULL OR kind = 'client'", name="ck_health_data_sources_api_key_client"),
        CheckConstraint("name IS NULL OR kind = 'client'", name="ck_health_data_sources_name_client"),
        CheckConstraint("app_name IS NULL OR kind = 'client'", name="ck_health_data_sources_app_name_client"),
        Index("uq_health_data_sources_user_manual", "user_id", unique=True, postgresql_where=text("kind = 'manual'")),
        Index(
            "uq_health_data_sources_user_provider",
            "user_id",
            "provider",
            unique=True,
            postgresql_where=text("kind = 'provider'"),
        ),
        Index(
            "uq_health_data_sources_user_app_origin",
            "user_id",
            "app_id",
            "origin_app",
            unique=True,
            postgresql_where=text("app_id IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "uq_health_data_sources_api_key_origin",
            "api_key_id",
            "origin_app",
            unique=True,
            postgresql_where=text("api_key_id IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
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
        comment="Who writes: manual (the app itself), provider (a provider's sync) or client (an app or an API key)",
    )
    provider: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        comment="Name of the provider whose sync writes with the source, such as garmin; NULL for the other kinds",
    )
    name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="The user's label for a client source; NULL without one"
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users_api_keys.id", ondelete="SET NULL"),
        nullable=True,
        comment="API key a client source writes with; NULL when it has none",
    )
    app_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Reverse-domain name of the app a client source belongs to, as the app claims it",
    )
    app_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="Name the app gave itself; without an app_id, the name the API key had"
    )
    origin_app: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Package name or bundle id of the app the data was read from, as the sender claims it",
    )
    origin_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="Readable name of the origin app"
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
