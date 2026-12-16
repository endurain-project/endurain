"""Store the cadence of walks, hikes and snowshoeing in steps per minute

The importers store the cadence of every activity on foot in steps per minute: running, and now walking, hiking and
snowshoeing, whose sources report one leg's rate like running does. This revision brings the activities on foot that
are not running to the same unit, doubling every cadence they store: ``activities.average_cad`` and ``max_cad``, the
laps' cadence (a lap's fraction folded in before doubling and then cleared, as an import does), the ``activity_samples``
cadence and the cadence of the old waypoint streams the v0.22 reprocess has not converted yet (a non-numeric sample is
kept as it is). Every import path stored these at one leg's rate, so each is doubled once, whatever its value. An
activity the reprocess recomputes from its file afterwards takes the file's cadence, doubled the same way.

It also says on the cadence columns of ``activities`` and ``activity_samples`` that they hold steps per minute on foot.

The downgrade halves the cadence of the same activity types, so a walk imported after the upgrade comes back at one
leg's rate too. It is not exact: a lap's folded fraction is not restored, and an odd integer value is halved down.

Revision ID: a7d3e91c5b20
Revises: f2a6c9d41b37
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d3e91c5b20"
down_revision: str | None = "f2a6c9d41b37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The walking, hiking, indoor walking and snowshoeing types (11, 12, 31, 44) are inlined as a snapshot: a migration must
# not follow later edits to app code. A stream ``cad`` is read as a number only when it matches
# ``^[0-9]+([.][0-9]+)?$``, so a non-numeric sample cannot abort it.
_COMMENTS = {
    ("activities", "average_cad"): ("Average cadence (rpm)", "Average cadence (rpm; spm on foot)"),
    ("activities", "max_cad"): ("Max cadence (rpm)", "Max cadence (rpm; spm on foot)"),
    ("activity_samples", "cadence"): (
        "Cadence per sample, in rpm (spm for running); NULL when the activity has none",
        "Cadence per sample, in rpm (spm on foot); NULL when the activity has none",
    ),
}


def _comment(new: bool) -> None:
    """Set the cadence columns' comments.

    Args:
        new: Whether to set the comments of this revision rather than the earlier ones.
    """
    for (table, column), (old_comment, new_comment) in _COMMENTS.items():
        op.alter_column(
            table,
            column,
            existing_type=sa.ARRAY(sa.REAL()) if table == "activity_samples" else sa.Integer(),
            comment=new_comment if new else old_comment,
            existing_comment=old_comment if new else new_comment,
        )


def upgrade() -> None:
    """Double the cadence the activities on foot that are not running store at one leg's rate."""
    op.execute(
        """
        UPDATE activities
        SET average_cad = average_cad * 2, max_cad = max_cad * 2
        WHERE activity_type IN (11, 12, 31, 44)
          AND (average_cad IS NOT NULL OR max_cad IS NOT NULL)
        """
    )
    op.execute(
        """
        UPDATE activity_laps l
        SET avg_cadence = round((l.avg_cadence + COALESCE(l.avg_fractional_cadence, 0)) * 2),
            max_cadence = round((l.max_cadence + COALESCE(l.max_fractional_cadence, 0)) * 2),
            avg_fractional_cadence = CASE WHEN l.avg_cadence IS NULL THEN l.avg_fractional_cadence END,
            max_fractional_cadence = CASE WHEN l.max_cadence IS NULL THEN l.max_fractional_cadence END
        FROM activities a
        WHERE a.id = l.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
          AND (l.avg_cadence IS NOT NULL OR l.max_cadence IS NOT NULL)
        """
    )
    op.execute(
        """
        UPDATE activity_samples s
        SET cadence = ARRAY(
            SELECT round(value * 2)::real FROM unnest(s.cadence) WITH ORDINALITY AS t(value, ord) ORDER BY ord
        )
        FROM activities a
        WHERE a.id = s.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
          AND s.cadence IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE activities_streams s
        SET stream_waypoints = (
            SELECT jsonb_agg(
                CASE
                    WHEN (elem ->> 'cad') IS NULL OR (elem ->> 'cad') !~ '^[0-9]+([.][0-9]+)?$' THEN elem
                    ELSE jsonb_set(elem, '{cad}', to_jsonb(round((elem ->> 'cad')::numeric * 2)::int))
                END
                ORDER BY ord
            )::json
            FROM jsonb_array_elements(s.stream_waypoints::jsonb) WITH ORDINALITY AS t(elem, ord)
        )
        FROM activities a
        WHERE a.id = s.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
          AND s.stream_type = 3
          AND CASE WHEN json_typeof(s.stream_waypoints) = 'array' THEN json_array_length(s.stream_waypoints) > 0 END
        """
    )
    _comment(new=True)


def downgrade() -> None:
    """Halve the cadence of the activities on foot that are not running back to one leg's rate."""
    _comment(new=False)
    op.execute(
        """
        UPDATE activities_streams s
        SET stream_waypoints = (
            SELECT jsonb_agg(
                CASE
                    WHEN (elem ->> 'cad') IS NULL OR (elem ->> 'cad') !~ '^[0-9]+([.][0-9]+)?$' THEN elem
                    ELSE jsonb_set(elem, '{cad}', to_jsonb(floor((elem ->> 'cad')::numeric / 2)::int))
                END
                ORDER BY ord
            )::json
            FROM jsonb_array_elements(s.stream_waypoints::jsonb) WITH ORDINALITY AS t(elem, ord)
        )
        FROM activities a
        WHERE a.id = s.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
          AND s.stream_type = 3
          AND CASE WHEN json_typeof(s.stream_waypoints) = 'array' THEN json_array_length(s.stream_waypoints) > 0 END
        """
    )
    op.execute(
        """
        UPDATE activity_samples s
        SET cadence = ARRAY(SELECT value / 2 FROM unnest(s.cadence) WITH ORDINALITY AS t(value, ord) ORDER BY ord)
        FROM activities a
        WHERE a.id = s.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
          AND s.cadence IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE activity_laps l
        SET avg_cadence = l.avg_cadence / 2, max_cadence = l.max_cadence / 2
        FROM activities a
        WHERE a.id = l.activity_id
          AND a.activity_type IN (11, 12, 31, 44)
        """
    )
    op.execute(
        """
        UPDATE activities
        SET average_cad = average_cad / 2, max_cad = max_cad / 2
        WHERE activity_type IN (11, 12, 31, 44)
        """
    )
