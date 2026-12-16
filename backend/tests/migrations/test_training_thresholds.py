"""The training thresholds revision creates the table, moves each user's max heart rate into it and drops the user
column; its downgrade puts the latest max heart rate for all sports back."""

import uuid
from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5e8b2c7d1f40"
_REVISION = "565e01f0f74e"


def _insert_user(engine, username: str, max_heart_rate: int | None = None) -> uuid.UUID:
    """Insert a user; ``max_heart_rate`` is a column only before the revision, so it is written by its own UPDATE."""
    user_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ).bindparams(id=user_id, username=username, email=f"{username}@example.com")
        )
        if max_heart_rate is not None:
            connection.execute(
                sa.text("UPDATE users SET max_heart_rate = :value WHERE id = :id").bindparams(
                    value=max_heart_rate, id=user_id
                )
            )
    return user_id


def _insert_threshold(engine, user_id: uuid.UUID, metric: str, sport: str | None, value: int, day: date) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_thresholds (id, user_id, metric, sport, value, effective_from) "
                "VALUES (:id, :user_id, :metric, :sport, :value, :day)"
            ).bindparams(id=uuid.uuid4(), user_id=user_id, metric=metric, sport=sport, value=value, day=day)
        )


def test_the_upgrade_moves_each_max_heart_rate_into_a_threshold_for_all_sports(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    with_max = _insert_user(upgrade_db, "ada", max_heart_rate=188)
    without_max = _insert_user(upgrade_db, "bob")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT user_id, metric, sport, value, version, effective_from FROM training_thresholds")
        ).all()
        created = connection.execute(
            sa.text("SELECT created_at::date FROM users WHERE id = :id").bindparams(id=with_max)
        ).scalar_one()
    assert [tuple(row) for row in rows] == [(with_max, "max_hr", None, 188, 1, created)]
    assert without_max not in {row[0] for row in rows}
    assert "max_heart_rate" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("users")}


def test_the_downgrade_puts_back_the_latest_max_heart_rate_for_all_sports(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db, "ada")
    _insert_threshold(upgrade_db, user_id, "max_hr", None, 180, date(2024, 1, 1))
    _insert_threshold(upgrade_db, user_id, "max_hr", None, 185, date(2025, 1, 1))
    _insert_threshold(upgrade_db, user_id, "max_hr", "bike", 200, date(2025, 6, 1))

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    with upgrade_db.connect() as connection:
        restored = connection.execute(
            sa.text("SELECT max_heart_rate FROM users WHERE id = :id").bindparams(id=user_id)
        ).scalar_one()
    assert restored == 185
    assert "training_thresholds" not in sa.inspect(upgrade_db).get_table_names()


def test_a_duplicate_value_for_all_sports_is_refused(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db, "ada")
    _insert_threshold(upgrade_db, user_id, "max_hr", None, 180, date(2024, 1, 1))

    with pytest.raises(IntegrityError):
        _insert_threshold(upgrade_db, user_id, "max_hr", None, 181, date(2024, 1, 1))


def test_the_same_date_for_different_sports_is_accepted_but_not_for_the_same_sport(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db, "ada")

    _insert_threshold(upgrade_db, user_id, "max_hr", "run", 190, date(2024, 1, 1))
    _insert_threshold(upgrade_db, user_id, "max_hr", "bike", 185, date(2024, 1, 1))

    with pytest.raises(IntegrityError):
        _insert_threshold(upgrade_db, user_id, "max_hr", "bike", 186, date(2024, 1, 1))
