"""Draw the stored map thumbnails in the colours of their sports

A map thumbnail now draws its route in the colour of its sport, and a multisport activity's one line per leg in the
leg's colour. The thumbnails stored before were drawn in one colour, so a data migration (id 20) draws each of them
again in place, with the API open: an old thumbnail is only the wrong colour until then. The migration is registered
pending when an activity has a thumbnail, and executed on a database without any, such as a new install.

No schema change. The downgrade deletes the migration row.

Revision ID: ec063b789c97
Revises: 565e01f0f74e
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "ec063b789c97"
down_revision: str | None = "565e01f0f74e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that draws the stored thumbnails again.
_THUMBNAIL_COLORS_MIGRATION_ID = 20


def upgrade() -> None:
    """Register the data migration that draws the stored thumbnails again."""
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Draw the stored map thumbnails in the colours of their sports', "
            "NOT EXISTS (SELECT 1 FROM activities WHERE map_thumbnail_path IS NOT NULL)"
        ).bindparams(id=_THUMBNAIL_COLORS_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_THUMBNAIL_COLORS_MIGRATION_ID))
