"""SQLAlchemy ORM model for training zone sets."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class TrainingZoneSet(Base):
    """One athlete's choice of zones for one kind and one sport, or all sports.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Foreign key to the users table.
        kind: What the zones divide (a ``ZoneKind`` value).
        sport: The sport it is specific to (a ``TrainingSport`` value), or ``None`` for all sports.
        method: How the edges are read (a ``ZoneMethod`` value).
        edges_percent: The edges between neighbouring zones, in whole percent of the method's anchor.
        version: Optimistic-concurrency counter, surfaced to clients as the ETag.
    """

    __tablename__ = "training_zone_sets"
    __table_args__ = (
        CheckConstraint("kind IN ('heart_rate', 'power', 'pace')", name="ck_training_zone_sets_kind"),
        CheckConstraint(
            "method IN ('percent_max_hr', 'percent_hrr', 'percent_threshold_hr', 'percent_ftp', "
            "'percent_threshold_pace', 'percent_css')",
            name="ck_training_zone_sets_method",
        ),
        Index(
            "uq_training_zone_sets_sport",
            "user_id",
            "kind",
            "sport",
            unique=True,
            postgresql_where=text("sport IS NOT NULL"),
        ),
        Index(
            "uq_training_zone_sets_all_sports",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("sport IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the zone set belongs to",
    )
    kind: Mapped[str] = mapped_column(
        String(length=16),
        nullable=False,
        comment="What the zones divide (heart_rate, power, pace)",
    )
    sport: Mapped[str | None] = mapped_column(
        String(length=32),
        nullable=True,
        comment="Sport the zone set is specific to; NULL for all sports",
    )
    method: Mapped[str] = mapped_column(
        String(length=32),
        nullable=False,
        comment=(
            "How the edges are read (percent_max_hr, percent_hrr, percent_threshold_hr, percent_ftp, "
            "percent_threshold_pace, percent_css)"
        ),
    )
    edges_percent: Mapped[list[int]] = mapped_column(
        ARRAY(Integer),
        nullable=False,
        comment="Zone edges as whole percentages of the method's anchor",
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
