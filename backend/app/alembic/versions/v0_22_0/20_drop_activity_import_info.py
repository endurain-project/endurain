"""Drop the activity import record

``activities.import_info`` held a JSON record on a bulk-imported activity: that it was imported, from which import
(``Basic bulk import`` or ``Strava bulk import``), when, and for a Strava export the Strava activity id. Every part of
it now lives on the activity's sources: ``activity_sources.channel`` says how each source arrived (``bulk_import``),
``received_at`` when, and the Strava activity id of a Strava export is a Strava source. The conversion of revision
``9e3b7a2c5d18`` has already read the record, so nothing reads or writes the column.

The downgrade adds the column back, nullable, and fills it for every activity that has a ``bulk_import`` source:
``imported``, ``import_source`` (``Strava bulk import`` when a Strava source arrived by bulk import, otherwise
``Basic bulk import``), ``import_ISO_time`` (when its earliest bulk import source arrived, in UTC) and, for a Strava
export, ``strava_activity_id`` as a number.

Revision ID: a47c3e9b1f62
Revises: 8b4f2c6e1d93
Create Date: 2026-11-30 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a47c3e9b1f62"
down_revision: str | None = "8b4f2c6e1d93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The record of every activity that arrived by bulk import. ``import_info`` is JSON, so the record is built as JSONB,
#: where a key can be added, and cast back.
_REFILL = """
UPDATE activities
   SET import_info = (
           jsonb_build_object(
               'imported', true,
               'import_source', CASE WHEN bulk.strava_activity_id IS NULL
                                     THEN 'Basic bulk import' ELSE 'Strava bulk import' END,
               'import_ISO_time', to_char(bulk.imported_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"+00:00"')
           ) || CASE WHEN bulk.strava_activity_id IS NULL
                     THEN '{}'::jsonb
                     ELSE jsonb_build_object('strava_activity_id', bulk.strava_activity_id) END
       )::json
  FROM (
        SELECT activity_id,
               min(received_at) FILTER (WHERE channel = 'bulk_import') AS imported_at,
               (array_agg(CASE WHEN external_id ~ '^[0-9]{1,18}$' THEN external_id::bigint END ORDER BY received_at, id)
                    FILTER (WHERE kind = 'strava' AND channel = 'bulk_import' AND external_id ~ '^[0-9]{1,18}$')
               )[1] AS strava_activity_id
          FROM activity_sources
         GROUP BY activity_id
        HAVING bool_or(channel = 'bulk_import')
       ) bulk
 WHERE activities.id = bulk.activity_id
"""


def upgrade() -> None:
    """Drop the column."""
    op.drop_column("activities", "import_info")


def downgrade() -> None:
    """Add the column back and refill it for the activities that arrived by bulk import."""
    op.add_column("activities", sa.Column("import_info", sa.JSON(), nullable=True))
    op.execute(sa.text(_REFILL))
