"""The training zone sets revision creates the table with its constraints and indexes; its downgrade drops it."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "8630bb8a0dbd"
_REVISION = "277505822c77"


def _insert_user(engine, username: str = "ada") -> uuid.UUID:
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
    return user_id


def _insert_zone_set(
    engine,
    user_id: uuid.UUID,
    kind: str = "heart_rate",
    sport: str | None = None,
    method: str = "percent_max_hr",
    edges: tuple[int, ...] = (60, 70, 80, 90),
) -> uuid.UUID:
    zone_set_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO training_zone_sets (id, user_id, kind, sport, method, edges_percent) "
                "VALUES (:id, :user_id, :kind, :sport, :method, :edges)"
            ).bindparams(id=zone_set_id, user_id=user_id, kind=kind, sport=sport, method=method, edges=list(edges))
        )
    return zone_set_id


def test_the_upgrade_creates_the_table_with_its_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    columns = {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("training_zone_sets")}

    assert set(columns) == {"id", "user_id", "kind", "sport", "method", "edges_percent", "version"}
    assert {name for name, column in columns.items() if column["nullable"]} == {"sport"}
    assert isinstance(columns["edges_percent"]["type"], sa.ARRAY)
    assert isinstance(columns["edges_percent"]["type"].item_type, sa.Integer)
    assert columns["kind"]["type"].length == 16
    assert columns["sport"]["type"].length == 32
    assert columns["method"]["type"].length == 32
    assert all(column["comment"] for column in columns.values() if column["name"] != "id")


def test_the_upgrade_creates_the_check_constraints_and_the_foreign_key(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    inspector = sa.inspect(upgrade_db)

    checks = {check["name"] for check in inspector.get_check_constraints("training_zone_sets")}
    foreign_keys = inspector.get_foreign_keys("training_zone_sets")

    assert checks == {"ck_training_zone_sets_kind", "ck_training_zone_sets_method"}
    assert [(fk["constrained_columns"], fk["referred_table"], fk["options"]["ondelete"]) for fk in foreign_keys] == [
        (["user_id"], "users", "CASCADE")
    ]


def test_the_upgrade_creates_the_indexes(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    indexes = {index["name"]: index for index in sa.inspect(upgrade_db).get_indexes("training_zone_sets")}

    assert set(indexes) == {
        "ix_training_zone_sets_user_id",
        "uq_training_zone_sets_sport",
        "uq_training_zone_sets_all_sports",
    }
    assert indexes["ix_training_zone_sets_user_id"]["column_names"] == ["user_id"]
    assert not indexes["ix_training_zone_sets_user_id"]["unique"]
    assert indexes["uq_training_zone_sets_sport"]["column_names"] == ["user_id", "kind", "sport"]
    assert indexes["uq_training_zone_sets_sport"]["unique"]
    assert indexes["uq_training_zone_sets_all_sports"]["column_names"] == ["user_id", "kind"]
    assert indexes["uq_training_zone_sets_all_sports"]["unique"]


def test_the_version_starts_at_one(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    zone_set_id = _insert_zone_set(upgrade_db, _insert_user(upgrade_db))

    with upgrade_db.connect() as connection:
        version = connection.execute(
            sa.text("SELECT version FROM training_zone_sets WHERE id = :id").bindparams(id=zone_set_id)
        ).scalar_one()

    assert version == 1


@pytest.mark.parametrize(
    "overrides",
    [{"kind": "cadence"}, {"method": "percent_vo2max"}],
    ids=["kind", "method"],
)
def test_a_kind_or_method_outside_the_lists_is_refused(upgrade_db, overrides):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)

    with pytest.raises(IntegrityError):
        _insert_zone_set(upgrade_db, user_id, **overrides)


def test_a_second_set_for_all_sports_of_the_same_kind_is_refused_but_another_kind_is_accepted(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    _insert_zone_set(upgrade_db, user_id)

    _insert_zone_set(upgrade_db, user_id, kind="power", method="percent_ftp", edges=(55, 75))
    with pytest.raises(IntegrityError):
        _insert_zone_set(upgrade_db, user_id)


def test_the_same_kind_for_different_sports_is_accepted_but_not_for_the_same_sport(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)

    _insert_zone_set(upgrade_db, user_id, sport="run")
    _insert_zone_set(upgrade_db, user_id, sport="bike")
    _insert_zone_set(upgrade_db, user_id, sport=None)

    with pytest.raises(IntegrityError):
        _insert_zone_set(upgrade_db, user_id, sport="bike")


def test_another_users_set_of_the_same_kind_and_sport_is_accepted(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    first = _insert_user(upgrade_db, "ada")
    second = _insert_user(upgrade_db, "bob")

    _insert_zone_set(upgrade_db, first, sport="run")
    _insert_zone_set(upgrade_db, second, sport="run")


def test_deleting_a_user_deletes_their_sets(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)
    user_id = _insert_user(upgrade_db)
    _insert_zone_set(upgrade_db, user_id)

    with upgrade_db.begin() as connection:
        connection.execute(sa.text("DELETE FROM users WHERE id = :id").bindparams(id=user_id))

    with upgrade_db.connect() as connection:
        assert connection.execute(sa.text("SELECT count(*) FROM training_zone_sets")).scalar_one() == 0


def test_the_downgrade_drops_the_table_and_its_indexes(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "training_zone_sets" not in sa.inspect(upgrade_db).get_table_names()
    with upgrade_db.connect() as connection:
        leftover = connection.execute(
            sa.text("SELECT indexname FROM pg_indexes WHERE indexname LIKE '%training_zone_sets%'")
        ).all()
    assert leftover == []
