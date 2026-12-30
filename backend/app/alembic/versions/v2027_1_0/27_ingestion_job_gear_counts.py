"""Record the gear a bulk import created from its export

A bulk import of an export that holds gear imports it before the activities. ``gear_created``, ``gear_skipped``,
``components_created`` and ``components_skipped`` record on the job what that step did, and a job whose
``gear_created`` is set does not run it again. The four are nullable: they are empty for a job whose format imports no
gear, until the step has run, and for an import that ran before this revision.

The downgrade drops the four columns.

Revision ID: 8b3d6f0a2c51
Revises: 5c8e1f3a7b94
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8b3d6f0a2c51"
down_revision: str | None = "5c8e1f3a7b94"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = {
    "gear_created": "Gear a bulk import created from its export; NULL until its gear step has run",
    "gear_skipped": "Rows of the export's gear files that created no gear",
    "components_created": "Gear components a bulk import created from its export",
    "components_skipped": "Rows of the export's components file that created no component",
}


def upgrade() -> None:
    """Add the gear and component counts of a bulk import."""
    for name, comment in _COLUMNS.items():
        op.add_column("activity_ingestion_jobs", sa.Column(name, sa.Integer(), nullable=True, comment=comment))


def downgrade() -> None:
    """Drop the gear and component counts."""
    for name in reversed(_COLUMNS):
        op.drop_column("activity_ingestion_jobs", name)
