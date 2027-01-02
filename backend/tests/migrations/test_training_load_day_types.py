"""The training load day types revision creates the loads by activity type and makes every computed user never computed,
so the days stored before it are computed again. Its downgrade drops the table only."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "d92f4c6a81b7"
_REVISION = "c5e80b7d2a49"


def _insert_user(engine) -> uuid.UUID:
    """Store one user and return their id."""
    user_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": user_id, "username": f"ada-{user_id.hex[:8]}", "email": f"{user_id.hex[:8]}@example.com"},
        )
    return user_id


def _insert_computation(engine, user_id: uuid.UUID, requested: int, computed: int | None) -> None:
    """Store the computation of a user's daily loads, and one stored day."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_load_computations (user_id, requested_version, computed_version, computed_at) "
                "VALUES (:user_id, :requested, :computed, "
                "CASE WHEN CAST(:computed AS bigint) IS NOT NULL THEN now() END)"
            ),
            {"user_id": user_id, "requested": requested, "computed": computed},
        )
        connection.execute(
            sa.text(
                "INSERT INTO training_load_days (id, user_id, date, load) VALUES (:id, :user_id, '2026-03-01', 50)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id},
        )


def _insert_type(engine, user_id: uuid.UUID, activity_type: int) -> None:
    """Store the load of one activity type of a day."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_load_day_types (id, user_id, date, activity_type, load) "
                "VALUES (:id, :user_id, '2026-03-01', :activity_type, 50)"
            ),
            {"id": uuid.uuid4(), "user_id": user_id, "activity_type": activity_type},
        )


def _scalar(engine, query: str):
    with engine.connect() as connection:
        return connection.execute(sa.text(query)).scalar_one()


def _computations(engine) -> dict[uuid.UUID, tuple[int, int | None, bool]]:
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT user_id, requested_version, computed_version, computed_at IS NOT NULL "
                "FROM training_load_computations"
            )
        ).all()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}


def test_every_computed_user_is_never_computed_again_and_keeps_their_requests_and_days(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    current, pending, never = (_insert_user(upgrade_db) for _ in range(3))
    _insert_computation(upgrade_db, current, 4, 4)
    _insert_computation(upgrade_db, pending, 7, 5)
    _insert_computation(upgrade_db, never, 1, None)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _computations(upgrade_db) == {
        current: (4, None, False),
        pending: (7, None, False),
        never: (1, None, False),
    }
    assert _scalar(upgrade_db, "SELECT count(*) FROM training_load_days") == 3
    assert _scalar(upgrade_db, "SELECT count(*) FROM training_load_day_types") == 0


def test_a_day_has_one_load_per_type(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    _insert_type(upgrade_db, user_id, 1)
    _insert_type(upgrade_db, user_id, 4)

    with pytest.raises(IntegrityError, match="uq_training_load_day_types_user_date_type"):
        _insert_type(upgrade_db, user_id, 1)


def test_the_loads_by_type_go_with_their_user(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    _insert_type(upgrade_db, user_id, 1)

    with upgrade_db.begin() as connection:
        connection.execute(sa.text("DELETE FROM users WHERE id = :id"), {"id": user_id})

    assert _scalar(upgrade_db, "SELECT count(*) FROM training_load_day_types") == 0


def test_the_downgrade_drops_the_table_only(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    _insert_computation(upgrade_db, user_id, 2, 2)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    _insert_type(upgrade_db, user_id, 1)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    tables = set(sa.inspect(upgrade_db).get_table_names())
    assert {"training_load_days", "training_load_computations"} <= tables
    assert "training_load_day_types" not in tables
    assert _scalar(upgrade_db, "SELECT count(*) FROM training_load_days") == 1
    assert _computations(upgrade_db) == {user_id: (2, None, False)}
