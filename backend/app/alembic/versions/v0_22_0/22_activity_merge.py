"""Queue the merge of the activities of one effort stored before v0.22

v0.22 attaches a recording of an effort its owner already has to the activity they have; two recordings stored before
it stay two activities. The upgrade registers the data migration that merges them (id 16), pending when there are
activities and executed on a database without any, such as a new install, which has nothing to merge; it runs once
the reprocess (id 15) is executed. The downgrade deletes the row; activities already merged stay merged.

Revision ID: c3d8f1a6b2e9
Revises: e6b3f9a1c4d7
Create Date: 2026-12-06 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d8f1a6b2e9"
down_revision: str | None = "e6b3f9a1c4d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The ``migrations`` row of the merge data migration.
_MERGE_MIGRATION_ID = 16


def upgrade() -> None:
    """Register the merge data migration."""
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.22.0', 'Merge the activities of one effort stored apart before v0.22', "
            "NOT EXISTS (SELECT 1 FROM activities)"
        ).bindparams(id=_MERGE_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the merge data migration row."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_MERGE_MIGRATION_ID))
