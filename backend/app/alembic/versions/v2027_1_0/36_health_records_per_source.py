"""Keep a day's weight, water and sleep from each source

``health_weight``, ``health_water`` and ``health_sleep`` gain ``data_source_id`` and hold one row per user, date and
source instead of one per user and date, as ``health_steps`` does since ``5d2f8b6a1c74``. An existing row belongs to
the source its ``source`` names; one that names neither ``manual`` nor ``garmin`` becomes manual, and a night with a
Garmin Connect sleep id is Garmin Connect's whatever its ``source`` says. Every row gets its ``updated_at`` stamped, so
``/sync`` sends it again with its source. No ``version`` moves: nothing a client can edit changes.

The downgrade keeps one row per user and date, of the first source in the default order (manual, then Garmin Connect,
then the API keys' in the order they were created), and **loses the others**.

Revision ID: 7a3e9c5d2b86
Revises: 5d2f8b6a1c74
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7a3e9c5d2b86"
down_revision: str | None = "5d2f8b6a1c74"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = sa.table(
    "health_data_sources", sa.column("id"), sa.column("user_id"), sa.column("kind"), sa.column("created_at")
)
#: Each table with what its rows hold.
_TABLES = (("health_weight", "weight"), ("health_water", "water intake"), ("health_sleep", "sleep"))


def _records(table: str) -> sa.TableClause:
    """Return the columns of a records table the revision reads and writes."""
    names = ["id", "user_id", "date", "source", "data_source_id", "updated_at"]
    if table == "health_sleep":
        names.append("garminconnect_sleep_id")
    return sa.table(table, *(sa.column(name) for name in names))


def _kind(records: sa.TableClause) -> sa.Case[str]:
    """Return the kind of the source that wrote a row."""
    is_garmin = records.c.source == "garmin"
    if records.name == "health_sleep":
        is_garmin |= records.c.garminconnect_sleep_id.is_not(None)
    return sa.case((is_garmin, "garmin"), else_="manual")


def upgrade() -> None:
    """Give every weight, water and sleep row its source, and allow one row per source and day."""
    for table, noun in _TABLES:
        records = _records(table)
        used = sa.select(records.c.user_id, _kind(records).label("kind")).distinct().subquery()
        op.execute(
            postgresql.insert(_SOURCES)
            .from_select(["id", "user_id", "kind"], sa.select(sa.func.gen_random_uuid(), used.c.user_id, used.c.kind))
            .on_conflict_do_nothing(
                index_elements=["user_id", "kind"], index_where=sa.text("kind IN ('manual', 'garmin')")
            )
        )
        op.add_column(
            table, sa.Column("data_source_id", sa.Uuid(), nullable=True, comment=f"Data source that wrote the {noun}")
        )
        # Before the update, which would otherwise write the constraint's index again for every row.
        op.drop_constraint(f"uq_{table}_user_date", table, type_="unique")
        op.execute(
            sa.update(records)
            .where(_SOURCES.c.user_id == records.c.user_id, _SOURCES.c.kind == _kind(records))
            .values(data_source_id=_SOURCES.c.id, source=_SOURCES.c.kind, updated_at=sa.func.now())
        )
        op.alter_column(table, "data_source_id", nullable=False)
        op.create_foreign_key(
            f"{table}_data_source_id_fkey",
            table,
            "health_data_sources",
            ["data_source_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_{table}_data_source_id", table, ["data_source_id"])
        op.create_unique_constraint(f"uq_{table}_user_date_source", table, ["user_id", "date", "data_source_id"])


def downgrade() -> None:
    """Keep the first source's row of each day."""
    default_order = sa.case({"manual": 1, "garmin": 2, "client": 3}, value=_SOURCES.c.kind)
    for table, _ in reversed(_TABLES):
        records = _records(table)
        ranked = (
            sa.select(
                records.c.id,
                sa.func.row_number()
                .over(
                    partition_by=[records.c.user_id, records.c.date],
                    order_by=[default_order, _SOURCES.c.created_at, _SOURCES.c.id],
                )
                .label("position"),
            )
            .join(_SOURCES, _SOURCES.c.id == records.c.data_source_id)
            .subquery()
        )
        op.execute(sa.delete(records).where(records.c.id.in_(sa.select(ranked.c.id).where(ranked.c.position > 1))))
        op.drop_constraint(f"uq_{table}_user_date_source", table, type_="unique")
        op.create_unique_constraint(f"uq_{table}_user_date", table, ["user_id", "date"])
        op.drop_index(f"ix_{table}_data_source_id", table_name=table)
        op.drop_constraint(f"{table}_data_source_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "data_source_id")
