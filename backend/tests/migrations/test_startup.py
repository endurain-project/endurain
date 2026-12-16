"""Startup brings the schema and the data current under one lock, so replicas migrate one at a time."""

from pathlib import Path

import jasil.audit as jasil_audit
import pytest
import sqlalchemy as sa

import core.database as core_database
import migrations.startup as migrations_startup
import migrations.utils as migrations_utils
import modules.server_settings.audit_actions as server_settings_audit_actions
from tests._factories.migrations import make_migration
from tests._factories.users import audit_rows_of
from tests._helpers import alembic_chain

_APP_DIR = Path(__file__).resolve().parents[2] / "app"

#: The audit log's partitions for today and later, named ``jasil_audit_log_p<UTC date>``.
_AUDIT_PARTITIONS_FROM_TODAY = sa.text(
    "SELECT child.relname FROM pg_inherits"
    " JOIN pg_class child ON child.oid = pg_inherits.inhrelid"
    " JOIN pg_class parent ON parent.oid = pg_inherits.inhparent"
    " WHERE parent.relname = 'jasil_audit_log'"
    " AND child.relname >= 'jasil_audit_log_p' || to_char(now() AT TIME ZONE 'UTC', 'YYYYMMDD')"
)


@pytest.fixture
def startup_in_app_dir(monkeypatch):
    """Run startup as the process does: from the application directory, where ``alembic.ini`` lives."""
    monkeypatch.chdir(_APP_DIR)


def _lock_is_free() -> bool:
    """Try the migration lock from another session and release it again."""
    with core_database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as other:
        key = {"key": migrations_startup._MIGRATION_LOCK_KEY}
        taken = other.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), key).scalar_one()
        if taken:
            other.execute(sa.text("SELECT pg_advisory_unlock(:key)"), key)
        return taken


async def test_a_pending_data_migration_runs_while_the_lock_is_held(
    committed_sessions, startup_in_app_dir, monkeypatch
):
    with committed_sessions() as db:
        make_migration(db, 41)
        db.commit()
    held: list[bool] = []
    monkeypatch.setitem(migrations_utils._SYNC_MIGRATIONS, 41, lambda _db: held.append(not _lock_is_free()))

    await migrations_startup.migrate_schema_and_data()

    assert held == [True]
    assert _lock_is_free()


async def test_the_lock_is_released_when_a_step_fails(committed_sessions, startup_in_app_dir, monkeypatch):
    with committed_sessions() as db:
        make_migration(db, 41)
        db.commit()

    def fail(_db) -> None:
        raise RuntimeError("boom")

    monkeypatch.setitem(migrations_utils._SYNC_MIGRATIONS, 41, fail)

    with pytest.raises(RuntimeError, match="boom"):
        await migrations_startup.migrate_schema_and_data()

    assert _lock_is_free()


async def test_startup_on_a_current_database_changes_nothing(committed_sessions, startup_in_app_dir):
    with core_database.engine.connect() as connection:
        before = connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()

    await migrations_startup.migrate_schema_and_data()

    with core_database.engine.connect() as connection:
        assert connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == before


async def test_startup_creates_the_audit_partitions_a_downtime_outlasted(committed_sessions, startup_in_app_dir):
    # The partitions made ahead ran out while the instance was down: none is left for today.
    with core_database.engine.begin() as connection:
        for partition in connection.execute(_AUDIT_PARTITIONS_FROM_TODAY).scalars().all():
            connection.execute(sa.text(f'DROP TABLE "{partition}"'))

    await migrations_startup.migrate_schema_and_data()

    details = server_settings_audit_actions.SettingsChangeDetails(changed_fields=["units"])
    with committed_sessions() as db:
        jasil_audit.stage(db, server_settings_audit_actions.SETTINGS_UPDATE, details=details)
        db.commit()
    with committed_sessions() as db:
        assert len(audit_rows_of(db, server_settings_audit_actions.SETTINGS_UPDATE.id)) == 1


def _check_source(engine, revision: str | None) -> None:
    """Run the pre-flight check on a database at ``revision`` (no version table when ``None``)."""
    with engine.begin() as connection:
        if revision is not None:
            connection.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(sa.text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": revision})
        migrations_startup.require_known_revision(connection, alembic_chain.script_directory())


@pytest.mark.parametrize("revision", [None, alembic_chain.V0_21_HEAD, "b6cf67a93d94", "50ac9225ce4f"])
def test_the_pre_flight_lets_a_fresh_or_known_database_through(upgrade_db, revision):
    _check_source(upgrade_db, revision)


@pytest.mark.parametrize("revision", ["d54bdd779392", "c5cfe02a11c2", "353455bea2a5", "not-a-known-revision"])
def test_the_pre_flight_refuses_a_database_at_a_revision_the_script_does_not_know(upgrade_db, revision):
    with pytest.raises(RuntimeError, match=r"revision this release does not know.*upgrades only from v0\.21\.x"):
        _check_source(upgrade_db, revision)


class _Server:
    """A connection to a PostgreSQL server that answers the version, encoding, ICU and lz4 probes in that order."""

    class _Result:
        def __init__(self, value: int | str | bool) -> None:
            self._value = value

        def scalar_one(self) -> int | str | bool:
            return self._value

    def __init__(self, *, version: int, icu: bool, lz4: bool, encoding: str = "UTF8") -> None:
        self._answers = iter((version, encoding, icu, lz4))

    def execute(self, *_args, **_kwargs):
        return self._Result(next(self._answers))


def test_the_pre_flight_lets_a_server_with_icu_and_lz4_through(upgrade_db):
    with upgrade_db.connect() as connection:
        migrations_startup.require_server_features(connection)


def test_the_pre_flight_lets_postgresql_17_through():
    migrations_startup.require_server_features(_Server(version=170000, icu=True, lz4=True))


def test_the_pre_flight_refuses_a_server_older_than_postgresql_17():
    with pytest.raises(RuntimeError, match=r"PostgreSQL 16.*PostgreSQL 17 or later"):
        migrations_startup.require_server_features(_Server(version=160009, icu=True, lz4=True))


def test_the_pre_flight_refuses_a_database_that_is_not_utf8():
    with pytest.raises(RuntimeError, match=r"encoded in LATIN1.*UTF8"):
        migrations_startup.require_server_features(_Server(version=170000, icu=True, lz4=True, encoding="LATIN1"))


def test_the_pre_flight_refuses_a_server_built_without_icu_or_lz4():
    with pytest.raises(RuntimeError, match=r"ICU.*lz4"):
        migrations_startup.require_server_features(_Server(version=170000, icu=False, lz4=False))


def test_the_upgrade_runs_no_revision_on_a_server_the_pre_flight_refuses(
    committed_sessions, startup_in_app_dir, monkeypatch
):
    upgraded: list[str] = []
    monkeypatch.setattr(migrations_startup.command, "upgrade", lambda _config, revision: upgraded.append(revision))

    def refuse(_connection) -> None:
        raise RuntimeError("PostgreSQL lacks lz4")

    monkeypatch.setattr(migrations_startup, "require_server_features", refuse)

    with pytest.raises(RuntimeError, match="lz4"):
        migrations_startup.run_alembic_upgrade()
    assert upgraded == []
