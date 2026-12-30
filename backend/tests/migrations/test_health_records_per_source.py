"""The records-per-source revision gives every weight, water and sleep row the source that wrote it."""

import uuid
from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "5d2f8b6a1c74"
_REVISION = "7a3e9c5d2b86"
_DAY = date(2026, 10, 1)
_OLD_STAMP = datetime(2026, 1, 1, tzinfo=UTC)

#: Table -> the value a row holds.
_TABLES = {
    "health_weight": {"weight_kg": 70},
    "health_water": {"amount_ml": 500},
    "health_sleep": {"total_sleep_seconds": 25200},
}

_EACH_TABLE = pytest.mark.parametrize("table", list(_TABLES))


def _execute(engine, statement, **values):
    with engine.begin() as connection:
        connection.execute(sa.text(statement) if isinstance(statement, str) else statement, values)


def _rows(engine, statement):
    with engine.connect() as connection:
        return connection.execute(statement).all()


def _table(engine, name: str) -> sa.Table:
    """Return a table as the database has it now."""
    return sa.Table(name, sa.MetaData(), autoload_with=engine)


def _with_kinds(engine, table: str) -> sa.Select:
    """Select each row's source next to the kind of its data source."""
    records, sources = _table(engine, table), _table(engine, "health_data_sources")
    return sa.select(records.c.id, records.c.source, sources.c.kind, sources.c.user_id, records.c.version).join_from(
        records, sources, sources.c.id == records.c.data_source_id
    )


def _insert_user(engine, *kinds: str, username: str = "ada") -> uuid.UUID:
    """Insert a user with a data source of each kind."""
    user_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
        "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
        "VALUES (:id, 'Ada', :username, :email, 'us', true, false, true, 'female', 'regular', "
        "'monday', 'metric', 'euro')",
        id=user_id,
        username=username,
        email=f"{username}@example.com",
    )
    for kind in kinds:
        _execute(
            engine,
            "INSERT INTO health_data_sources (id, user_id, kind) VALUES (:id, :user_id, :kind)",
            id=uuid.uuid4(),
            user_id=user_id,
            kind=kind,
        )
    return user_id


def _insert_old(engine, table: str, user_id: uuid.UUID, day: date = _DAY, source: str = "manual") -> uuid.UUID:
    """Insert a row as it was stored before the revision."""
    row_id = uuid.uuid4()
    values = {"id": row_id, "user_id": user_id, "date": day, "source": source, "updated_at": _OLD_STAMP}
    _execute(engine, sa.insert(_table(engine, table)).values(**values, **_TABLES[table]))
    return row_id


def _insert_of(engine, table: str, user_id: uuid.UUID, kind: str) -> uuid.UUID:
    """Insert a row of one of the user's sources, as it is stored after the revision."""
    sources = _table(engine, "health_data_sources")
    source_id = sa.select(sources.c.id).where(sources.c.user_id == user_id, sources.c.kind == kind).scalar_subquery()
    row_id = uuid.uuid4()
    values = {"id": row_id, "user_id": user_id, "date": _DAY, "source": kind, "data_source_id": source_id}
    _execute(engine, sa.insert(_table(engine, table)).values(**values, **_TABLES[table]))
    return row_id


@_EACH_TABLE
class TestUpgrade:
    def test_a_row_is_given_the_source_that_wrote_it_and_an_unknown_source_is_manual(self, upgrade_db, table):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        user_id = _insert_user(upgrade_db, "manual", "garmin")
        _insert_user(upgrade_db, "manual", "garmin", username="bob")
        stored = {
            _insert_old(upgrade_db, table, user_id, date(2026, 10, day), source): kind
            for day, (source, kind) in enumerate(
                [("manual", "manual"), ("garmin", "garmin"), ("some-bridge", "manual")], start=1
            )
        }

        alembic_chain.upgrade(upgrade_db, _REVISION)

        rows = _rows(upgrade_db, _with_kinds(upgrade_db, table))
        assert {row.id: (row.source, row.kind, row.user_id, row.version) for row in rows} == {
            row_id: (kind, kind, user_id, 1) for row_id, kind in stored.items()
        }

    def test_a_garmin_row_of_a_user_without_a_garmin_source_gets_one(self, upgrade_db, table):
        """A Garmin Connect sync that ran between the two revisions may have stored one."""
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        _insert_old(upgrade_db, table, _insert_user(upgrade_db, "manual"), source="garmin")

        alembic_chain.upgrade(upgrade_db, _REVISION)

        assert [(row.source, row.kind) for row in _rows(upgrade_db, _with_kinds(upgrade_db, table))] == [
            ("garmin", "garmin")
        ]

    def test_a_row_is_stamped_so_sync_sends_it_again_with_its_source(self, upgrade_db, table):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        _insert_old(upgrade_db, table, _insert_user(upgrade_db, "manual"))

        alembic_chain.upgrade(upgrade_db, _REVISION)

        [row] = _rows(upgrade_db, sa.select(_table(upgrade_db, table).c.updated_at))
        assert row.updated_at > _OLD_STAMP

    def test_a_day_may_have_a_row_per_source_but_not_two_of_one(self, upgrade_db, table):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db, "manual", "garmin")

        _insert_of(upgrade_db, table, user_id, "manual")
        _insert_of(upgrade_db, table, user_id, "garmin")

        with pytest.raises(IntegrityError, match=f"uq_{table}_user_date_source"):
            _insert_of(upgrade_db, table, user_id, "manual")

    def test_a_source_with_records_cannot_be_deleted_but_its_user_can(self, upgrade_db, table):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db, "manual")
        _insert_of(upgrade_db, table, user_id, "manual")

        with pytest.raises(IntegrityError):
            _execute(upgrade_db, "DELETE FROM health_data_sources")
        _execute(upgrade_db, "DELETE FROM users WHERE id = :id", id=user_id)

        assert _rows(upgrade_db, sa.select(_table(upgrade_db, table).c.id)) == []


def test_a_night_with_a_garmin_sleep_id_is_garmins_whatever_its_source_says(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db, "manual", "garmin")
    _insert_old(upgrade_db, "health_sleep", user_id)
    _execute(upgrade_db, "UPDATE health_sleep SET garminconnect_sleep_id = '42'")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    [row] = _rows(upgrade_db, _with_kinds(upgrade_db, "health_sleep"))
    assert (row.source, row.kind) == ("garmin", "garmin")


@_EACH_TABLE
class TestDowngrade:
    def test_a_day_with_several_sources_keeps_the_first_in_the_default_order(self, upgrade_db, table):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        ada = _insert_user(upgrade_db, "client", "garmin", "manual")
        bob = _insert_user(upgrade_db, "client", "garmin", username="bob")
        kept = {
            ada: [_insert_of(upgrade_db, table, ada, kind) for kind in ("client", "garmin", "manual")][-1],
            bob: [_insert_of(upgrade_db, table, bob, kind) for kind in ("client", "garmin")][-1],
        }

        alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

        records = _table(upgrade_db, table)
        assert {row.user_id: row.id for row in _rows(upgrade_db, sa.select(records.c.id, records.c.user_id))} == kept
        assert "data_source_id" not in records.c
        with pytest.raises(IntegrityError, match=f"uq_{table}_user_date"):
            _insert_old(upgrade_db, table, ada)
