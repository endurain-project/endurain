"""Store the login photo as a square WebP

A login photo is now stored as ``login.webp``, cropped to its centred square of at most 1000 pixels a side. A data
migration (id 21) converts the photo stored as ``login.png`` at startup. The migration is registered pending when a
login photo is set, and executed when none is, such as on a new install.

No schema change. The downgrade deletes the migration row.

Revision ID: b7d41e9a3c62
Revises: ec063b789c97
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d41e9a3c62"
down_revision: str | None = "ec063b789c97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that converts the stored login photo.
_LOGIN_PHOTO_WEBP_MIGRATION_ID = 21


def upgrade() -> None:
    """Register the data migration that converts the stored login photo."""
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Store the login photo as a square WebP', "
            "NOT EXISTS (SELECT 1 FROM server_settings WHERE login_photo_set)"
        ).bindparams(id=_LOGIN_PHOTO_WEBP_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_LOGIN_PHOTO_WEBP_MIGRATION_ID))
