"""Let an activity hide its calories from others, and a user hide them by default

``activities.hide_calories`` withholds an activity's calories, and the method that gave them, from everyone but its
owner, as ``hide_hr`` does its heart rate: an estimate from the activity type's metabolic equivalent gives away the
owner's weight. ``users_privacy_settings.hide_activity_calories`` is the value a new activity of the user takes. Both
start false, so every calorie value that was visible stays visible until its owner hides it.

The columns are added with a server default of false, which fills the existing rows, and the default is dropped
afterwards, as on every other hide column: the application sets the value of each row it writes.

The downgrade drops both columns.

Revision ID: 8e4a1d6c2f95
Revises: 5d2f8b7a1c64
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8e4a1d6c2f95"
down_revision: str | None = "5d2f8b7a1c64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each new column: its table, its name and its comment.
_COLUMNS = (
    ("activities", "hide_calories", "Hide activity calories"),
    ("users_privacy_settings", "hide_activity_calories", "Hide activity calories"),
)


def upgrade() -> None:
    """Add ``activities.hide_calories`` and ``users_privacy_settings.hide_activity_calories``, false for every row."""
    for table, column, comment in _COLUMNS:
        op.add_column(
            table, sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false(), comment=comment)
        )
        op.alter_column(table, column, existing_type=sa.Boolean(), existing_nullable=False, server_default=None)


def downgrade() -> None:
    """Drop both columns."""
    for table, column, _comment in _COLUMNS:
        op.drop_column(table, column)
