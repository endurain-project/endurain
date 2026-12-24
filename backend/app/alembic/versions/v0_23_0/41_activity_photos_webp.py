"""Add the switch that stores activity photos as WebP, and what the conversion of the stored ones records

``server_settings`` gains ``activity_photos_webp_enabled``, off for every install: the conversion is lossy and deletes
the photos it replaces, so an administrator has to ask for it. ``activity_media`` gains ``webp_unsupported``, which
marks a photo the conversion leaves in its format, and ``activity_media_replaced_blobs`` holds the keys of the old blobs
a WebP copy replaced and the conversion has not deleted yet.

The downgrade drops all three. The photos already converted stay WebP, which the previous release serves too; an old
blob still waiting to be deleted is removed by the daily sweep of the photos no row names.

Revision ID: a4f2c8d17e36
Revises: b6d2f9a4e318
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4f2c8d17e36"
down_revision: str | None = "b6d2f9a4e318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the switch, off, the mark, unset, and the replaced blobs table, empty."""
    op.add_column(
        "server_settings",
        sa.Column(
            "activity_photos_webp_enabled",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="Store activity photos as WebP; never switched off again (true - yes, false - no)",
        ),
    )
    op.add_column(
        "activity_media",
        sa.Column(
            "webp_unsupported",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
            comment="The photo cannot be converted to WebP and keeps its format (true - yes, false - no)",
        ),
    )
    op.create_table(
        "activity_media_replaced_blobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "storage_key",
            sa.String(length=250),
            nullable=False,
            comment=(
                "Key of an old blob in the activity-media storage area that a WebP copy replaced, "
                "deleted once no reader holds it"
            ),
        ),
        sa.Column(
            "replaced_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="When the WebP copy replaced the blob",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_activity_media_replaced_blobs_replaced_at", "activity_media_replaced_blobs", ["replaced_at"])


def downgrade() -> None:
    """Drop the replaced blobs table, the mark and the switch; the converted photos stay WebP."""
    op.drop_index("ix_activity_media_replaced_blobs_replaced_at", table_name="activity_media_replaced_blobs")
    op.drop_table("activity_media_replaced_blobs")
    op.drop_column("activity_media", "webp_unsupported")
    op.drop_column("server_settings", "activity_photos_webp_enabled")
