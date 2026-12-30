"""Add the privacy settings a new account starts with

``server_settings`` gains one ``default_`` column per privacy setting of a user, so an administrator chooses what a new
account starts with. They are seeded with the values every account started with so far, so nothing changes until an
administrator changes them. The settings of the accounts that exist stay as they are.

The downgrade drops them.

Revision ID: b27d5e90c6a3
Revises: 4c9a7e2f5b81
Create Date: 2026-12-27 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b27d5e90c6a3"
down_revision: str | None = "4c9a7e2f5b81"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The on/off defaults: the column, the value it is seeded with and its comment.
_SWITCHES: tuple[tuple[str, bool, str], ...] = (
    (
        "default_hide_activity_start_time",
        False,
        "Whether a new account hides the start time from others (true - yes, false - no)",
    ),
    (
        "default_hide_activity_location",
        False,
        "Whether a new account hides the location from others (true - yes, false - no)",
    ),
    ("default_hide_activity_map", False, "Whether a new account hides the map from others (true - yes, false - no)"),
    ("default_hide_activity_hr", False, "Whether a new account hides heart rate from others (true - yes, false - no)"),
    (
        "default_hide_activity_calories",
        False,
        "Whether a new account hides calories from others (true - yes, false - no)",
    ),
    ("default_hide_activity_power", False, "Whether a new account hides power from others (true - yes, false - no)"),
    (
        "default_hide_activity_cadence",
        False,
        "Whether a new account hides cadence from others (true - yes, false - no)",
    ),
    (
        "default_hide_activity_elevation",
        False,
        "Whether a new account hides elevation from others (true - yes, false - no)",
    ),
    ("default_hide_activity_speed", False, "Whether a new account hides speed from others (true - yes, false - no)"),
    ("default_hide_activity_pace", False, "Whether a new account hides pace from others (true - yes, false - no)"),
    ("default_hide_activity_laps", False, "Whether a new account hides laps from others (true - yes, false - no)"),
    (
        "default_hide_activity_workout_sets_steps",
        False,
        "Whether a new account hides workout sets, steps and climbs from others (true - yes, false - no)",
    ),
    ("default_hide_activity_gear", False, "Whether a new account hides gear from others (true - yes, false - no)"),
    (
        "default_discoverable",
        True,
        "Whether a new account starts in other users' username search (true - yes, false - no)",
    ),
    (
        "default_goal_completions_shared",
        False,
        "Whether a new account shows others which activities completed a goal (true - yes, false - no)",
    ),
)


def upgrade() -> None:
    """Add the defaults, seeded with the values accounts started with so far."""
    op.add_column(
        "server_settings",
        sa.Column(
            "default_activity_visibility",
            sa.String(length=20),
            server_default="private",
            nullable=False,
            comment="Default activity visibility a new account starts with (public, followers, private)",
        ),
    )
    op.create_check_constraint(
        "default_activity_visibility_check",
        "server_settings",
        "default_activity_visibility IN ('public', 'followers', 'private')",
    )
    for name, seeded, comment in _SWITCHES:
        op.add_column(
            "server_settings",
            sa.Column(
                name,
                sa.Boolean(),
                server_default=sa.true() if seeded else sa.false(),
                nullable=False,
                comment=comment,
            ),
        )


def downgrade() -> None:
    """Drop the defaults."""
    for name, _seeded, _comment in reversed(_SWITCHES):
        op.drop_column("server_settings", name)
    op.drop_constraint("default_activity_visibility_check", "server_settings", type_="check")
    op.drop_column("server_settings", "default_activity_visibility")
