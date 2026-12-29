"""Give a night SDNN, an absolute skin temperature, a decimal SpO2 and the owner of its score

``health_sleep`` gains ``overnight_hrv_sdnn_ms`` and ``avg_skin_temp_celsius``, for sources that report those instead of
rMSSD and a deviation. ``avg_spo2_percent`` becomes ``NUMERIC(4, 1)`` and keeps its values.

``sleep_start_time_local`` and ``sleep_end_time_local`` become ``TIMESTAMP WITHOUT TIME ZONE``: they hold what the clock
showed where the person slept, which was stored as if it were UTC. The reading stays the same.

``sleep_score_origin`` says who computed the scores: ``provider`` for the scores of a provider's record, ``endurain``
for any other. The rows get their ``updated_at`` stamped, so ``/sync`` sends them again in their new shape. No
``version`` moves: nothing a client can edit changes.

The downgrade cuts the decimals off and **loses the values of the three new columns**.

Revision ID: 2f9b6d40e7c1
Revises: c84e1f7a3b96
Create Date: 2026-12-28 20:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2f9b6d40e7c1"
down_revision: str | None = "c84e1f7a3b96"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the columns and change the types, in one rewrite of the table."""
    op.execute(
        "ALTER TABLE health_sleep "
        "ADD COLUMN overnight_hrv_sdnn_ms NUMERIC(5, 1), "
        "ADD COLUMN avg_skin_temp_celsius NUMERIC(4, 1), "
        "ADD COLUMN sleep_score_origin VARCHAR(16), "
        "ALTER COLUMN avg_spo2_percent TYPE NUMERIC(4, 1), "
        "ALTER COLUMN sleep_start_time_local TYPE TIMESTAMP WITHOUT TIME ZONE "
        "USING sleep_start_time_local AT TIME ZONE 'UTC', "
        "ALTER COLUMN sleep_end_time_local TYPE TIMESTAMP WITHOUT TIME ZONE "
        "USING sleep_end_time_local AT TIME ZONE 'UTC'"
    )
    for column, comment in (
        ("overnight_hrv_sdnn_ms", "Average overnight heart rate variability (SDNN) in milliseconds"),
        ("avg_skin_temp_celsius", "Average skin temperature during sleep in Celsius"),
        ("sleep_score_origin", "Who computed the sleep scores: provider (the source itself) or endurain"),
        ("sleep_start_time_local", "Clock time the sleep started at, where the person slept"),
        ("sleep_end_time_local", "Clock time the sleep ended at, where the person slept"),
    ):
        op.execute(sa.text(f"COMMENT ON COLUMN health_sleep.{column} IS '{comment}'"))
    op.execute(
        "UPDATE health_sleep AS sleep SET updated_at = now(), sleep_score_origin = CASE "
        "WHEN sleep.sleep_score_overall IS NULL THEN NULL WHEN sources.kind = 'provider' THEN 'provider' "
        "ELSE 'endurain' END FROM health_data_sources AS sources WHERE sources.id = sleep.data_source_id"
    )
    op.create_check_constraint(
        "ck_health_sleep_score_origin", "health_sleep", "sleep_score_origin IN ('provider', 'endurain')"
    )


def downgrade() -> None:
    """Drop the columns and put the types back."""
    op.drop_constraint("ck_health_sleep_score_origin", "health_sleep", type_="check")
    op.execute(
        "ALTER TABLE health_sleep "
        "DROP COLUMN overnight_hrv_sdnn_ms, "
        "DROP COLUMN avg_skin_temp_celsius, "
        "DROP COLUMN sleep_score_origin, "
        "ALTER COLUMN avg_spo2_percent TYPE INTEGER USING trunc(avg_spo2_percent)::integer, "
        "ALTER COLUMN sleep_start_time_local TYPE TIMESTAMP WITH TIME ZONE "
        "USING sleep_start_time_local AT TIME ZONE 'UTC', "
        "ALTER COLUMN sleep_end_time_local TYPE TIMESTAMP WITH TIME ZONE "
        "USING sleep_end_time_local AT TIME ZONE 'UTC'"
    )
    op.execute("COMMENT ON COLUMN health_sleep.sleep_start_time_local IS 'Start time of sleep in local time'")
    op.execute("COMMENT ON COLUMN health_sleep.sleep_end_time_local IS 'End time of sleep in local time'")
