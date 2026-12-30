"""The health-records revision lets a bulk import count and name health records; its downgrade drops both."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "2b6f8d3c9e51"
_REVISION = "e8a5c2f71d64"
_ITEMS = "activity_ingestion_job_items"
_COLUMNS = {"health_steps_id", "health_weight_id", "health_sleep_id"}


def _columns(engine, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns(table)}


def _execute(engine, statement: str, **values: object) -> None:
    with engine.begin() as connection:
        connection.execute(sa.text(statement), values)


@pytest.fixture
def imported(upgrade_db) -> dict[str, uuid.UUID]:
    """An import with a steps record, at the revision."""
    alembic_chain.upgrade(upgrade_db, _REVISION)
    ids = {name: uuid.uuid4() for name in ("user_id", "source_id", "steps_id", "job_id")}
    _execute(
        upgrade_db,
        "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
        "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
        "VALUES (:user_id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
        "'monday', 'metric', 'euro')",
        user_id=ids["user_id"],
    )
    _execute(
        upgrade_db,
        "INSERT INTO health_data_sources (id, user_id, kind) VALUES (:source_id, :user_id, 'garmin')",
        source_id=ids["source_id"],
        user_id=ids["user_id"],
    )
    _execute(
        upgrade_db,
        "INSERT INTO health_steps (id, user_id, date, steps, source, data_source_id) "
        "VALUES (:steps_id, :user_id, '2026-01-02', 9000, 'garmin', :source_id)",
        steps_id=ids["steps_id"],
        user_id=ids["user_id"],
        source_id=ids["source_id"],
    )
    _execute(
        upgrade_db,
        "INSERT INTO activity_ingestion_jobs (id, user_id, kind) VALUES (:job_id, :user_id, 'bulk_import')",
        job_id=ids["job_id"],
        user_id=ids["user_id"],
    )
    return ids


def _add_item(engine, ids: dict[str, uuid.UUID], steps_id: uuid.UUID | None) -> None:
    _execute(
        engine,
        "INSERT INTO activity_ingestion_job_items (id, job_id, outcome, health_steps_id) "
        "VALUES (:id, :job_id, 'created', :steps_id)",
        id=uuid.uuid4(),
        job_id=ids["job_id"],
        steps_id=steps_id,
    )


def _count_items(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(sa.text("SELECT count(*) FROM activity_ingestion_job_items")).scalar_one()


def test_the_upgrade_adds_the_counts_and_the_columns(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    assert not _COLUMNS & _columns(upgrade_db, _ITEMS)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _columns(upgrade_db, _ITEMS) >= _COLUMNS
    assert "health_records" in _columns(upgrade_db, "activity_ingestion_jobs")


def test_an_item_names_one_thing_and_goes_with_it(upgrade_db, imported):
    with pytest.raises(IntegrityError, match="one_target"):
        _add_item(upgrade_db, imported, None)
    _add_item(upgrade_db, imported, imported["steps_id"])

    _execute(upgrade_db, "DELETE FROM health_steps")

    assert _count_items(upgrade_db) == 0


def test_the_downgrade_drops_the_items_that_name_a_health_record(upgrade_db, imported):
    _add_item(upgrade_db, imported, imported["steps_id"])

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _count_items(upgrade_db) == 0
    assert not _COLUMNS & _columns(upgrade_db, _ITEMS)
    assert "health_records" not in _columns(upgrade_db, "activity_ingestion_jobs")
