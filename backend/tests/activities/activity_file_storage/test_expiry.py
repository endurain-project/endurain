"""The daily expiry removes the retained files past the configured retention and leaves the others alone."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_file_storage.scheduled_jobs as file_jobs
import modules.activities.activity_file_storage.service as file_service
import modules.activities.computation as activities_computation
from tests._factories.activities import make_activity
from tests._factories.ingestion import retain_file, stored_bytes
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
        return created


def _retain(committed_sessions, storage, user, data: bytes, *, age_days: int, analysis_version: int | None = None):
    """Store an activity with a retained file stored ``age_days`` ago; return the activity id and the file row id."""
    version = activities_computation.ANALYSIS_VERSION if analysis_version is None else analysis_version
    with committed_sessions() as db:
        activity = make_activity(db, user.id, start_time=make_activity_start(data))
        db.execute(
            text("UPDATE activities SET analysis_version = :version WHERE id = :id"),
            {"version": version, "id": activity.id},
        )
        db.commit()
    file_id = retain_file(user.id, activity.id, data, storage)
    with committed_sessions() as db:
        db.execute(
            text("UPDATE activity_files SET created_at = now() - make_interval(days => :days) WHERE id = :id"),
            {"days": age_days, "id": file_id},
        )
        db.commit()
    return activity.id, file_id


def make_activity_start(data: bytes):
    """A distinct start per file, so the activities do not share a start."""
    return datetime(2024, 1, 1, tzinfo=UTC) + timedelta(hours=len(data) + sum(data) % 1000)


def _set_retention(committed_sessions, mode: str, days: int = 30) -> None:
    with committed_sessions() as db:
        edit_server_settings(db, activity_file_retention=mode, activity_file_retention_days=days)
        db.commit()


def _file_ids(committed_sessions) -> set[uuid.UUID]:
    with committed_sessions() as db:
        return set(db.scalars(select(file_models.ActivityFile.id)))


def _activity(committed_sessions, activity_id):
    with committed_sessions() as db:
        row = db.execute(
            select(
                activity_models.Activity.file_id, activity_models.Activity.version, activity_models.Activity.updated_at
            ).where(activity_models.Activity.id == activity_id)
        ).one()
        return row


def test_files_are_kept_forever_by_default(storage, committed_sessions, user):
    _activity_id, old = _retain(committed_sessions, storage, user, b"a", age_days=4000)

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == {old}
    assert stored_bytes(storage, f"files/{old}.fit.gz") == b"a"


def test_a_file_older_than_the_retention_is_removed_and_its_activity_loses_the_reference(
    storage, committed_sessions, user
):
    _set_retention(committed_sessions, "days", 30)
    old_activity, old = _retain(committed_sessions, storage, user, b"a", age_days=31)
    recent_activity, recent = _retain(committed_sessions, storage, user, b"bb", age_days=29)
    before = _activity(committed_sessions, old_activity)

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == {recent}
    assert stored_bytes(storage, f"files/{old}.fit.gz") is None
    assert stored_bytes(storage, f"files/{recent}.fit.gz") == b"bb"
    after = _activity(committed_sessions, old_activity)
    assert after.file_id is None
    assert (after.version, after.updated_at) == (before.version, before.updated_at)
    assert _activity(committed_sessions, recent_activity).file_id == recent


def test_no_retention_removes_every_stored_file(storage, committed_sessions, user):
    _set_retention(committed_sessions, "none")
    _activity_id, fresh = _retain(committed_sessions, storage, user, b"a", age_days=0)

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == set()
    assert stored_bytes(storage, f"files/{fresh}.fit.gz") is None


def test_a_file_an_activity_below_the_analysis_version_references_is_never_expired(storage, committed_sessions, user):
    _set_retention(committed_sessions, "none")
    activity_id, needed = _retain(committed_sessions, storage, user, b"a", age_days=400, analysis_version=0)

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == {needed}
    assert _activity(committed_sessions, activity_id).file_id == needed
    assert stored_bytes(storage, f"files/{needed}.fit.gz") == b"a"


def test_a_file_shared_with_an_activity_below_the_analysis_version_is_kept_for_both(storage, committed_sessions, user):
    _set_retention(committed_sessions, "none")
    current_id, shared = _retain(committed_sessions, storage, user, b"a", age_days=400)
    with committed_sessions() as db:
        other = make_activity(db, user.id, start_time=make_activity_start(b"zz"))
        db.commit()
        db.execute(
            text("UPDATE activities SET file_id = :file_id, analysis_version = 0 WHERE id = :id"),
            {"file_id": shared, "id": other.id},
        )
        db.commit()

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == {shared}
    assert _activity(committed_sessions, current_id).file_id == shared


def test_a_file_shared_by_activities_at_the_current_version_is_removed_from_all_of_them(
    storage, committed_sessions, user
):
    _set_retention(committed_sessions, "days", 30)
    first_id, shared = _retain(committed_sessions, storage, user, b"a", age_days=400)
    with committed_sessions() as db:
        second = make_activity(db, user.id, start_time=make_activity_start(b"zz"))
        db.commit()
        db.execute(
            text("UPDATE activities SET file_id = :file_id, analysis_version = :version WHERE id = :id"),
            {"file_id": shared, "version": activities_computation.ANALYSIS_VERSION, "id": second.id},
        )
        db.commit()

    file_jobs.sweep_orphaned_activity_files()

    assert _file_ids(committed_sessions) == set()
    assert _activity(committed_sessions, first_id).file_id is None
    assert _activity(committed_sessions, second.id).file_id is None


def test_a_missing_settings_row_expires_nothing(storage, committed_sessions, user):
    _activity_id, old = _retain(committed_sessions, storage, user, b"a", age_days=400)
    with committed_sessions() as db:
        db.execute(text("DELETE FROM server_settings"))
        db.commit()

    file_jobs.expire_retained_files()

    assert _file_ids(committed_sessions) == {old}


def test_an_expiry_and_a_better_source_recompute_of_the_same_activity_do_not_deadlock(
    committed_sessions, storage, user
):
    """Both take the activity before its file row, so whichever comes second waits and then finishes."""
    activity_id, file_id = _retain(committed_sessions, storage, user, b"old", age_days=40)

    with committed_sessions() as recompute:
        assert activity_integration.lock_for_recompute(activity_id, file_id, 10**6, recompute)
        expiry = Worker(lambda: file_service.expire_files(timedelta(days=30), 0))
        wait_until_a_session_waits_for_a_lock(committed_sessions)
        assert activity_integration.replace_file_id(activity_id, file_id, None, recompute)
        file_storage.mark_unreferenced(file_id, recompute)
        recompute.commit()
        expiry.join()

    assert expiry.error is None


def test_an_activity_sent_back_to_the_reprocess_while_the_expiry_waits_keeps_its_file(
    committed_sessions, storage, user
):
    activity_id, file_id = _retain(committed_sessions, storage, user, b"restored", age_days=40)

    with committed_sessions() as restore:
        restore.execute(text("UPDATE activities SET analysis_version = 0 WHERE id = :id"), {"id": activity_id})
        expiry = Worker(lambda: file_service.expire_files(timedelta(days=30), activities_computation.ANALYSIS_VERSION))
        wait_until_a_session_waits_for_a_lock(committed_sessions)
        restore.commit()
        expiry.join()

    assert expiry.error is None
    assert _activity(committed_sessions, activity_id).file_id == file_id


def test_a_failing_step_does_not_skip_the_others_and_the_job_still_fails(monkeypatch):
    calls = []

    def failing_expiry():
        calls.append("expire")
        raise RuntimeError("deadlock")

    monkeypatch.setattr(file_jobs, "expire_retained_files", failing_expiry)
    monkeypatch.setattr(file_jobs.activity_file_storage_service, "sweep", lambda _storage: calls.append("sweep") or 0)
    monkeypatch.setattr(
        file_jobs.core_blob_sweep, "sweep_unreferenced_blobs", lambda *_a, **_k: calls.append("legacy") or 0
    )

    with pytest.raises(RuntimeError, match="deadlock"):
        file_jobs.sweep_orphaned_activity_files()

    assert calls == ["expire", "sweep", "legacy"]
