"""Record what each bulk import touched, so an import can be reviewed and undone

Adds ``activity_ingestion_job_items``: one row per activity, gear or gear component a bulk import touched, with what
it did to it. A row goes with the thing it names and with its job. Nothing is migrated: an import that ran before this
revision left no record of what it created, so it has no items and cannot be undone.

The downgrade drops the table, losing the record of every import.

Revision ID: 9a6e3d0b7c41
Revises: 4b9d1f6c2e85
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9a6e3d0b7c41"
down_revision: str | None = "4b9d1f6c2e85"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the items of bulk imports."""
    op.create_table(
        "activity_ingestion_job_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False, comment="Bulk import that touched the item"),
        sa.Column("outcome", sa.String(length=16), nullable=False, comment="created | attached | replaced | regrouped"),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            nullable=True,
            comment="Activity the item names; one of the three ids is set",
        ),
        sa.Column("gear_id", sa.Uuid(), nullable=True, comment="Gear the item names"),
        sa.Column("component_id", sa.Uuid(), nullable=True, comment="Gear component the item names"),
        sa.CheckConstraint(
            "num_nonnulls(activity_id, gear_id, component_id) = 1", name="ck_activity_ingestion_job_items_one_target"
        ),
        sa.CheckConstraint(
            "outcome IN ('created', 'attached', 'replaced', 'regrouped')",
            name="ck_activity_ingestion_job_items_outcome",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["activity_ingestion_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["gear_id"], ["gear.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["component_id"], ["gear_components.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_id", "job_id", name="uq_activity_ingestion_job_items_activity_job"),
        sa.UniqueConstraint("gear_id", "job_id", name="uq_activity_ingestion_job_items_gear_job"),
        sa.UniqueConstraint("component_id", "job_id", name="uq_activity_ingestion_job_items_component_job"),
    )
    op.create_index("ix_activity_ingestion_job_items_job_id_id", "activity_ingestion_job_items", ["job_id", "id"])


def downgrade() -> None:
    """Drop the items of bulk imports."""
    op.drop_index("ix_activity_ingestion_job_items_job_id_id", table_name="activity_ingestion_job_items")
    op.drop_table("activity_ingestion_job_items")
