"""Activity climbs models."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ActivityClimbs(Base):
    """A climb of a climbing session: one route or boulder problem tried once.

    Attributes:
        id: Primary key.
        activity_id: FK to activities table.
        start_time: When the climb started.
        duration: Timed seconds of the climb.
        grade_scale: The FIT code of the scale the grade is on.
        grade_code: The FIT code of the grade within its scale.
        completed: Whether the climb was completed.
        sent: Whether the climb was sent.
        falls: Falls during the climb.
    """

    __tablename__ = "activity_climbs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        index=True,
        comment="Activity the climb belongs to",
    )
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="When the climb started")
    duration: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=20, scale=10), comment="Timed seconds of the climb; NULL when the file gives none"
    )
    grade_scale: Mapped[int | None] = mapped_column(
        SmallInteger, comment="FIT climb_grading_scale code of the grade's scale; NULL when unknown"
    )
    grade_code: Mapped[int | None] = mapped_column(
        SmallInteger, comment="FIT code of the grade within its scale; NULL when ungraded"
    )
    completed: Mapped[bool | None] = mapped_column(comment="Whether the climb was completed; NULL when not recorded")
    sent: Mapped[bool | None] = mapped_column(comment="Whether the climb was sent; NULL when not recorded")
    falls: Mapped[int | None] = mapped_column(comment="Falls during the climb; NULL when not recorded")
