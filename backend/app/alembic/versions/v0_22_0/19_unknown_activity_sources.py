"""Give every activity that has no source an unknown one

An activity nothing identified (restored from a profile archive with no provider id and no file, stored before sources
existed with neither, or imported with nothing to identify it) had no ``activity_sources`` row. Whether an activity is
live Strava data is read from its sources (a Strava source and no other), so attaching a Strava recording of the same
effort to such an activity made it Strava's: hidden from everyone but its owner, deleted when Strava is unlinked, and
its name and description replaced by a later file. Every activity now has at least one source.

The upgrade lets ``activity_sources.kind`` be ``unknown``, a source with neither a provider id nor a file hash (every
other kind keeps exactly one), adds a unique index that holds one unknown source per activity (the two identity indexes
leave out rows without the identity, so a user holds any number of them), and inserts one unknown source, precedence 2
(an activity of unknown origin is never replaced by a later import), received when the activity was created, for every
activity without a source: a multisport activity and each of its legs included, as each of them holds its own source.

The downgrade deletes the unknown sources and restores the constraints and comments.

Revision ID: 8b4f2c6e1d93
Revises: d1e7a39f5c80
Create Date: 2026-11-29 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8b4f2c6e1d93"
down_revision: str | None = "d1e7a39f5c80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each column comment before and after the revision.
_COMMENTS = {
    "kind": ("file, garmin or strava", "file, garmin, strava or unknown"),
    "session_start": (
        "Start of the recording in whole seconds; null for a whole file and for a Strava activity",
        "Start of the recording in whole seconds; null for a whole file, a Strava activity and an unknown source",
    ),
    "precedence": (
        "2 device file, 1 generic file, 0 Strava API; the higher is the better record",
        "2 device file or unknown, 1 generic file, 0 Strava API; the higher is the better record",
    ),
}


def _replace_checks(kinds: str, identities: str) -> None:
    """Replace the kind and identity checks of ``activity_sources``.

    Args:
        kinds: The check on ``kind``.
        identities: The check on how many identities a row has.
    """
    op.drop_constraint("ck_activity_sources_kind", "activity_sources", type_="check")
    op.drop_constraint("ck_activity_sources_one_identity", "activity_sources", type_="check")
    op.create_check_constraint("ck_activity_sources_kind", "activity_sources", kinds)
    op.create_check_constraint("ck_activity_sources_one_identity", "activity_sources", identities)


def _set_comments(index: int) -> None:
    """Set the column comments of ``activity_sources``.

    Args:
        index: 0 for the comments before the revision, 1 for those after it.
    """
    columns = {
        "kind": sa.String(length=16),
        "session_start": sa.DateTime(timezone=True),
        "precedence": sa.SmallInteger(),
    }
    for column, comments in _COMMENTS.items():
        op.alter_column(
            "activity_sources",
            column,
            existing_type=columns[column],
            comment=comments[index],
            existing_comment=comments[1 - index],
        )


def upgrade() -> None:
    """Allow the unknown kind, hold one per activity and give it to every activity that has no source."""
    _replace_checks(
        "kind IN ('file', 'garmin', 'strava', 'unknown')",
        "num_nonnulls(external_id, file_sha256) = CASE WHEN kind = 'unknown' THEN 0 ELSE 1 END",
    )
    op.create_index(
        "uq_activity_sources_unknown",
        "activity_sources",
        ["activity_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'unknown'"),
    )
    _set_comments(1)
    op.execute(
        sa.text(
            """
INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, session_start, precedence,
                              channel, received_at)
SELECT gen_random_uuid(), a.id, a.user_id, 'unknown', NULL, NULL, NULL, 2,
       CASE WHEN a.import_info->>'imported' = 'true' THEN 'bulk_import' END, a.created_at
  FROM activities a
 WHERE NOT EXISTS (SELECT 1 FROM activity_sources s WHERE s.activity_id = a.id)
"""
        )
    )


def downgrade() -> None:
    """Delete the unknown sources and restore the one-identity rule."""
    op.execute(sa.text("DELETE FROM activity_sources WHERE kind = 'unknown'"))
    _set_comments(0)
    op.drop_index("uq_activity_sources_unknown", table_name="activity_sources")
    _replace_checks("kind IN ('file', 'garmin', 'strava')", "num_nonnulls(external_id, file_sha256) = 1")
