"""The health data sources revision gives every user their sources and every steps row the source that wrote it."""

import uuid
from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "1e8c5a7f3d92"
_REVISION = "5d2f8b6a1c74"
_DAY = date(2026, 10, 1)
_OLD_STAMP = "2026-01-01T00:00:00+00:00"


def _execute(engine, statement: str, **values):
    with engine.begin() as connection:
        connection.execute(sa.text(statement), values)


def _rows(engine, statement: str, **values):
    with engine.connect() as connection:
        return connection.execute(sa.text(statement), values).all()


def _insert_user(engine, username: str = "ada") -> uuid.UUID:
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
    return user_id


def _insert_steps(engine, user_id: uuid.UUID, day: date = _DAY, source: str = "manual", steps: int = 100) -> uuid.UUID:
    """Insert a steps row as it was stored before the revision."""
    steps_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO health_steps (id, user_id, date, steps, source, updated_at) "
        "VALUES (:id, :user_id, :day, :steps, :source, :stamp)",
        id=steps_id,
        user_id=user_id,
        day=day,
        steps=steps,
        source=source,
        stamp=_OLD_STAMP,
    )
    return steps_id


def _insert_steps_of(engine, user_id: uuid.UUID, kind: str, steps: int) -> uuid.UUID:
    """Insert a steps row of one of the user's sources, as it is stored after the revision."""
    steps_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO health_steps (id, user_id, date, steps, source, data_source_id) "
        "SELECT :id, :user_id, :day, :steps, kind, id FROM health_data_sources "
        "WHERE user_id = :user_id AND kind = :kind",
        id=steps_id,
        user_id=user_id,
        day=_DAY,
        steps=steps,
        kind=kind,
    )
    return steps_id


def _insert_source(engine, user_id: uuid.UUID, kind: str, **columns) -> uuid.UUID:
    source_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO health_data_sources (id, user_id, kind, name, api_key_id) "
        "VALUES (:id, :user_id, :kind, :name, :api_key_id)",
        **{"id": source_id, "user_id": user_id, "kind": kind, "name": None, "api_key_id": None, **columns},
    )
    return source_id


def _kinds(engine, user_id: uuid.UUID) -> list[str]:
    return [
        row.kind
        for row in _rows(
            engine, "SELECT kind FROM health_data_sources WHERE user_id = :user_id ORDER BY kind", user_id=user_id
        )
    ]


class TestUpgrade:
    def test_every_user_gets_a_manual_source_and_an_empty_priority_per_metric(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        users = [_insert_user(upgrade_db, name) for name in ("ada", "bob")]

        alembic_chain.upgrade(upgrade_db, _REVISION)

        for user_id in users:
            assert _kinds(upgrade_db, user_id) == ["manual"]
            assert _rows(
                upgrade_db,
                "SELECT metric, data_source_ids, version FROM health_source_priorities "
                "WHERE user_id = :user_id ORDER BY metric",
                user_id=user_id,
            ) == [("sleep", [], 1), ("steps", [], 1), ("water", [], 1), ("weight", [], 1)]

    @pytest.mark.parametrize(
        "statement",
        [
            "INSERT INTO health_steps (id, user_id, date, steps, source) VALUES (:id, :user_id, :day, 100, 'garmin')",
            "INSERT INTO health_weight (id, user_id, date, weight_kg, source) "
            "VALUES (:id, :user_id, :day, 70, 'garmin')",
            "INSERT INTO health_sleep (id, user_id, date, source) VALUES (:id, :user_id, :day, 'garmin')",
            "INSERT INTO health_sleep (id, user_id, date, source, garminconnect_sleep_id) "
            "VALUES (:id, :user_id, :day, 'manual', '42')",
        ],
        ids=["steps", "weight", "sleep", "sleep-by-garmin-id"],
    )
    def test_a_user_with_a_garmin_record_gets_a_garmin_source(self, upgrade_db, statement):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        with_garmin, without = _insert_user(upgrade_db, "ada"), _insert_user(upgrade_db, "bob")
        _execute(
            upgrade_db,
            statement,
            id=uuid.uuid4(),
            user_id=with_garmin,
            day=_DAY,
        )

        alembic_chain.upgrade(upgrade_db, _REVISION)

        assert _kinds(upgrade_db, with_garmin) == ["garmin", "manual"]
        assert _kinds(upgrade_db, without) == ["manual"]

    def test_a_steps_row_is_given_the_source_that_wrote_it_and_an_unknown_source_is_manual(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        user_id = _insert_user(upgrade_db)
        stored = {
            _insert_steps(upgrade_db, user_id, date(2026, 10, day), source): kind
            for day, (source, kind) in enumerate(
                [("manual", "manual"), ("garmin", "garmin"), ("some-bridge", "manual")], start=1
            )
        }

        alembic_chain.upgrade(upgrade_db, _REVISION)

        rows = _rows(
            upgrade_db,
            "SELECT s.id, s.source, d.kind, d.user_id, s.version FROM health_steps s "
            "JOIN health_data_sources d ON d.id = s.data_source_id",
        )
        assert {row.id: (row.source, row.kind, row.user_id, row.version) for row in rows} == {
            steps_id: (kind, kind, user_id, 1) for steps_id, kind in stored.items()
        }

    def test_a_steps_row_is_stamped_so_sync_sends_it_again_with_its_source(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
        _insert_steps(upgrade_db, _insert_user(upgrade_db))

        alembic_chain.upgrade(upgrade_db, _REVISION)

        assert _rows(
            upgrade_db, "SELECT updated_at > CAST(:stamp AS timestamptz) FROM health_steps", stamp=_OLD_STAMP
        ) == [(True,)]

    def test_a_day_may_have_a_row_per_source_but_not_two_of_one(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        user_id = _insert_user(upgrade_db)
        for kind in ("manual", "garmin"):
            _insert_source(upgrade_db, user_id, kind)

        _insert_steps_of(upgrade_db, user_id, "manual", 4000)
        _insert_steps_of(upgrade_db, user_id, "garmin", 6000)

        with pytest.raises(IntegrityError, match="uq_health_steps_user_date_source"):
            _insert_steps_of(upgrade_db, user_id, "manual", 1)


class TestConstraints:
    @pytest.fixture
    def user_id(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        return _insert_user(upgrade_db)

    @pytest.fixture
    def key_id(self, upgrade_db, user_id):
        key_id = uuid.uuid4()
        _execute(
            upgrade_db,
            "INSERT INTO users_api_keys "
            "(id, user_id, name, key_hash, key_prefix, scopes, created_at, expires_at, is_active) VALUES "
            "(:id, :user_id, 'bridge', 'hash', 'prefix', '[]', now(), now() + interval '1 day', true)",
            id=key_id,
            user_id=user_id,
        )
        return key_id

    @pytest.mark.parametrize("kind", ["manual", "garmin"])
    def test_a_user_has_one_manual_and_one_garmin_source(self, upgrade_db, user_id, kind):
        _insert_source(upgrade_db, user_id, kind)

        with pytest.raises(IntegrityError, match="uq_health_data_sources_user_kind"):
            _insert_source(upgrade_db, user_id, kind)

    def test_a_user_may_have_several_client_sources(self, upgrade_db, user_id):
        _insert_source(upgrade_db, user_id, "client")
        _insert_source(upgrade_db, user_id, "client")

        assert _kinds(upgrade_db, user_id) == ["client", "client"]

    def test_an_unknown_kind_is_refused(self, upgrade_db, user_id):
        with pytest.raises(IntegrityError, match="ck_health_data_sources_kind"):
            _insert_source(upgrade_db, user_id, "fitbit")

    def test_only_a_client_source_has_a_name(self, upgrade_db, user_id):
        with pytest.raises(IntegrityError, match="ck_health_data_sources_name_client"):
            _insert_source(upgrade_db, user_id, "manual", name="Mine")

    def test_only_a_client_source_has_a_key_and_a_key_has_one_source(self, upgrade_db, user_id, key_id):
        with pytest.raises(IntegrityError, match="ck_health_data_sources_api_key_client"):
            _insert_source(upgrade_db, user_id, "manual", api_key_id=key_id)
        _insert_source(upgrade_db, user_id, "client", api_key_id=key_id)

        with pytest.raises(IntegrityError, match="uq_health_data_sources_api_key_id"):
            _insert_source(upgrade_db, user_id, "client", api_key_id=key_id)

    def test_deleting_the_key_leaves_the_source_without_one(self, upgrade_db, user_id, key_id):
        _insert_source(upgrade_db, user_id, "client", api_key_id=key_id)

        _execute(upgrade_db, "DELETE FROM users_api_keys WHERE id = :id", id=key_id)

        assert _rows(upgrade_db, "SELECT kind, api_key_id FROM health_data_sources") == [("client", None)]

    def test_an_unknown_metric_has_no_priority(self, upgrade_db, user_id):
        with pytest.raises(IntegrityError, match="ck_health_source_priorities_metric"):
            _execute(
                upgrade_db,
                "INSERT INTO health_source_priorities (id, user_id, metric) VALUES (:id, :user_id, 'poop')",
                id=uuid.uuid4(),
                user_id=user_id,
            )

    def test_a_source_with_records_cannot_be_deleted_but_its_user_can(self, upgrade_db, user_id):
        source_id = _insert_source(upgrade_db, user_id, "manual")
        _insert_steps_of(upgrade_db, user_id, "manual", 1)

        with pytest.raises(IntegrityError):
            _execute(upgrade_db, "DELETE FROM health_data_sources WHERE id = :id", id=source_id)
        _execute(upgrade_db, "DELETE FROM users WHERE id = :id", id=user_id)

        assert _rows(upgrade_db, "SELECT 1 FROM health_steps UNION ALL SELECT 1 FROM health_data_sources") == []

    def test_a_user_can_be_deleted_whichever_table_the_database_cascades_to_first(self, upgrade_db, user_id):
        """A restored dump creates the foreign keys in another order, and the cascades run in that order."""
        _insert_source(upgrade_db, user_id, "manual")
        _insert_steps_of(upgrade_db, user_id, "manual", 1)
        [[name]] = _rows(
            upgrade_db,
            "SELECT conname FROM pg_constraint WHERE conrelid = 'health_steps'::regclass "
            "AND confrelid = 'users'::regclass",
        )
        _execute(upgrade_db, f"ALTER TABLE health_steps DROP CONSTRAINT {name}")
        _execute(
            upgrade_db,
            f"ALTER TABLE health_steps ADD CONSTRAINT {name} "
            "FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE",
        )

        _execute(upgrade_db, "DELETE FROM users WHERE id = :id", id=user_id)

        assert _rows(upgrade_db, "SELECT 1 FROM health_steps") == []


class TestDowngrade:
    def test_a_day_with_several_sources_keeps_the_first_in_the_default_order(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        ada, bob = _insert_user(upgrade_db, "ada"), _insert_user(upgrade_db, "bob")
        for user_id, kinds in ((ada, ("client", "garmin", "manual")), (bob, ("client", "garmin"))):
            for kind in kinds:
                _insert_source(upgrade_db, user_id, kind)
        kept = {
            ada: [_insert_steps_of(upgrade_db, ada, kind, 1) for kind in ("client", "garmin", "manual")][-1],
            bob: [_insert_steps_of(upgrade_db, bob, kind, 1) for kind in ("client", "garmin")][-1],
        }

        alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

        assert {row.user_id: row.id for row in _rows(upgrade_db, "SELECT id, user_id FROM health_steps")} == kept
        with pytest.raises(IntegrityError, match="uq_health_steps_user_date"):
            _insert_steps(upgrade_db, ada)

    def test_the_tables_and_the_column_are_dropped(self, upgrade_db):
        alembic_chain.upgrade(upgrade_db, _REVISION)

        alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

        inspector = sa.inspect(upgrade_db)
        assert not {"health_data_sources", "health_source_priorities"} & set(inspector.get_table_names())
        assert "data_source_id" not in {column["name"] for column in inspector.get_columns("health_steps")}
