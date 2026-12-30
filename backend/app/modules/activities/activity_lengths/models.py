"""Activity lengths models."""

import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ActivityLengths(Base):
    """A pool length swum in a lap swim; a rest is no length.

    Attributes:
        id: Primary key.
        activity_id: FK to activities table.
        number: The length's place in the swim, from 1.
        lap_number: The place of its lap in the activity's laps, from 1.
        duration: Timed seconds of the length.
        strokes: Strokes of the length.
        swim_stroke: The stroke swum, a stored ``SwimStroke``.
    """

    __tablename__ = "activity_lengths"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        index=True,
        comment="Activity the length belongs to",
    )
    number: Mapped[int] = mapped_column(comment="Place of the length in the swim, from 1")
    lap_number: Mapped[int | None] = mapped_column(
        comment="Place of its lap in the activity's laps by start time, from 1; NULL when the file records no laps"
    )
    duration: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=20, scale=10), comment="Timed seconds of the length; NULL when the file gives none"
    )
    strokes: Mapped[int | None] = mapped_column(comment="Strokes of the length; NULL when not recorded")
    swim_stroke: Mapped[int | None] = mapped_column(
        SmallInteger, comment="FIT swim_stroke code of the stroke swum; NULL when not recorded"
    )
