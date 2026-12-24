"""Say why each file a bulk import could not import failed

``failed_files`` of ``activity_ingestion_jobs`` held the names of the failed files. It now holds an object for each,
with its ``name`` and its ``reason``. The names already stored keep their order and get no reason, which only the
log has.

The downgrade keeps the names and drops the reasons.

Revision ID: 1e8c5a7f3d92
Revises: 9a6e3d0b7c41
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "1e8c5a7f3d92"
down_revision: str | None = "9a6e3d0b7c41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMES_COMMENT = "Base names of the files a bulk import could not import, in order, capped"
_REASONS_COMMENT = "Name and reason of the files a bulk import could not import, in order, capped"


def _set_comment(comment: str, existing: str) -> None:
    """Change what the column says it holds.

    Args:
        comment: The new comment.
        existing: The comment it replaces.
    """
    op.alter_column(
        "activity_ingestion_jobs",
        "failed_files",
        existing_type=postgresql.JSONB(),
        existing_nullable=True,
        comment=comment,
        existing_comment=existing,
    )


def upgrade() -> None:
    """Turn each stored name into an object without a reason."""
    op.execute(
        sa.text(
            "UPDATE activity_ingestion_jobs SET failed_files = ("
            "SELECT jsonb_agg(jsonb_build_object('name', failed.name, 'reason', NULL) ORDER BY failed.position) "
            "FROM jsonb_array_elements(failed_files) WITH ORDINALITY AS failed(name, position)) "
            "WHERE jsonb_typeof(failed_files) = 'array' AND failed_files <> '[]'"
        )
    )
    _set_comment(_REASONS_COMMENT, _NAMES_COMMENT)


def downgrade() -> None:
    """Turn each object back into its name."""
    op.execute(
        sa.text(
            "UPDATE activity_ingestion_jobs SET failed_files = ("
            "SELECT jsonb_agg(failed.file -> 'name' ORDER BY failed.position) "
            "FROM jsonb_array_elements(failed_files) WITH ORDINALITY AS failed(file, position)) "
            "WHERE jsonb_typeof(failed_files) = 'array' AND failed_files <> '[]'"
        )
    )
    _set_comment(_NAMES_COMMENT, _REASONS_COMMENT)
