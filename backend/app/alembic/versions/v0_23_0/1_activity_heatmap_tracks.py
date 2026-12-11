"""Add ``activity_heatmap_tracks`` and queue the backfill of the tracks of stored samples

``activity_heatmap_tracks`` holds, for each ``activity_samples`` row with positions, the points its activity adds to
its owner's heatmap: Web Mercator pixels at zoom 16, at a fine and a coarse spacing, and the bounding box of the fine
points. A row with empty arrays and no bounding box marks samples with fewer than two usable positions. The foreign
key to ``activity_samples`` deletes a track with its samples. Each array column is stored with ``lz4`` compression.

A track is written with its samples from now on. The upgrade registers the data migration that builds the tracks of
the samples already stored (id 18): pending when a samples row has positions, executed otherwise, such as on a new
install. The downgrade drops the table and deletes the row; the tracks are derived data and are built again.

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

#: The point columns with their comment.
_POINT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("fine_x", "Horizontal Web Mercator pixel of each fine point, at zoom 16"),
    ("fine_y", "Vertical Web Mercator pixel of each fine point, at zoom 16"),
    ("coarse_x", "Horizontal Web Mercator pixel of each coarse point, at zoom 16"),
    ("coarse_y", "Vertical Web Mercator pixel of each coarse point, at zoom 16"),
)

#: The bounding-box columns with their comment.
_BOX_COLUMNS: tuple[tuple[str, str], ...] = (
    ("min_x", "Smallest fine horizontal pixel; NULL for a track with no points"),
    ("max_x", "Largest fine horizontal pixel; NULL for a track with no points"),
    ("min_y", "Smallest fine vertical pixel; NULL for a track with no points"),
    ("max_y", "Largest fine vertical pixel; NULL for a track with no points"),
)


def upgrade() -> None:
    """Create ``activity_heatmap_tracks`` with lz4 point columns and register the backfill data migration."""
    op.create_table(
        _TABLE,
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
            primary_key=True,
            comment="Activity whose samples the track is derived from",
        ),
        *(
            sa.Column(name, postgresql.ARRAY(sa.Integer()), nullable=False, comment=comment)
            for name, comment in _POINT_COLUMNS
        ),
        *(sa.Column(name, sa.Integer(), nullable=True, comment=comment) for name, comment in _BOX_COLUMNS),
        sa.CheckConstraint("cardinality(fine_x) = cardinality(fine_y)", name=f"ck_{_TABLE}_fine_len"),
        sa.CheckConstraint("cardinality(coarse_x) = cardinality(coarse_y)", name=f"ck_{_TABLE}_coarse_len"),
        sa.CheckConstraint(
            "(cardinality(fine_x) = 0) = (min_x IS NULL) AND (min_x IS NULL) = (max_x IS NULL) "
            "AND (min_x IS NULL) = (min_y IS NULL) AND (min_x IS NULL) = (max_y IS NULL)",
            name=f"ck_{_TABLE}_bbox_with_points",
        ),
        sa.CheckConstraint("min_x <= max_x AND min_y <= max_y", name=f"ck_{_TABLE}_bbox_order"),
    )
    for column, _ in _POINT_COLUMNS:
        op.execute(sa.text(f"ALTER TABLE {_TABLE} ALTER COLUMN {column} SET COMPRESSION lz4"))
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.23.0', 'Build the heatmap tracks of the activity samples stored before v0.23', "
            "NOT EXISTS (SELECT 1 FROM activity_samples WHERE latitude IS NOT NULL)"
        ).bindparams(id=_BACKFILL_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the backfill data migration row and drop ``activity_heatmap_tracks``."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_BACKFILL_MIGRATION_ID))
    op.drop_table(_TABLE)
