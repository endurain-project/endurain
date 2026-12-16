"""User default gear database models."""

import uuid

from sqlalchemy import ForeignKey, Index, SmallInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base


class UsersDefaultGear(Base):
    """A user's default gear settings: the gear a new activity of each type gets.

    Attributes:
        id: Primary key, a random UUID.
        user_id: The user the settings belong to.
        assignments: The default gear of each activity type, one row per gear.
        version: Optimistic-concurrency counter.
    """

    __tablename__ = "users_default_gear"
    __table_args__ = (UniqueConstraint("user_id", name="uq_users_default_gear_user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the default gear belongs",
    )
    assignments: Mapped[list[UsersDefaultGearAssignment]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: (UsersDefaultGearAssignment.activity_type, UsersDefaultGearAssignment.gear_id),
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


class UsersDefaultGearAssignment(Base):
    """One gear a new activity of a type gets by default.

    Attributes:
        id: Primary key, a random UUID.
        default_gear_id: The settings the row belongs to; the row goes with them.
        activity_type: The activity type, a stored ``ActivityType``.
        gear_id: The gear; the row goes with it.
    """

    __tablename__ = "users_default_gear_assignments"

    # The unique constraint serves a user's settings; the index serves the deletion of a gear.
    __table_args__ = (
        UniqueConstraint(
            "default_gear_id", "activity_type", "gear_id", name="uq_users_default_gear_assignments_type_gear"
        ),
        Index("ix_users_default_gear_assignments_gear_id", "gear_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    default_gear_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users_default_gear.id", ondelete="CASCADE"),
        nullable=False,
        comment="Default gear settings the assignment belongs to",
    )
    activity_type: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="Activity type a new activity of which gets the gear",
    )
    gear_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gear.id", ondelete="CASCADE"),
        nullable=False,
        comment="Gear a new activity of the type gets",
    )
