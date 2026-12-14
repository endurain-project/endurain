"""Record where each activity's calories came from

``activities.calories_method`` says whether an activity's calories were recorded by its file or provider (1) or
estimated from its average power (2), its average heart rate (3) or its type's metabolic equivalent (4); it is NULL
for an activity without calories. Every activity that has calories before the upgrade took them from its source, so
the upgrade marks them recorded. The estimates are made after the upgrade, by the calorie backfill.

The downgrade drops the column and the estimated calories with it, so a downgraded activity holds only recorded
calories, as before the upgrade.

Revision ID: 5d2f8b7a1c64
Revises: c04c1a80a2ee
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5d2f8b7a1c64"
down_revision: str | None = "c04c1a80a2ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The stored ``CaloriesMethod`` of calories a file or a provider recorded.
_RECORDED = 1


def upgrade() -> None:
    """Add ``calories_method`` and mark the calories every activity has as recorded."""
    op.add_column(
        "activities",
        sa.Column(
            "calories_method",
            sa.SmallInteger(),
            nullable=True,
            comment=(
                "Where calories came from: 1 - recorded, 2 - power, 3 - heart rate, 4 - MET; NULL without calories"
            ),
        ),
    )
    op.execute(
        sa.text("UPDATE activities SET calories_method = :recorded WHERE calories IS NOT NULL").bindparams(
            recorded=_RECORDED
        )
    )


def downgrade() -> None:
    """Clear the estimated calories and drop ``calories_method``."""
    op.execute(
        sa.text("UPDATE activities SET calories = NULL WHERE calories_method <> :recorded").bindparams(
            recorded=_RECORDED
        )
    )
    op.drop_column("activities", "calories_method")
