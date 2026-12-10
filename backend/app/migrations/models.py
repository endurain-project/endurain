"""Migration tracking database models."""

import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class Migration(Base):
    """Tracks data migration execution state.

    Attributes:
        id: Primary key.
        name: Migration name (max 250 chars).
        description: Migration description (max 2500 chars).
        executed: Whether the migration has been executed.
    """

    __tablename__ = "migrations"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(
        String(250),
        nullable=False,
        comment="Migration name",
    )
    description: Mapped[str] = mapped_column(
        String(2500),
        nullable=False,
        comment="Migration description",
    )
    executed: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        comment="Whether the migration was executed",
    )


class LostStravaCopy(Base):
    """An activity that lost a Strava id it shared, recorded by revision ``9e3b7a2c5d18`` to be made private.

    Its data came from Strava, which only its owner sees, and it has no source that says so. The data migration row 17
    makes each private and empties the table; nothing writes it after that revision.

    Attributes:
        activity_id: The activity.
    """

    __tablename__ = "migration_lost_strava_copies"

    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Activity that lost its shared Strava id, to be made private",
    )
