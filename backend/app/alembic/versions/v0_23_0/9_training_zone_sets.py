"""Record the zones an athlete sets for heart rate, power and pace

Adds ``training_zone_sets``: an athlete's choice of zones for one kind (heart rate, power or pace) and either one
sport or all sports. A row holds the method that reads the edges and the edges as whole percentages of the method's
anchor. An athlete with no row has the default zones, so nothing is migrated.

The downgrade drops the table, losing every zone set.

Revision ID: 277505822c77
Revises: 8630bb8a0dbd
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "277505822c77"
down_revision: str | None = "8630bb8a0dbd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the training zone sets."""
    op.create_table(
        "training_zone_sets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, comment="User ID that the zone set belongs to"),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
            comment="What the zones divide (heart_rate, power, pace)",
        ),
        sa.Column(
            "sport",
            sa.String(length=32),
            nullable=True,
            comment="Sport the zone set is specific to; NULL for all sports",
        ),
        sa.Column(
            "method",
            sa.String(length=32),
            nullable=False,
            comment=(
                "How the edges are read (percent_max_hr, percent_hrr, percent_threshold_hr, percent_ftp, "
                "percent_threshold_pace, percent_css)"
            ),
        ),
        sa.Column(
            "edges_percent",
            sa.ARRAY(sa.Integer()),
            nullable=False,
            comment="Zone edges as whole percentages of the method's anchor",
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
            comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
        ),
        sa.CheckConstraint("kind IN ('heart_rate', 'power', 'pace')", name="ck_training_zone_sets_kind"),
        sa.CheckConstraint(
            "method IN ('percent_max_hr', 'percent_hrr', 'percent_threshold_hr', 'percent_ftp', "
            "'percent_threshold_pace', 'percent_css')",
            name="ck_training_zone_sets_method",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_training_zone_sets_user_id", "training_zone_sets", ["user_id"])
    op.create_index(
        "uq_training_zone_sets_sport",
        "training_zone_sets",
        ["user_id", "kind", "sport"],
        unique=True,
        postgresql_where=sa.text("sport IS NOT NULL"),
    )
    op.create_index(
        "uq_training_zone_sets_all_sports",
        "training_zone_sets",
        ["user_id", "kind"],
        unique=True,
        postgresql_where=sa.text("sport IS NULL"),
    )


def downgrade() -> None:
    """Drop the training zone sets."""
    op.drop_index("uq_training_zone_sets_all_sports", table_name="training_zone_sets")
    op.drop_index("uq_training_zone_sets_sport", table_name="training_zone_sets")
    op.drop_index("ix_training_zone_sets_user_id", table_name="training_zone_sets")
    op.drop_table("training_zone_sets")
