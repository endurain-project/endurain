"""Let an activity and a default gear setting hold several gear

``activity_gears`` holds the gear of each activity, one row per gear, and replaces ``activities.gear_id``: every
activity that had a gear keeps it as its one row. ``users_default_gear_assignments`` holds the default gear of each
activity type, one row per gear, and replaces the fifteen ``*_gear_id`` columns of ``users_default_gear``: each column
becomes a row for its activity type, the walking column one for walks and one for indoor walks, as it applied to both.
Both tables cascade with their parent and with the gear. ``activities.garminconnect_gear_id`` becomes
``garminconnect_gear_ids``, a list of every Garmin Connect gear the activity was recorded with. No ``version`` moves:
the gear each record holds is the same. An activity with gear or a Garmin Connect gear id gets its ``updated_at``
stamped, so ``/sync`` sends it again with the lists.
``gear.gear_type`` gains treadmill (9) and bike trainer (10), which its comment states.

The downgrade deletes every treadmill and bike trainer, whose types v0.22 cannot read. It then puts one gear back on
each activity and each default gear column, the one with the lowest id when there are several, and drops both tables;
the other gear is lost, and so are the defaults of the activity types that had no column. The walking column takes the
walk default first and the indoor walk default only when walks have none. An activity keeps its first Garmin Connect
gear id.

Revision ID: 5e8b2c7d1f40
Revises: a7d3e91c5b20
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5e8b2c7d1f40"
down_revision: str | None = "304dc6e88eb3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The default gear columns and the activity types each one applied to, inlined as a snapshot: a migration must not
# follow later edits to app code.
_DEFAULT_GEAR_COLUMNS: dict[str, tuple[int, ...]] = {
    "run_gear_id": (1,),
    "trail_run_gear_id": (2,),
    "virtual_run_gear_id": (3,),
    "ride_gear_id": (4,),
    "gravel_ride_gear_id": (5,),
    "mtb_ride_gear_id": (6,),
    "virtual_ride_gear_id": (7,),
    "ows_gear_id": (9,),
    "walk_gear_id": (11, 31),
    "hike_gear_id": (12,),
    "alpine_ski_gear_id": (15,),
    "nordic_ski_gear_id": (16,),
    "snowboard_gear_id": (17,),
    "tennis_gear_id": (21,),
    "windsurf_gear_id": (30,),
}

_GEAR_TYPE_COMMENTS = (
    "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf,"
    " 8 - water sports board)",
    "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf,"
    " 8 - water sports board, 9 - treadmill, 10 - bike trainer)",
)


_DEFAULT_GEAR = sa.table(
    "users_default_gear", sa.column("id", sa.Uuid()), *(sa.column(name, sa.Uuid()) for name in _DEFAULT_GEAR_COLUMNS)
)
_ASSIGNMENTS = sa.table(
    "users_default_gear_assignments",
    sa.column("id", sa.Uuid()),
    sa.column("default_gear_id", sa.Uuid()),
    sa.column("activity_type", sa.SmallInteger()),
    sa.column("gear_id", sa.Uuid()),
)


def _column_label(column: str) -> str:
    """Return the activity name a default gear column is for, as its comment words it."""
    return {"mtb_ride_gear_id": "MTB ride", "ows_gear_id": "OWS"}.get(
        column, column.removesuffix("_gear_id").replace("_", " ")
    )


def upgrade() -> None:
    """Move the gear of activities and of default gear settings to their own tables."""
    op.alter_column(
        "gear",
        "gear_type",
        existing_type=sa.Integer(),
        existing_nullable=False,
        comment=_GEAR_TYPE_COMMENTS[1],
        existing_comment=_GEAR_TYPE_COMMENTS[0],
    )

    op.create_table(
        "activity_gears",
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity the gear was used on",
        ),
        sa.Column(
            "gear_id",
            sa.Uuid(),
            sa.ForeignKey("gear.id", ondelete="CASCADE"),
            nullable=False,
            comment="Gear used on the activity",
        ),
        sa.PrimaryKeyConstraint("activity_id", "gear_id"),
    )
    op.create_index("ix_activity_gears_gear_id_activity_id", "activity_gears", ["gear_id", "activity_id"])
    op.execute(
        sa.text(
            "INSERT INTO activity_gears (activity_id, gear_id) SELECT id, gear_id FROM activities "
            "WHERE gear_id IS NOT NULL"
        )
    )
    op.add_column(
        "activities",
        sa.Column(
            "garminconnect_gear_ids",
            postgresql.ARRAY(sa.String(45)),
            nullable=False,
            server_default="{}",
            comment="Garmin Connect gear IDs the activity was recorded with, in Garmin's order",
        ),
    )
    op.execute(
        sa.text(
            "UPDATE activities SET garminconnect_gear_ids = ARRAY[garminconnect_gear_id] "
            "WHERE garminconnect_gear_id IS NOT NULL"
        )
    )
    # A synced copy of an activity holds its gear as ``gear_id`` and ``garminconnect_gear_id``; stamping it makes
    # ``/sync`` send the lists.
    op.execute(
        sa.text(
            "UPDATE activities SET updated_at = now() WHERE gear_id IS NOT NULL OR garminconnect_gear_id IS NOT NULL"
        )
    )
    op.drop_column("activities", "garminconnect_gear_id")
    op.drop_index("ix_activities_gear_id", table_name="activities")
    op.drop_column("activities", "gear_id")

    op.create_table(
        "users_default_gear_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "default_gear_id",
            sa.Uuid(),
            sa.ForeignKey("users_default_gear.id", ondelete="CASCADE"),
            nullable=False,
            comment="Default gear settings the assignment belongs to",
        ),
        sa.Column(
            "activity_type",
            sa.SmallInteger(),
            nullable=False,
            comment="Activity type a new activity of which gets the gear",
        ),
        sa.Column(
            "gear_id",
            sa.Uuid(),
            sa.ForeignKey("gear.id", ondelete="CASCADE"),
            nullable=False,
            comment="Gear a new activity of the type gets",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "default_gear_id", "activity_type", "gear_id", name="uq_users_default_gear_assignments_type_gear"
        ),
    )
    op.create_index("ix_users_default_gear_assignments_gear_id", "users_default_gear_assignments", ["gear_id"])
    for column, activity_types in _DEFAULT_GEAR_COLUMNS.items():
        for activity_type in activity_types:
            op.execute(
                _ASSIGNMENTS.insert().from_select(
                    ["id", "default_gear_id", "activity_type", "gear_id"],
                    sa.select(
                        sa.func.gen_random_uuid(),
                        _DEFAULT_GEAR.c.id,
                        sa.literal(activity_type, sa.SmallInteger()),
                        _DEFAULT_GEAR.c[column],
                    ).where(_DEFAULT_GEAR.c[column].is_not(None)),
                )
            )
        op.drop_index(f"ix_users_default_gear_{column}", table_name="users_default_gear")
        op.drop_column("users_default_gear", column)


def downgrade() -> None:
    """Delete the gear of the new types, put one gear back on each activity and default gear and drop the tables."""
    # Before the gear is put back, so an activity keeps the gear v0.22 can read. Its links and defaults cascade.
    op.execute(sa.text("DELETE FROM gear WHERE gear_type IN (9, 10)"))
    for column, activity_types in _DEFAULT_GEAR_COLUMNS.items():
        op.add_column(
            "users_default_gear",
            sa.Column(
                column,
                sa.Uuid(),
                sa.ForeignKey("gear.id", ondelete="SET NULL"),
                nullable=True,
                comment=f"Gear ID that the default {_column_label(column)} activity type belongs",
            ),
        )
        op.create_index(f"ix_users_default_gear_{column}", "users_default_gear", [column])
        op.execute(
            _DEFAULT_GEAR.update().values(
                {
                    column: sa.select(_ASSIGNMENTS.c.gear_id)
                    .where(
                        _ASSIGNMENTS.c.default_gear_id == _DEFAULT_GEAR.c.id,
                        _ASSIGNMENTS.c.activity_type.in_(activity_types),
                    )
                    # The column's first activity type wins, then the gear with the lowest id.
                    .order_by(_ASSIGNMENTS.c.activity_type != activity_types[0], _ASSIGNMENTS.c.gear_id)
                    .limit(1)
                    .scalar_subquery()
                }
            )
        )
    op.drop_index("ix_users_default_gear_assignments_gear_id", table_name="users_default_gear_assignments")
    op.drop_table("users_default_gear_assignments")

    op.add_column(
        "activities",
        sa.Column(
            "gear_id",
            sa.Uuid(),
            sa.ForeignKey("gear.id", ondelete="SET NULL"),
            nullable=True,
            comment="Gear ID associated with this activity",
        ),
    )
    op.create_index("ix_activities_gear_id", "activities", ["gear_id"])
    op.execute(
        sa.text(
            "UPDATE activities SET gear_id = (SELECT gear_id FROM activity_gears "
            "WHERE activity_id = activities.id ORDER BY gear_id LIMIT 1) "
            "WHERE id IN (SELECT activity_id FROM activity_gears)"
        )
    )
    op.drop_index("ix_activity_gears_gear_id_activity_id", table_name="activity_gears")
    op.drop_table("activity_gears")

    op.add_column(
        "activities",
        sa.Column("garminconnect_gear_id", sa.String(45), nullable=True, comment="Garmin Connect gear ID"),
    )
    op.execute(sa.text("UPDATE activities SET garminconnect_gear_id = garminconnect_gear_ids[1]"))
    op.drop_column("activities", "garminconnect_gear_ids")

    op.alter_column(
        "gear",
        "gear_type",
        existing_type=sa.Integer(),
        existing_nullable=False,
        comment=_GEAR_TYPE_COMMENTS[0],
        existing_comment=_GEAR_TYPE_COMMENTS[1],
    )
