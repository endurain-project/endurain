"""Add ``activity_heatmap_tracks`` and queue the backfill of the tracks of stored samples

``activity_heatmap_tracks`` holds, for each ``activity_samples`` row with positions, the cells its activity adds to its
owner's heatmap: one row per Web Mercator zoom from 0 to 16, with the column and row of every cell of that zoom's grid
the route passes through, and their bounding box. A single row at zoom 16 with empty arrays and no bounding box marks
samples with fewer than two usable positions. The foreign key to ``activity_samples`` deletes a track with its samples.
Each array column is stored with ``lz4`` compression.

A track is written with its samples from now on, including by the v0.22 reprocess of the activities stored before
v0.22. The upgrade registers the data migration that builds the tracks of the samples already stored without one (id
18), which only a v0.22 beta stored: pending when a samples row has positions, executed otherwise, such as on a new
install or an upgrade from v0.21. The downgrade drops the table and deletes the row; the tracks are derived data and
are built again.

Revision ID: 9afd65316723
Revises: 4dd2f2f9eaa0
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "9afd65316723"
down_revision: str | None = "4dd2f2f9eaa0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "activity_heatmap_tracks"

#: The ``migrations`` row of the heatmap track backfill.
_BACKFILL_MIGRATION_ID = 18

#: The cell columns with their comment.
_CELL_COLUMNS: tuple[tuple[str, str], ...] = (
    ("cell_x", "Column of each grid cell the route passes through"),
    ("cell_y", "Row of each grid cell the route passes through"),
)

#: The bounding-box columns with their comment.
_BOX_COLUMNS: tuple[tuple[str, str], ...] = (
    ("min_x", "Smallest column; NULL for a track with no cells"),
    ("max_x", "Largest column; NULL for a track with no cells"),
    ("min_y", "Smallest row; NULL for a track with no cells"),
    ("max_y", "Largest row; NULL for a track with no cells"),
)


def upgrade() -> None:
    """Create ``activity_heatmap_tracks`` with lz4 cell columns and register the backfill data migration."""
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity whose samples the track is derived from",
        ),
        sa.Column(
            "zoom",
            sa.Integer(),
            nullable=False,
            comment="Web Mercator zoom of the grid the cells belong to",
        ),
        *(
            sa.Column(name, postgresql.ARRAY(sa.Integer()), nullable=False, comment=comment)
            for name, comment in _CELL_COLUMNS
        ),
        *(sa.Column(name, sa.Integer(), nullable=True, comment=comment) for name, comment in _BOX_COLUMNS),
        sa.UniqueConstraint("activity_id", "zoom", name=f"uq_{_TABLE}_activity_id_zoom"),
        sa.CheckConstraint("cardinality(cell_x) = cardinality(cell_y)", name=f"ck_{_TABLE}_cells_len"),
        sa.CheckConstraint(
            "(cardinality(cell_x) = 0) = (min_x IS NULL) AND (min_x IS NULL) = (max_x IS NULL) "
            "AND (min_x IS NULL) = (min_y IS NULL) AND (min_x IS NULL) = (max_y IS NULL)",
            name=f"ck_{_TABLE}_bbox_with_cells",
        ),
        sa.CheckConstraint("min_x <= max_x AND min_y <= max_y", name=f"ck_{_TABLE}_bbox_order"),
    )
    for column, _ in _CELL_COLUMNS:
        op.execute(sa.text(f"ALTER TABLE {_TABLE} ALTER COLUMN {column} SET COMPRESSION lz4"))
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.22.0', 'Build the heatmap tracks of the activity samples stored without one', "
            "NOT EXISTS (SELECT 1 FROM activity_samples WHERE latitude IS NOT NULL)"
        ).bindparams(id=_BACKFILL_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the backfill data migration row and drop ``activity_heatmap_tracks``."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_BACKFILL_MIGRATION_ID))
    op.drop_table(_TABLE)
