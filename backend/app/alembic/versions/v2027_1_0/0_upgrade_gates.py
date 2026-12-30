"""Refuse an upgrade that cannot proceed

Require the v0.22 data migrations to have finished
--------------------------------------------------

Endurain v2027.1 upgrades only from a v0.22.x install whose data migrations have all run. The v0.22 data migrations
(15-18) move each activity stored before v0.22 onto the current storage layout, merge the activities of one effort
stored apart, make private the copies that lost a shared Strava id and build the heatmap tracks; v2027.1 drops the code
and the columns they read. The upgrade therefore refuses to start while an install that holds users has one of them
pending. A fresh install holds no users and passes. The schema does not change.

The gate is the first v2027.1 revision: every revision commits on its own, so a refusal after one of them would leave
the database between releases.

Revision ID: 89816b85d583
Revises: a7d3e91c5b20
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "89816b85d583"
down_revision: str | None = "a7d3e91c5b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The data migrations a v0.22.x install must have executed.
_DATA_MIGRATIONS = (15, 16, 17, 18)


def upgrade_require_v0_22_data_migrations() -> None:
    """Refuse to continue while a v0.22 data migration has not finished on an install with users.

    Raises:
        RuntimeError: When a data migration is absent from the ``migrations`` table or not executed.
    """
    connection = op.get_bind()
    if not connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM users)")).scalar_one():
        return
    statement = sa.text("SELECT id FROM migrations WHERE executed AND id IN :ids").bindparams(
        sa.bindparam("ids", expanding=True)
    )
    executed = {migration_id for (migration_id,) in connection.execute(statement, {"ids": list(_DATA_MIGRATIONS)})}
    missing = [migration_id for migration_id in _DATA_MIGRATIONS if migration_id not in executed]
    if missing:
        raise RuntimeError(
            f"Data migrations {', '.join(str(migration_id) for migration_id in missing)} have not finished. "
            "Endurain v2027.1 upgrades only from a v0.22.x install whose data migrations have all finished. Start "
            "the latest v0.22.x release, let it run until its upgrade screen is gone and every data migration is "
            "done, then upgrade again."
        )


def downgrade_require_v0_22_data_migrations() -> None:
    """Nothing to undo: the upgrade only checks."""


def upgrade() -> None:
    """Run every step in order."""
    upgrade_require_v0_22_data_migrations()


def downgrade() -> None:
    """Undo every step, last first."""
    downgrade_require_v0_22_data_migrations()
