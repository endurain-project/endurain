"""The record-retention revision carries the environment's retentions into the settings; its downgrade drops both."""

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "6d1e9a4c7f25"
_REVISION = "3c7a5e9d1b48"
_COLUMNS = {"event_log_retention_days", "jobs_retention_days"}
_VARIABLES = ("EVENT_LOG_RETENTION_DAYS", "JOBS_RETENTION_DAYS")


@pytest.fixture(autouse=True)
def _no_variable_set(monkeypatch, tmp_path):
    """Run without either variable and outside any directory with a developer's ``.env``."""
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def _columns(upgrade_db) -> set[str]:
    return {column["name"] for column in sa.inspect(upgrade_db).get_columns("server_settings")}


def _stored(upgrade_db) -> tuple[int, int]:
    with upgrade_db.connect() as connection:
        row = connection.execute(sa.text("SELECT event_log_retention_days, jobs_retention_days FROM server_settings"))
        event_log_days, jobs_days = row.one()
        return event_log_days, jobs_days


def test_an_install_that_set_neither_variable_keeps_ninety_days(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _COLUMNS & _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _stored(upgrade_db) == (90, 90)


@pytest.mark.parametrize(
    ("event_log", "jobs", "stored"),
    [
        ("14", "400", (14, 400)),
        ("0", "0", (0, 0)),
        ("36500", "36500", (36500, 36500)),
        # A negative value also kept everything.
        ("-1", "-30", (0, 0)),
    ],
)
def test_the_upgrade_imports_the_variables_that_are_set(upgrade_db, monkeypatch, event_log, jobs, stored):
    monkeypatch.setenv("EVENT_LOG_RETENTION_DAYS", event_log)
    monkeypatch.setenv("JOBS_RETENTION_DAYS", jobs)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _stored(upgrade_db) == stored


def test_one_variable_is_imported_without_the_other(upgrade_db, monkeypatch):
    monkeypatch.setenv("JOBS_RETENTION_DAYS", "0")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _stored(upgrade_db) == (90, 0)


def test_a_variable_set_in_the_env_file_is_imported(upgrade_db, tmp_path):
    (tmp_path / ".env").write_text("JOBS_RETENTION_DAYS=30\nSOMETHING_ELSE=1\n")

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _stored(upgrade_db) == (90, 30)


@pytest.mark.parametrize("value", ["ninety", "36501"])
def test_a_value_startup_refused_stops_the_upgrade_before_it_changes_anything(upgrade_db, monkeypatch, value):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    monkeypatch.setenv("JOBS_RETENTION_DAYS", value)

    with pytest.raises(ValidationError, match="JOBS_RETENTION_DAYS"):
        alembic_chain.upgrade(upgrade_db, _REVISION)

    assert not _COLUMNS & _columns(upgrade_db)


def test_the_downgrade_drops_the_settings(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert not _COLUMNS & _columns(upgrade_db)
