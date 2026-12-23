"""The failed-file-reasons revision turns the stored names into objects without a reason; its downgrade reverses it."""

import json
import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "9a6e3d0b7c41"
_REVISION = "1e8c5a7f3d92"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")


def _insert_job(engine, failed_files: list | None) -> uuid.UUID:
    job_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activity_ingestion_jobs (id, user_id, kind, status, failed_files, created_at, updated_at, "
                "completed_at) "
                "VALUES (:id, :user_id, 'bulk_import', 'completed', CAST(:failed_files AS jsonb), now(), now(), now())"
            ).bindparams(
                id=job_id, user_id=_USER, failed_files=None if failed_files is None else json.dumps(failed_files)
            )
        )
    return job_id


def _stored(engine) -> dict[uuid.UUID, list | None]:
    with engine.connect() as connection:
        rows = connection.execute(sa.text("SELECT id, failed_files FROM activity_ingestion_jobs"))
        return {row.id: row.failed_files for row in rows}


def test_the_names_become_objects_in_order_and_come_back_on_a_downgrade(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'a', 'a', 'a@example.com', 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            ).bindparams(id=_USER)
        )
    names = ["z.gpx", 'a "quoted".fit', "manifest:7"]
    named = _insert_job(upgrade_db, names)
    clean = _insert_job(upgrade_db, [])
    other = _insert_job(upgrade_db, None)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _stored(upgrade_db) == {
        named: [{"name": name, "reason": None} for name in names],
        clean: [],
        other: None,
    }

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _stored(upgrade_db) == {named: names, clean: [], other: None}
