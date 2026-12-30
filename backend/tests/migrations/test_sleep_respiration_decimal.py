"""The respiration revision stores breaths per minute with one decimal and clears what no one breathes."""

import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "7a3e9c5d2b86"
_REVISION = "c4e7a1d95f38"
_COLUMNS = ("avg_respiration", "lowest_respiration", "highest_respiration")


def _types(engine) -> list[sa.types.TypeEngine]:
    columns = {column["name"]: column["type"] for column in sa.inspect(engine).get_columns("health_sleep")}
    return [columns[name] for name in _COLUMNS]


def _add_night(engine, average: object, highest: object) -> None:
    with engine.begin() as connection:
        user_id, source_id = uuid.uuid4(), uuid.uuid4()
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id},
        )
        connection.execute(
            sa.text("INSERT INTO health_data_sources (id, user_id, kind) VALUES (:id, :user_id, 'garmin')"),
            {"id": source_id, "user_id": user_id},
        )
        connection.execute(
            sa.text(
                "INSERT INTO health_sleep (id, user_id, date, source, data_source_id, avg_respiration, "
                "highest_respiration) VALUES (:id, :user_id, '2026-01-02', 'garmin', :source_id, :average, :highest)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id, "source_id": source_id, "average": average, "highest": highest},
        )


def _stored(engine) -> tuple:
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                sa.text("SELECT avg_respiration, lowest_respiration, highest_respiration FROM health_sleep")
            ).one()
        )


def test_the_upgrade_keeps_the_readings_and_clears_one_that_is_impossible(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _add_night(upgrade_db, 14, 100_000)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert [(kind.precision, kind.scale) for kind in _types(upgrade_db)] == [(4, 1)] * 3
    assert _stored(upgrade_db) == (Decimal("14.0"), None, None)


@pytest.mark.parametrize(("stored", "whole"), [(Decimal("14.6"), 14), (Decimal("15.0"), 15)])
def test_the_downgrade_drops_the_decimal(upgrade_db, stored, whole):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _add_night(upgrade_db, stored, None)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert all(isinstance(kind, sa.Integer) for kind in _types(upgrade_db))
    assert _stored(upgrade_db) == (whole, None, None)
