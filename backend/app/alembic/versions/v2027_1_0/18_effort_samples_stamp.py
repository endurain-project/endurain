"""Stamp the samples and the efforts computed from them

Adds ``activity_samples.stored_at``, when the samples were written, and ``training_activity_efforts.samples_stored_at``,
the stamp of the samples an effort was computed from. An effort whose stamp differs from its samples' was computed from
samples that have been replaced since, and the training effort sweep settles it again. Existing samples get the time
of the upgrade; existing efforts have no stamp, so the sweep settles each of them once.

The downgrade drops both columns.

Revision ID: b1f7c3a9d5e2
Revises: 932afd5768c9
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1f7c3a9d5e2"
down_revision: str | None = "932afd5768c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the samples stamp and the stamp of the samples an effort was computed from."""
    op.add_column(
        "activity_samples",
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the samples were written; a replacement of them moves it forward",
        ),
    )
    op.add_column(
        "training_activity_efforts",
        sa.Column(
            "samples_stored_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the samples the effort was computed from were stored; NULL when they had no stored row",
        ),
    )


def downgrade() -> None:
    """Drop the effort's samples stamp and the samples stamp."""
    op.drop_column("training_activity_efforts", "samples_stored_at")
    op.drop_column("activity_samples", "stored_at")
