"""The deferral-count revision adds a not-null counter that starts every existing job at 0; its downgrade drops it."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "07f858e6501c"
_REVISION = "a3e7c1d94b28"
_COMMENT = "Rate-limit deferrals in a row since a refresh last recorded progress"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")
_WINDOW = datetime(2026, 1, 1, tzinfo=UTC)


def _columns(upgrade_db) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(upgrade_db).get_columns("activity_ingestion_jobs")}


def _insert_user(engine, user_id: uuid.UUID) -> None:
    name = f"user{user_id.int}"
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, :name, :name, :email, 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            ).bindparams(id=user_id, name=name, email=f"{name}@example.com")
        )


def _insert_deferred_refresh(engine, user_id: uuid.UUID) -> uuid.UUID:
    job_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_ingestion_jobs (id, user_id, kind, provider, window_start, window_end, status, "
                "created_at, updated_at) VALUES (:id, :user_id, 'refresh', 'strava', :window, :window, 'deferred', "
                ":window, :window)"
            ).bindparams(id=job_id, user_id=user_id, window=_WINDOW)
        )
    return job_id


def test_the_upgrade_adds_a_not_null_commented_counter_that_starts_existing_jobs_at_zero(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db, _USER)
    job_id = _insert_deferred_refresh(upgrade_db, _USER)
    assert "deferrals_without_progress" not in _columns(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    column = _columns(upgrade_db)["deferrals_without_progress"]
    assert column["nullable"] is False
    assert isinstance(column["type"], sa.Integer)
    assert column["default"] == "0"
    assert column["comment"] == _COMMENT
    with upgrade_db.connect() as connection:
        count = connection.execute(
            sa.text("SELECT deferrals_without_progress FROM activity_ingestion_jobs WHERE id = :id").bindparams(
                id=job_id
            )
        ).scalar_one()
    assert count == 0


def test_the_downgrade_drops_the_column(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert "deferrals_without_progress" not in _columns(upgrade_db)
