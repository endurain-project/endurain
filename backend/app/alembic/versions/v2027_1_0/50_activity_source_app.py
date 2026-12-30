"""Record which app sent an activity, and which app it relayed the recording for

``activity_sources`` gains ``app_id`` and ``app_name``, the app that sent the activity as its credential tells it, and
``origin_app`` and ``origin_name``, the app the sender says recorded it. ``activity_ingestion_jobs`` gains the same
four, because the worker that parses an upload has only the job. Nothing tells which app sent the activities that
exist, so they stay null. No column has a default, so PostgreSQL rewrites no row.

The downgrade drops them.

Revision ID: 6e8b30f2c9d7
Revises: d41c7a9e5f20
Create Date: 2026-12-28 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6e8b30f2c9d7"
down_revision: str | None = "d41c7a9e5f20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("activity_sources", "activity_ingestion_jobs")
#: Each column with its length and comment.
_COLUMNS: tuple[tuple[str, int, str], ...] = (
    ("app_id", 255, "Reverse-domain name of the app that sent the activity, as the app claims it"),
    ("app_name", 100, "Name the app gave itself; without an app_id, the name of the API key"),
    ("origin_app", 255, "Package name or bundle id of the app that recorded the activity, as the sender claims it"),
    ("origin_name", 100, "Readable name of the app that recorded the activity, as the sender claims it"),
)


def upgrade() -> None:
    """Add the columns to both tables."""
    for table in _TABLES:
        for name, length, comment in _COLUMNS:
            op.add_column(table, sa.Column(name, sa.String(length=length), nullable=True, comment=comment))


def downgrade() -> None:
    """Drop the columns from both tables."""
    for table in reversed(_TABLES):
        for name, _length, _comment in reversed(_COLUMNS):
            op.drop_column(table, name)
