"""Keep an activity's description and private notes as written

An activity's text was stored as escaped HTML (``&gt; quote`` for the Markdown ``> quote``). It is now stored as
written, less the HTML that is not allowed. A data migration (id 27) gives the stored text its characters back at
startup. The migration is registered pending when a stored text holds an escaped character, and executed when none does,
such as on a new install.

No schema change. The downgrade deletes the migration row and keeps the text, which the former version renders too.

Revision ID: 2f9b7e4c6d18
Revises: 8b3d6f0a2c51
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2f9b7e4c6d18"
down_revision: str | None = "8b3d6f0a2c51"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the data migration that rewrites the stored text.
_ACTIVITY_TEXT_MIGRATION_ID = 27


def upgrade() -> None:
    """Register the data migration that rewrites the stored activity text."""
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v2027.1.0', 'Keep the description and private notes of the activities as written', "
            "NOT EXISTS (SELECT 1 FROM activities "
            "WHERE description ~ '&(amp|gt|lt|nbsp);' OR private_notes ~ '&(amp|gt|lt|nbsp);')"
        ).bindparams(id=_ACTIVITY_TEXT_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the data migration row."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_ACTIVITY_TEXT_MIGRATION_ID))
