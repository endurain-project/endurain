"""The one-open-range-refresh revision keeps the newest open range refresh of each user and provider, fails the
others as the stale-job sweep does, and builds the unique index; its downgrade drops the index only."""

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "eb8a53629ad5"
_REVISION = "07f858e6501c"
_INDEX = "uq_activity_ingestion_jobs_user_provider_open_range_refresh"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")
_OTHER_USER = uuid.UUID("00000000-0000-0000-0000-000000000002")
_WINDOW = datetime(2026, 1, 1, tzinfo=UTC)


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


def _insert_job(
    engine,
    user_id: uuid.UUID,
    *,
    created_at: datetime,
    provider: str | None = "strava",
    kind: str = "refresh",
    windowed: bool = True,
    completed: bool = False,
    status: str = "processing",
    staged_key: str | None = None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    job_id = job_id or uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_ingestion_jobs (id, user_id, kind, provider, window_start, window_end, status, "
                "staged_key, created_at, updated_at, completed_at) VALUES (:id, :user_id, :kind, :provider, "
                ":window_start, :window_end, :status, :staged_key, :created_at, :created_at, :completed_at)"
            ).bindparams(
                id=job_id,
                user_id=user_id,
                kind=kind,
                provider=provider,
                window_start=_WINDOW if windowed else None,
                window_end=_WINDOW if windowed else None,
                status="completed" if completed else status,
                staged_key=staged_key,
                created_at=created_at,
                completed_at=created_at if completed else None,
            )
        )
    return job_id


def _at(day: int) -> datetime:
    return datetime(2026, 12, day, 8, 0, tzinfo=UTC)


def _row(engine, job_id: uuid.UUID):
    with engine.connect() as connection:
        return connection.execute(
            sa.text(
                "SELECT status, error_code, staged_key, completed_at, updated_at FROM activity_ingestion_jobs "
                "WHERE id = :id"
            ).bindparams(id=job_id)
        ).one()


def _index_exists(engine) -> bool:
    return _INDEX in {index["name"] for index in sa.inspect(engine).get_indexes("activity_ingestion_jobs")}


@pytest.fixture
def users(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    for user_id in (_USER, _OTHER_USER):
        _insert_user(upgrade_db, user_id)
    return upgrade_db


def test_the_upgrade_keeps_the_newest_open_range_refresh_per_user_and_provider_and_fails_the_others(users):
    oldest = _insert_job(users, _USER, created_at=_at(1))
    newest = _insert_job(users, _USER, created_at=_at(3), status="deferred")
    middle = _insert_job(users, _USER, created_at=_at(2), staged_key="stale-blob")
    other_provider = _insert_job(users, _USER, created_at=_at(1), provider="garminconnect")
    other_user = _insert_job(users, _OTHER_USER, created_at=_at(1))

    alembic_chain.upgrade(users, _REVISION)

    failed = [_row(users, job_id) for job_id in (oldest, middle)]
    for row in failed:
        assert (row.status, row.error_code, row.staged_key) == ("failed", "processing_failed", None)
        assert row.completed_at is not None
        assert row.updated_at == row.completed_at
    assert _row(users, newest).status == "deferred"
    assert [_row(users, job_id).status for job_id in (other_provider, other_user)] == ["processing"] * 2
    assert _index_exists(users)


def test_the_upgrade_breaks_a_tie_on_the_creation_time_by_the_higher_id(users):
    low = _insert_job(users, _USER, created_at=_at(1), job_id=uuid.UUID(int=1))
    high = _insert_job(users, _USER, created_at=_at(1), job_id=uuid.UUID(int=2))

    alembic_chain.upgrade(users, _REVISION)

    assert (_row(users, low).status, _row(users, high).status) == ("failed", "processing")


def test_the_upgrade_leaves_default_refreshes_finished_jobs_and_other_kinds_alone(users):
    jobs = [
        _insert_job(users, _USER, created_at=_at(1), windowed=False),
        _insert_job(users, _USER, created_at=_at(2), windowed=False),
        _insert_job(users, _USER, created_at=_at(1), completed=True),
        _insert_job(users, _USER, created_at=_at(2), completed=True),
        _insert_job(users, _USER, created_at=_at(1), kind="upload", staged_key="a.gpx", status="pending"),
        _insert_job(users, _USER, created_at=_at(2), kind="upload", staged_key="b.gpx", status="pending"),
        _insert_job(users, _USER, created_at=_at(1), provider=None),
        _insert_job(users, _USER, created_at=_at(2), provider=None),
    ]
    before = [_row(users, job_id) for job_id in jobs]

    alembic_chain.upgrade(users, _REVISION)

    assert [_row(users, job_id) for job_id in jobs] == before


def test_the_index_refuses_a_second_open_range_refresh_and_accepts_a_closed_or_default_one(users):
    alembic_chain.upgrade(users, _REVISION)
    _insert_job(users, _USER, created_at=_at(1))

    _insert_job(users, _USER, created_at=_at(2), completed=True)
    _insert_job(users, _USER, created_at=_at(2), windowed=False)
    _insert_job(users, _USER, created_at=_at(2), provider="garminconnect")
    with pytest.raises(sa.exc.IntegrityError):
        _insert_job(users, _USER, created_at=_at(3))


def test_the_downgrade_drops_the_index_and_leaves_the_failed_jobs_failed(users):
    older = _insert_job(users, _USER, created_at=_at(1))
    _insert_job(users, _USER, created_at=_at(2))
    alembic_chain.upgrade(users, _REVISION)

    alembic_chain.downgrade(users, _PREVIOUS_HEAD)

    assert not _index_exists(users)
    assert _row(users, older).status == "failed"
