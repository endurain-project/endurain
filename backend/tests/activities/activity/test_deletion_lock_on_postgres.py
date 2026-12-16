"""A single activity delete beside a write that changes its retained file, on PostgreSQL.

``delete_activity`` locks the row it reads, so it waits for a recompute that holds the row and then names the file the
row references, not the one it referenced before.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import update

import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.models as file_storage_models
from tests._factories.activities import make_activity_at
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

_START = datetime(2026, 3, 1, 8, tzinfo=UTC)


def _file_row(db, user_id: uuid.UUID, digit: str) -> uuid.UUID:
    row = file_storage_models.ActivityFile(
        user_id=user_id,
        sha256=digit * 64,
        storage_key=f"files/{uuid.uuid4()}.fit",
        extension=".fit",
        size_bytes=1,
        state="attached",
    )
    db.add(row)
    db.flush()
    return row.id


def test_a_delete_waits_for_the_write_that_replaces_the_file_and_names_the_new_one(committed_sessions, arrange, owner):
    def stored(db):
        activity_id = make_activity_at(db, owner.id, _START).id
        old, new = _file_row(db, owner.id, "a"), _file_row(db, owner.id, "b")
        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(file_id=old)
        )
        return activity_id, new

    activity_id, new_file = arrange(stored)

    with committed_sessions() as recompute:
        recompute.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(file_id=new_file)
        )

        def delete() -> list:
            with committed_sessions() as db:
                deleted = activity_crud.delete_activity(activity_id, owner.id, db, if_match="*")
                db.commit()
            return deleted

        worker = Worker(delete)
        wait_until_a_session_waits_for_a_lock(committed_sessions)
        recompute.commit()
        worker.join()

    assert worker.error is None
    assert [item.file_id for item in worker.result] == [new_file]
