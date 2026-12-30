"""Keep the name an app gave itself apart from the user's label of a health data source

``health_data_sources`` gains ``app_name``. The ``name`` of an app's source was the name the app gave itself until the
user changed it, so it moves to ``app_name`` and the source has no label. The ``name`` of an API key's source stays:
nothing tells whether it is still the key's name. The moved rows get their ``updated_at`` stamped and their ``version``
moved, because ``name`` is a field a client edits.

The downgrade puts ``app_name`` back in ``name`` where the user has no label, and drops the column.

Revision ID: 7a1c4e9d52b8
Revises: 2f9b6d40e7c1
Create Date: 2026-12-29 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7a1c4e9d52b8"
down_revision: str | None = "2f9b6d40e7c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "health_data_sources"
_CONSTRAINT = "ck_health_data_sources_app_name_client"


def upgrade() -> None:
    """Add the column and move the names of the apps to it."""
    op.add_column(
        _TABLE,
        sa.Column(
            "app_name",
            sa.String(length=100),
            nullable=True,
            comment="Name the app gave itself; without an app_id, the name the API key had",
        ),
    )
    op.execute(
        "UPDATE health_data_sources SET app_name = name, name = NULL, version = version + 1, updated_at = now() "
        "WHERE app_id IS NOT NULL AND name IS NOT NULL"
    )
    op.create_check_constraint(_CONSTRAINT, _TABLE, "app_name IS NULL OR kind = 'client'")


def downgrade() -> None:
    """Put the names back and drop the column."""
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.execute(
        "UPDATE health_data_sources SET name = app_name, version = version + 1, updated_at = now() "
        "WHERE name IS NULL AND app_name IS NOT NULL"
    )
    op.drop_column(_TABLE, "app_name")
