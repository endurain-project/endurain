"""The sleep-fields revision keeps every reading, says whose a score is and stores a clock time as one."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "c84e1f7a3b96"
_REVISION = "2f9b6d40e7c1"
_BED = datetime(2026, 1, 1, 23, 15)
_OLD_STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def _nights(engine):
    table = sa.Table("health_sleep", sa.MetaData(), autoload_with=engine)
    with engine.connect() as connection:
        return table, connection.execute(sa.select(table).order_by(table.c.date)).all()


@pytest.fixture
def add_night(upgrade_db):
    """Return a function that stores a night of a new source, on the schema the database has."""
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = uuid.uuid4()
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id},
        )

    def add(day, kind, provider=None, **values):
        metadata = sa.MetaData()
        sources = sa.Table("health_data_sources", metadata, autoload_with=upgrade_db)
        sleep = sa.Table("health_sleep", metadata, autoload_with=upgrade_db)
        source_id = uuid.uuid4()
        with upgrade_db.begin() as connection:
            connection.execute(sources.insert().values(id=source_id, user_id=user_id, kind=kind, provider=provider))
            connection.execute(
                sleep.insert().values(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    date=date(2026, 1, day),
                    source=provider or kind,
                    data_source_id=source_id,
                    updated_at=_OLD_STAMP,
                    **values,
                )
            )

    return add


def test_the_clock_time_and_the_reading_stay_and_a_score_gets_its_owner(upgrade_db, add_night):
    bed = _BED.replace(tzinfo=UTC)
    add_night(1, "manual", sleep_score_overall=80, sleep_start_time_local=bed, avg_spo2_percent=96)
    add_night(2, "provider", "garmin", sleep_score_overall=70, sleep_end_time_local=bed)
    add_night(3, "client", sleep_score_overall=60)
    add_night(4, "provider", "polar")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    _, rows = _nights(upgrade_db)
    assert [row.sleep_score_origin for row in rows] == ["endurain", "provider", "endurain", None]
    assert (rows[0].sleep_start_time_local, rows[1].sleep_end_time_local) == (_BED, _BED)
    assert rows[0].avg_spo2_percent == Decimal("96.0")
    assert {row.version for row in rows} == {1}
    assert all(row.updated_at > _OLD_STAMP for row in rows)


def test_the_downgrade_keeps_the_clock_time_and_drops_the_decimal(upgrade_db, add_night):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    add_night(1, "manual", sleep_start_time_local=_BED, avg_spo2_percent=Decimal("96.7"), avg_skin_temp_celsius=35)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    table, [row] = _nights(upgrade_db)
    assert (row.sleep_start_time_local, row.avg_spo2_percent) == (_BED.replace(tzinfo=UTC), 96)
    assert not {"overnight_hrv_sdnn_ms", "avg_skin_temp_celsius", "sleep_score_origin"} & set(table.c.keys())
