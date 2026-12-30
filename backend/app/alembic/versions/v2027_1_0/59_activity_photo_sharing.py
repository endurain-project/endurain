"""Add the switch that hides an activity's photos from others, and where and when each photo was taken

Adds ``hide_photos`` to ``activities``, ``hide_activity_photos`` to ``users_privacy_settings`` and
``default_hide_activity_photos`` to ``server_settings``. Only the owner of an activity could see its photos so far, so
the photos of every stored activity start hidden, as do those of the next activities of the accounts there are. The
default of a new account is off, as it is for everything else an activity can hide.

Adds ``latitude``, ``longitude`` and ``taken_at`` to ``activity_media``, NULL for the photos stored before: their files
hold no metadata to read them from.

The downgrade drops the columns.

Revision ID: a3d94f7c1b28
Revises: 8c2f6a1e5b94
Create Date: 2026-12-30 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3d94f7c1b28"
down_revision: str | None = "8c2f6a1e5b94"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The columns whose stored rows hide the photos: the table, the column and its comment.
_HIDDEN_FOR_STORED_ROWS = (
    ("activities", "hide_photos", "Hide activity photos"),
    ("users_privacy_settings", "hide_activity_photos", "Hide activity photos"),
)


def upgrade() -> None:
    """Add the switches, on for the rows there are, and the columns of a photo's place and time."""
    for table, name, comment in _HIDDEN_FOR_STORED_ROWS:
        op.add_column(table, sa.Column(name, sa.Boolean(), server_default=sa.true(), nullable=False, comment=comment))
        # The default only fills the stored rows; the application gives every new row its value.
        op.alter_column(table, name, server_default=None)
    op.add_column(
        "server_settings",
        sa.Column(
            "default_hide_activity_photos",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Whether a new account hides photos from others (true - yes, false - no)",
        ),
    )
    op.add_column(
        "activity_media",
        sa.Column(
            "latitude",
            sa.Double(),
            nullable=True,
            comment="Latitude the photo was taken at, in degrees; NULL when its file did not say",
        ),
    )
    op.add_column(
        "activity_media",
        sa.Column(
            "longitude",
            sa.Double(),
            nullable=True,
            comment="Longitude the photo was taken at, in degrees; NULL when its file did not say",
        ),
    )
    op.add_column(
        "activity_media",
        sa.Column(
            "taken_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the photo was taken; NULL when its file did not say",
        ),
    )


def downgrade() -> None:
    """Drop the columns."""
    for name in ("taken_at", "longitude", "latitude"):
        op.drop_column("activity_media", name)
    op.drop_column("server_settings", "default_hide_activity_photos")
    for table, name, _comment in reversed(_HIDDEN_FOR_STORED_ROWS):
        op.drop_column(table, name)
