"""Let an athlete enter an activity by hand

An activity the athlete enters with no recording holds a ``manual`` source, channel ``manual``, precedence -1 (below the
Strava API, so any recording of the same effort replaces its numbers). Like an unknown source it has neither a provider
id nor a file hash.

The upgrade lets ``activity_sources.kind`` be ``manual``, ``activity_sources.channel`` be ``manual`` and a manual source
have no identity, adds a unique index that holds one manual source per activity (the two identity indexes leave out rows
without the identity), and updates the column comments.

The downgrade deletes the manual sources, gives an unknown source (precedence 2, no channel, received when the
activity was created) to every activity left without a source, drops the index and restores the constraints and
comments.

Revision ID: d4b8a1e7c935
Revises: 277505822c77
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4b8a1e7c935"
down_revision: str | None = "277505822c77"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each column comment before and after the revision.
_COMMENTS = {
    "kind": ("file, garmin, strava or unknown", "file, garmin, strava, unknown or manual"),
    "session_start": (
        "Start of the recording in whole seconds; null for a whole file, a Strava activity and an unknown source",
        "Start of the recording in whole seconds; null for a whole file, a Strava activity, an unknown source and "
        "a manual one",
    ),
    "precedence": (
        "2 device file or unknown, 1 generic file, 0 Strava API; the higher is the better record",
        "2 device file or unknown, 1 generic file, 0 Strava API, -1 manual; the higher is the better record",
    ),
    "channel": (
        "How the source reached the activity: upload, bulk_import, strava_sync or garmin_sync; null when not known",
        "How the source reached the activity: upload, bulk_import, strava_sync, garmin_sync or manual; "
        "null when not known",
    ),
}
_COLUMN_TYPES = {
    "kind": sa.String(length=16),
    "session_start": sa.DateTime(timezone=True),
    "precedence": sa.SmallInteger(),
    "channel": sa.String(length=16),
}


def _replace_checks(kinds: str, identities: str, channels: str) -> None:
    """Replace the kind, identity and channel checks of ``activity_sources``.

    Args:
        kinds: The check on ``kind``.
        identities: The check on how many identities a row has.
        channels: The check on ``channel``.
    """
    for name in ("ck_activity_sources_kind", "ck_activity_sources_one_identity", "ck_activity_sources_channel"):
        op.drop_constraint(name, "activity_sources", type_="check")
    op.create_check_constraint("ck_activity_sources_kind", "activity_sources", kinds)
    op.create_check_constraint("ck_activity_sources_one_identity", "activity_sources", identities)
    op.create_check_constraint("ck_activity_sources_channel", "activity_sources", channels)


def _set_comments(index: int) -> None:
    """Set the column comments of ``activity_sources``.

    Args:
        index: 0 for the comments before the revision, 1 for those after it.
    """
    for column, comments in _COMMENTS.items():
        op.alter_column(
            "activity_sources",
            column,
            existing_type=_COLUMN_TYPES[column],
            comment=comments[index],
            existing_comment=comments[1 - index],
        )


def upgrade() -> None:
    """Allow the manual kind and channel, give it no identity and hold one per activity."""
    _replace_checks(
        "kind IN ('file', 'garmin', 'strava', 'unknown', 'manual')",
        "num_nonnulls(external_id, file_sha256) = CASE WHEN kind IN ('unknown', 'manual') THEN 0 ELSE 1 END",
        "channel IN ('upload', 'bulk_import', 'strava_sync', 'garmin_sync', 'manual')",
    )
    op.create_index(
        "uq_activity_sources_manual",
        "activity_sources",
        ["activity_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'manual'"),
    )
    _set_comments(1)


def downgrade() -> None:
    """Delete the manual sources, give their activities an unknown one and restore the constraints."""
    op.execute(sa.text("DELETE FROM activity_sources WHERE kind = 'manual'"))
    op.execute(
        sa.text(
            """
INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, session_start, precedence,
                              channel, received_at)
SELECT gen_random_uuid(), a.id, a.user_id, 'unknown', NULL, NULL, NULL, 2, NULL, a.created_at
  FROM activities a
 WHERE NOT EXISTS (SELECT 1 FROM activity_sources s WHERE s.activity_id = a.id)
"""
        )
    )
    _set_comments(0)
    op.drop_index("uq_activity_sources_manual", table_name="activity_sources")
    _replace_checks(
        "kind IN ('file', 'garmin', 'strava', 'unknown')",
        "num_nonnulls(external_id, file_sha256) = CASE WHEN kind = 'unknown' THEN 0 ELSE 1 END",
        "channel IN ('upload', 'bulk_import', 'strava_sync', 'garmin_sync')",
    )
