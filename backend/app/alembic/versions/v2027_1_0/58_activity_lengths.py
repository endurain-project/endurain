"""Add the pool lengths of lap swims, and the pool, the count and the stroke of each swim

Adds ``activity_lengths``: the lengths a file records, each with its time, strokes and stroke. Adds to ``activities``
what sums them up: ``pool_length``, ``pool_length_unit``, ``length_count`` and ``swim_stroke``, NULL for every other
activity. A data migration (id 31) reads both from the retained files of the lap swims stored before, with the API open.
It is registered pending when a lap swim or a multisport activity references a retained file, and executed on a database
without any, such as a new install or one upgraded from v0.21, whose reprocess (row 15) stores them with the other
values it reads.

The downgrade deletes the migration row, then drops the table and the columns.

Revision ID: 8c2f6a1e5b94
Revises: 4e7a2c9f1d63
Create Date: 2026-12-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8c2f6a1e5b94"
down_revision: str | None = "4e7a2c9f1d63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that reads the lengths of the stored lap swims from their files.
_LENGTHS_MIGRATION_ID = 31


def upgrade() -> None:
    """Create the lengths table, add the swim columns and register the data migration that fills them."""
    op.create_table(
        "activity_lengths",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("activity_id", sa.Uuid(), nullable=False, comment="Activity the length belongs to"),
        sa.Column("number", sa.Integer(), nullable=False, comment="Place of the length in the swim, from 1"),
        sa.Column(
            "lap_number",
            sa.Integer(),
            nullable=True,
            comment="Place of its lap in the activity's laps by start time, from 1; NULL when the file records no laps",
        ),
        sa.Column(
            "duration",
            sa.Numeric(precision=20, scale=10),
            nullable=True,
            comment="Timed seconds of the length; NULL when the file gives none",
        ),
        sa.Column("strokes", sa.Integer(), nullable=True, comment="Strokes of the length; NULL when not recorded"),
        sa.Column(
            "swim_stroke",
            sa.SmallInteger(),
            nullable=True,
            comment="FIT swim_stroke code of the stroke swum; NULL when not recorded",
        ),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activity_lengths_activity_id", "activity_lengths", ["activity_id"])
    op.add_column(
        "activities",
        sa.Column(
            "pool_length",
            sa.DECIMAL(precision=20, scale=10),
            nullable=True,
            comment="Length of the pool of a lap swim (m); NULL when not recorded",
        ),
    )
    op.add_column(
        "activities",
        sa.Column(
            "pool_length_unit",
            sa.SmallInteger(),
            nullable=True,
            comment="Unit the pool is measured in: 1 - metres, 2 - yards; NULL when not recorded",
        ),
    )
    op.add_column(
        "activities",
        sa.Column(
            "length_count",
            sa.Integer(),
            nullable=True,
            comment="Pool lengths swum, rests left out; NULL unless the file times each of them",
        ),
    )
    op.add_column(
        "activities",
        sa.Column(
            "swim_stroke",
            sa.SmallInteger(),
            nullable=True,
            comment="FIT swim_stroke code of a lap swim, 5 (mixed) for several strokes; NULL when not recorded",
        ),
    )
    # 8 is a lap swim, 48 a multisport activity, whose legs may be lap swims.
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Read the pool lengths of the lap swims stored before them from their files', "
            "NOT EXISTS (SELECT 1 FROM activities WHERE activity_type IN (8, 48) AND file_id IS NOT NULL)"
        ).bindparams(id=_LENGTHS_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row, then drop the swim columns and the lengths table."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_LENGTHS_MIGRATION_ID))
    op.drop_column("activities", "swim_stroke")
    op.drop_column("activities", "length_count")
    op.drop_column("activities", "pool_length_unit")
    op.drop_column("activities", "pool_length")
    op.drop_index("ix_activity_lengths_activity_id", table_name="activity_lengths")
    op.drop_table("activity_lengths")
