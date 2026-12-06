"""Add the activity sources table and fill it from the idempotency keys and provider ids

``activity_sources`` holds one row per source an activity came from: a Strava or Garmin Connect activity id (kept as
text, ``external_id``), or the SHA-256 of an imported file. A user holds each identity once (two unique indexes), so
importing the same activity again is a no-op. ``channel`` records how the source reached the activity (upload, bulk
import, Strava sync or Garmin Connect sync) and is null when that is not known. ``session_start`` tells apart the
activities of one multi-activity file, which share a hash and a Garmin id. It replaces ``activities.dedup_key``, which
nothing reads or writes after this release, and the provider id columns, which are written but no longer read; both go
in a later release.

The upgrade converts what exists. Every activity, a multisport leg included, keeps the identity its ``dedup_key``
named: a multisport parent has the whole file (no start) and each leg its session (with its start):

- ``strava:<id>`` becomes a Strava source (precedence 0, the API).
- ``garmin:<id>`` and ``garmin:<id>:<start>`` become a Garmin source (precedence 2, a device file), with the start when
  the key has one.
- ``file:<sha256>`` and ``file:<sha256>:<start>`` become a file source with the start when the key has one. The
  precedence is 2, a device file, for every converted file source: the file's format is not known until its file is
  adopted, and a source that is taken for a device file is never replaced by a later import.
- An activity that has a provider id and no source of that kind, one restored from a profile archive, gets a source
  from the column; a leg's carries the leg's start, as a leg's key did. It has no channel.

A source converted from a key gets the channel its activity's data shows: ``strava_sync`` for a Strava key's source
(only the Strava sync wrote one), ``bulk_import`` for a Garmin or file key's source when its ``import_info`` says the
activity was imported, and none for the others, which are not known to have arrived one way.

A file from a Strava export kept the Strava activity id only in ``import_info``; it is now a Strava source of the
activity beside its file source (precedence 0, channel ``bulk_import``, the activity's creation as its arrival). When
activities share an id the oldest keeps it.

An activity with a Strava id and still no source shares the id with the activity that took it. Its data came from
Strava, which only its owner sees, and without the source that says so it would follow its own visibility; the
revision records it in ``migration_lost_strava_copies`` and registers the data migration (id 17) that makes it private
at the next start, before the API serves, through the activity service, so its ``version`` moves, it publishes
``activity.updated`` and the change of who can see it gets an audit row, which a revision cannot write. A Strava export
import's is the user's own file and is not recorded.

Rows already hidden as start-time duplicates are converted like any other. The downgrade rebuilds ``dedup_key`` from
the oldest source of every activity that has none, so an older release identifies them again, drops the table, and
drops ``migration_lost_strava_copies`` and the data migration row; an activity already made private stays private.

Revision ID: 9e3b7a2c5d18
Revises: 7d4a9c1e6b52
Create Date: 2026-11-28 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9e3b7a2c5d18"
down_revision: str | None = "7d4a9c1e6b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = "id, activity_id, user_id, kind, external_id, file_sha256, session_start, precedence, channel, received_at"

#: The three key shapes, each as a ``SELECT`` over the activities that are not a leg. ``import_info`` is JSON, so its
#: ``imported`` flag, set on a bulk-imported activity, is read as text.
_FROM_STRAVA_KEY = """
SELECT gen_random_uuid(), id, user_id, 'strava', split_part(dedup_key, ':', 2), NULL::varchar,
       NULL::timestamptz, 0, 'strava_sync', created_at
  FROM activities
 WHERE dedup_key ~ '^strava:[0-9]+$'
"""
_FROM_GARMIN_KEY = """
SELECT gen_random_uuid(), id, user_id, 'garmin', split_part(dedup_key, ':', 2), NULL::varchar,
       CASE WHEN split_part(dedup_key, ':', 3) <> '' THEN to_timestamp(split_part(dedup_key, ':', 3)::bigint) END,
       2, CASE WHEN (import_info->>'imported') = 'true' THEN 'bulk_import' END, created_at
  FROM activities
 WHERE dedup_key ~ '^garmin:[0-9]+(:[0-9]+)?$'
"""
_FROM_FILE_KEY = """
SELECT gen_random_uuid(), id, user_id, 'file', NULL::varchar, split_part(dedup_key, ':', 2),
       CASE WHEN split_part(dedup_key, ':', 3) <> '' THEN to_timestamp(split_part(dedup_key, ':', 3)::bigint) END,
       2, CASE WHEN (import_info->>'imported') = 'true' THEN 'bulk_import' END, created_at
  FROM activities
 WHERE dedup_key ~ '^file:[0-9a-f]{64}(:[0-9]+)?$'
"""


#: The conversion of a provider id column for the activities that have no source of that kind. ``DISTINCT ON`` keeps
#: one activity per provider id, the oldest, because activities restored from an archive more than once can share an
#: id; ``ON CONFLICT DO NOTHING`` leaves an id a key conversion already stored. The kind picks the column.
_FROM_PROVIDER_COLUMN = """
INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, session_start, precedence,
                              received_at)
SELECT DISTINCT ON (a.user_id, a.external_id, a.session_start)
       gen_random_uuid(), a.id, a.user_id, CAST(:kind AS varchar), a.external_id, NULL, a.session_start,
       CAST(:precedence AS smallint), a.created_at
  FROM (
        SELECT activities.id, activities.user_id, activities.created_at,
               CAST(CASE WHEN :kind = 'strava' THEN strava_activity_id ELSE garminconnect_activity_id END AS text)
                   AS external_id,
               CASE WHEN parent_activity_id IS NOT NULL THEN date_trunc('second', start_time) END AS session_start
          FROM activities
       ) a
 WHERE a.external_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM activity_sources s WHERE s.activity_id = a.id AND s.kind = :kind)
 ORDER BY a.user_id, a.external_id, a.session_start, a.created_at, a.id
ON CONFLICT DO NOTHING
"""

#: The Strava activity id a Strava export import recorded in ``import_info``, as a Strava source. ``import_info`` is
#: JSON, so the id is read as text. ``DISTINCT ON`` keeps the oldest activity of an id and ``ON CONFLICT DO NOTHING``
#: leaves an id already stored.
_FROM_IMPORT_INFO = """
INSERT INTO activity_sources (id, activity_id, user_id, kind, external_id, file_sha256, session_start, precedence,
                              channel, received_at)
SELECT DISTINCT ON (user_id, import_info->>'strava_activity_id')
       gen_random_uuid(), id, user_id, 'strava', import_info->>'strava_activity_id', NULL::varchar,
       NULL::timestamptz, 0, 'bulk_import', created_at
  FROM activities
 WHERE import_info->>'strava_activity_id' ~ '^[0-9]+$'
 ORDER BY user_id, import_info->>'strava_activity_id', created_at, id
ON CONFLICT DO NOTHING
"""


#: An activity with a Strava id and still no source shares the id with the activity that took it; one not imported
#: from a Strava export, whose file is the user's own, is recorded for the data migration that makes it private.
_RECORD_LOST_STRAVA_COPIES = """
INSERT INTO migration_lost_strava_copies (activity_id)
SELECT a.id
  FROM activities a
 WHERE a.strava_activity_id IS NOT NULL
   AND a.garminconnect_activity_id IS NULL
   AND coalesce(a.import_info->>'imported', '') <> 'true'
   AND NOT EXISTS (SELECT 1 FROM activity_sources s WHERE s.activity_id = a.id)
"""

#: The ``migrations`` row of the data migration that makes the recorded copies private.
_LOST_STRAVA_COPIES_MIGRATION_ID = 17


def upgrade() -> None:
    """Create ``activity_sources`` and convert the keys and provider ids into rows."""
    op.create_table(
        "activity_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity the source belongs to",
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            comment="User ID that owns the activity",
        ),
        sa.Column("kind", sa.String(length=16), nullable=False, comment="file, garmin or strava"),
        sa.Column(
            "external_id",
            sa.String(length=64),
            nullable=True,
            comment="Provider activity ID as text, for a garmin or strava source",
        ),
        sa.Column(
            "file_sha256", sa.String(length=64), nullable=True, comment="Hex SHA-256 of the file, for a file source"
        ),
        sa.Column(
            "session_start",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Start of the recording in whole seconds; null for a whole file and for a Strava activity",
        ),
        sa.Column(
            "precedence",
            sa.SmallInteger(),
            nullable=False,
            comment="2 device file, 1 generic file, 0 Strava API; the higher is the better record",
        ),
        sa.Column(
            "channel",
            sa.String(length=16),
            nullable=True,
            comment=(
                "How the source reached the activity: upload, bulk_import, strava_sync or garmin_sync; null when not "
                "known"
            ),
        ),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="When the source reached the activity",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("kind IN ('file', 'garmin', 'strava')", name="ck_activity_sources_kind"),
        sa.CheckConstraint("num_nonnulls(external_id, file_sha256) = 1", name="ck_activity_sources_one_identity"),
        sa.CheckConstraint(
            "channel IN ('upload', 'bulk_import', 'strava_sync', 'garmin_sync')", name="ck_activity_sources_channel"
        ),
    )
    op.create_index(
        "uq_activity_sources_external",
        "activity_sources",
        ["user_id", "kind", "external_id", "session_start"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    op.create_index(
        "uq_activity_sources_file",
        "activity_sources",
        ["user_id", "file_sha256", "session_start"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("file_sha256 IS NOT NULL"),
    )
    op.create_index("ix_activity_sources_activity_id_kind", "activity_sources", ["activity_id", "kind"])

    for conversion in (_FROM_STRAVA_KEY, _FROM_GARMIN_KEY, _FROM_FILE_KEY):
        op.execute(sa.text(f"INSERT INTO activity_sources ({_COLUMNS}) {conversion} ON CONFLICT DO NOTHING"))
    for kind, precedence in (("strava", 0), ("garmin", 2)):
        op.execute(sa.text(_FROM_PROVIDER_COLUMN).bindparams(kind=kind, precedence=precedence))
    op.execute(sa.text(_FROM_IMPORT_INFO))
    op.create_table(
        "migration_lost_strava_copies",
        sa.Column(
            "activity_id",
            sa.Uuid(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
            comment="Activity that lost its shared Strava id, to be made private",
        ),
        sa.PrimaryKeyConstraint("activity_id"),
    )
    op.execute(sa.text(_RECORD_LOST_STRAVA_COPIES))
    op.execute(
        sa.text(
            "INSERT INTO migrations (id, name, description, executed) VALUES "
            "(:id, 'v0.22.0', 'Make private the activities that lost a shared Strava id', false)"
        ).bindparams(id=_LOST_STRAVA_COPIES_MIGRATION_ID)
    )


def downgrade() -> None:
    """Rebuild ``dedup_key`` for the activities that have none, then drop ``activity_sources`` and the lost copies."""
    op.execute(sa.text("DELETE FROM migrations WHERE id = :id").bindparams(id=_LOST_STRAVA_COPIES_MIGRATION_ID))
    op.drop_table("migration_lost_strava_copies")
    op.execute(
        sa.text(
            """
UPDATE activities a
   SET dedup_key = oldest.key
  FROM (
        SELECT DISTINCT ON (activity_id) activity_id,
               CASE kind
                    WHEN 'strava' THEN 'strava:' || external_id
                    WHEN 'garmin' THEN 'garmin:' || external_id
                         || COALESCE(':' || extract(epoch FROM session_start)::bigint::text, '')
                    ELSE 'file:' || file_sha256
                         || COALESCE(':' || extract(epoch FROM session_start)::bigint::text, '')
               END AS key
          FROM activity_sources
         ORDER BY activity_id, received_at, id
       ) oldest
 WHERE a.id = oldest.activity_id
   AND a.dedup_key IS NULL
   AND NOT EXISTS (SELECT 1 FROM activities b WHERE b.user_id = a.user_id AND b.dedup_key = oldest.key)
"""
        )
    )
    op.drop_table("activity_sources")
