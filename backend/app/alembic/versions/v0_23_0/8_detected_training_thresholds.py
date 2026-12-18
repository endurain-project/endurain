"""Record where a training threshold came from and queue the detection of the thresholds of stored activities

Adds ``training_thresholds.source``, ``entered`` for every existing value and ``detected`` for a value derived from an
activity, and ``training_thresholds.activity_id``, the activity a detected value came from, which is set exactly when
the source is ``detected``. The foreign key to ``activities`` deletes a detected value with its activity.

The upgrade registers the data migration that detects the thresholds of the activities stored before this revision
(id 23): pending when a samples row exists, executed otherwise, such as on a new install or an upgrade from v0.21,
whose activities the reprocess stores later and the daily detection reads. The downgrade deletes the row and the
detected values, which are derived data and are detected again, and drops the columns, the index and the constraints.

Revision ID: 8630bb8a0dbd
Revises: f7ee54cd9e8e
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8630bb8a0dbd"
down_revision: str | None = "f7ee54cd9e8e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "training_thresholds"

#: The ``migrations`` row of the threshold detection.
_DETECTION_MIGRATION_ID = 23


def upgrade() -> None:
    """Add the source and the activity of a threshold value and register the detection data migration."""
    op.add_column(
        _TABLE,
        sa.Column(
            "source",
            sa.String(length=16),
            server_default="entered",
            nullable=False,
            comment="Where the value came from: entered by the athlete or detected from an activity",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "activity_id",
            sa.Uuid(),
            nullable=True,
            comment="Activity a detected value came from; NULL for an entered value",
        ),
    )
    op.create_foreign_key(
        "training_thresholds_activity_id_fkey", _TABLE, "activities", ["activity_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_training_thresholds_activity_id", _TABLE, ["activity_id"])
    op.create_check_constraint("ck_training_thresholds_source", _TABLE, "source IN ('entered', 'detected')")
    op.create_check_constraint(
        "ck_training_thresholds_detected_activity", _TABLE, "(source = 'detected') = (activity_id IS NOT NULL)"
    )
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) SELECT "
            ":id, 'v0.23.0', 'Detect training thresholds from the activities stored before v0.23.0', "
            "NOT EXISTS (SELECT 1 FROM activity_samples)"
        ).bindparams(id=_DETECTION_MIGRATION_ID)
    )


def downgrade() -> None:
    """Delete the detection data migration row and the detected values, then drop the source and the activity."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_DETECTION_MIGRATION_ID))
    op.execute(sa.text("DELETE FROM training_thresholds WHERE source = 'detected'"))
    op.drop_constraint("ck_training_thresholds_detected_activity", _TABLE, type_="check")
    op.drop_constraint("ck_training_thresholds_source", _TABLE, type_="check")
    op.drop_index("ix_training_thresholds_activity_id", table_name=_TABLE)
    op.drop_constraint("training_thresholds_activity_id_fkey", _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "activity_id")
    op.drop_column(_TABLE, "source")
