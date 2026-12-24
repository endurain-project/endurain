"""Say what a bulk import did with an export's health records, and undo it

``activity_ingestion_jobs`` gains ``health_records``: for each kind of health record its export holds, how many days
the import created, completed, left as they were and skipped, and how many files it could not read.
``activity_ingestion_job_items`` can name a steps, weight or sleep record, so undoing an import deletes the ones it
created.

The downgrade drops the counts, and the items that name a health record with them.

Revision ID: e8a5c2f71d64
Revises: 2b6f8d3c9e51
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e8a5c2f71d64"
down_revision: str | None = "2b6f8d3c9e51"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ITEMS = "activity_ingestion_job_items"
_ONE_TARGET = "ck_activity_ingestion_job_items_one_target"
_TARGETS = "activity_id, gear_id, component_id"
#: Each table an item can name a record of, with what the record is.
_RECORDS = (("health_steps", "Steps"), ("health_weight", "Weight"), ("health_sleep", "Sleep"))


def _set_activity_comment(comment: str, existing: str) -> None:
    """Change what the activity column says about the item."""
    op.alter_column(
        _ITEMS,
        "activity_id",
        existing_type=sa.Uuid(),
        existing_nullable=True,
        comment=comment,
        existing_comment=existing,
    )


def upgrade() -> None:
    """Add the counts, and the health records an item can name."""
    op.add_column(
        "activity_ingestion_jobs",
        sa.Column(
            "health_records",
            postgresql.JSONB(),
            nullable=True,
            comment="What a bulk import did with each kind of health record; NULL until its health step has run",
        ),
    )
    for table, noun in _RECORDS:
        op.add_column(
            _ITEMS, sa.Column(f"{table}_id", sa.Uuid(), nullable=True, comment=f"{noun} record the item names")
        )
        op.create_foreign_key(f"{_ITEMS}_{table}_id_fkey", _ITEMS, table, [f"{table}_id"], ["id"], ondelete="CASCADE")
        op.create_unique_constraint(f"uq_{_ITEMS}_{table}_job", _ITEMS, [f"{table}_id", "job_id"])
    op.drop_constraint(_ONE_TARGET, _ITEMS, type_="check")
    op.create_check_constraint(
        _ONE_TARGET, _ITEMS, f"num_nonnulls({_TARGETS}, {', '.join(f'{table}_id' for table, _ in _RECORDS)}) = 1"
    )
    _set_activity_comment(
        "Activity the item names; one of the six ids is set", "Activity the item names; one of the three ids is set"
    )


def downgrade() -> None:
    """Drop the counts, and the items that name a health record."""
    items = sa.table(_ITEMS, *(sa.column(f"{table}_id") for table, _ in _RECORDS))
    op.execute(sa.delete(items).where(sa.or_(*(column.is_not(None) for column in items.c))))
    op.drop_constraint(_ONE_TARGET, _ITEMS, type_="check")
    for table, _ in reversed(_RECORDS):
        op.drop_constraint(f"uq_{_ITEMS}_{table}_job", _ITEMS, type_="unique")
        op.drop_constraint(f"{_ITEMS}_{table}_id_fkey", _ITEMS, type_="foreignkey")
        op.drop_column(_ITEMS, f"{table}_id")
    op.create_check_constraint(_ONE_TARGET, _ITEMS, f"num_nonnulls({_TARGETS}) = 1")
    _set_activity_comment(
        "Activity the item names; one of the three ids is set", "Activity the item names; one of the six ids is set"
    )
    op.drop_column("activity_ingestion_jobs", "health_records")
