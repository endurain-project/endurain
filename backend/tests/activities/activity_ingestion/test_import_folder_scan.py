"""The scheduled scan imports what users drop into their import folders, once an administrator switched it on.

The folders are real directories, so a file's change time is the real one; the platform clock, which the scan reads,
starts at the current time and is moved past it.
"""

import os
import stat
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jasil.audit.models as audit_models
import pytest
from sqlalchemy import select, update

import core.config as core_config
import core.local_pool as core_local_pool
import modules.activities.activity_ingestion.background as ingestion_background
import modules.activities.activity_ingestion.bulk_import_service as bulk
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.scheduled_jobs as ingestion_scheduled_jobs
import modules.users.users.models as users_models
from tests._factories.garmin import activity_gpx
from tests._factories.ingestion import activities_of, all_jobs, stage_job
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import limit_account

_START = datetime(2026, 3, 1, 8, tzinfo=UTC)
_SETTLED = 180


def _ride(day: int) -> bytes:
    return activity_gpx(start=_START + timedelta(days=day), name="Ride")


def _drop(owner: object, files: dict[str, bytes]) -> Path:
    """Put files into the import folder named after ``owner``."""
    folder = Path(core_config.FILES_BULK_IMPORT_DIR) / str(owner)
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return folder


def _touch_after(path: Path, moment_ns: int) -> None:
    """Change a file until its change time is clearly later than a moment, whatever the file system's resolution."""
    while path.stat().st_ctime_ns < moment_ns + 5_000_000:
        path.chmod(path.stat().st_mode)


@pytest.fixture
def me(make_signed_in):
    return make_signed_in()


@pytest.fixture(autouse=True)
def _folders(monkeypatch, tmp_path):
    """Import folders of this test alone: the scan reads every folder there is."""
    root = tmp_path / "import-folders"
    root.mkdir()
    monkeypatch.setattr(core_config, "FILES_BULK_IMPORT_DIR", str(root))


@pytest.fixture
def switched_on(committed_sessions) -> None:
    with committed_sessions() as db:
        edit_server_settings(db, bulk_import_folder_scan_enabled=True)
        db.commit()


@pytest.fixture
def scan(platform, pool):
    """Run the scheduled job after some seconds passed, and what it queued."""

    def run(after: float = 0) -> None:
        platform.clock.advance(after)
        ingestion_scheduled_jobs.scan_import_folders()
        pool.drain()

    return run


@pytest.fixture
def ran_now(platform, committed_sessions):
    """Date the jobs so far to the platform clock, which a test moves ahead of the clock that dates new rows."""

    def apply() -> None:
        with committed_sessions() as db:
            db.execute(update(ingestion_models.ActivityIngestionJob).values(created_at=platform.clock.now()))
            db.commit()

    return apply


def _audit_rows(sessions) -> list[audit_models.AuditLog]:
    with sessions() as db:
        stmt = select(audit_models.AuditLog).where(audit_models.AuditLog.action_id.like("%import%"))
        return list(db.scalars(stmt))


def test_it_is_switched_off_until_an_administrator_asks_for_it(me, scan, committed_sessions):
    folder = _drop(me.user.id, {"a.gpx": _ride(1)})

    scan(after=_SETTLED)

    assert all_jobs(committed_sessions) == []
    assert (folder / "a.gpx").exists()


def test_it_runs_every_hour_on_one_replica():
    [job] = [
        job
        for job in ingestion_scheduled_jobs.recurring_jobs()
        if job.func is ingestion_scheduled_jobs.scan_import_folders
    ]

    assert (job.minutes, job.lock_name) == (60, ingestion_scheduled_jobs.IMPORT_FOLDER_SCAN_LOCK_NAME)


@pytest.mark.usefixtures("switched_on")
class TestWhatIsImported:
    def test_every_users_new_files_are_imported_for_them_and_removed(
        self, me, make_signed_in, scan, committed_sessions
    ):
        other = make_signed_in()
        mine = _drop(me.user.id, {"a.gpx": _ride(1), "sub/b.gpx": _ride(2), "notes.txt": b"n"})
        theirs = _drop(other.user.id, {"c.gpx": _ride(3)})

        scan(after=_SETTLED)

        assert len(activities_of(committed_sessions, me.user.id)) == 2
        assert len(activities_of(committed_sessions, other.user.id)) == 1
        assert [path.name for path in mine.rglob("*") if path.is_file()] == ["notes.txt"]
        assert list(theirs.iterdir()) == []
        assert {job.status for job in all_jobs(committed_sessions)} == {"completed"}

    def test_the_audit_trail_names_the_scan_as_the_origin_and_the_system_as_the_actor(
        self, me, scan, committed_sessions
    ):
        _drop(me.user.id, {"a.gpx": _ride(1)})

        scan(after=_SETTLED)

        [request] = [row for row in _audit_rows(committed_sessions) if "source" in row.details]
        assert request.details == {
            "source": "scheduled_scan",
            "file_count": None,
            "format": "generic",
            "reason": None,
        }
        assert (request.actor_type, request.target_owner_id) == ("system", str(me.user.id))

    def test_files_dropped_after_an_import_are_imported_by_the_next_scan(self, me, scan, committed_sessions):
        _drop(me.user.id, {"a.gpx": _ride(1)})
        scan(after=_SETTLED)
        _drop(me.user.id, {"b.gpx": _ride(2)})

        scan(after=3600)

        assert len(activities_of(committed_sessions, me.user.id)) == 2


@pytest.mark.usefixtures("switched_on")
class TestAFileThatIsStillWritten:
    def test_a_file_that_just_changed_waits_for_a_later_scan(self, me, scan, committed_sessions):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})

        scan()
        assert all_jobs(committed_sessions) == []
        assert (folder / "a.gpx").exists()

        scan(after=3600)
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    def test_a_copy_that_keeps_an_old_modification_time_is_new_all_the_same(self, me, scan, committed_sessions):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})
        os.utime(folder / "a.gpx", (0, 0))

        scan()

        assert all_jobs(committed_sessions) == []

    def test_it_does_not_hold_back_the_files_beside_it(self, me, platform, scan, committed_sessions):
        folder = _drop(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        settled_ns = (folder / "a.gpx").stat().st_ctime_ns
        _touch_after(folder / "b.gpx", settled_ns)
        between = settled_ns / 1e9 + 0.002 + bulk._SETTLE_SECONDS

        scan(after=between - platform.clock.now().timestamp())

        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert [path.name for path in folder.iterdir()] == ["b.gpx"]


@pytest.mark.usefixtures("switched_on")
class TestAFolderWithNothingToDo:
    def test_a_folder_without_an_importable_file_leaves_no_job_and_no_audit_row(
        self, me, scan, committed_sessions, tmp_path
    ):
        outside = tmp_path / "outside.gpx"
        outside.write_bytes(_ride(1))
        folder = _drop(me.user.id, {"notes.txt": b"n", ".hidden.gpx": _ride(2)})
        os.symlink(outside, folder / "link.gpx")

        scan(after=_SETTLED)

        assert all_jobs(committed_sessions) == []
        assert _audit_rows(committed_sessions) == []

    def test_a_folder_of_nobody_is_left_alone(self, me, scan, committed_sessions):
        unknown = _drop(uuid.uuid4(), {"a.gpx": _ride(1)})
        named_otherwise = _drop("import_errors", {"a.gpx": _ride(1)})
        (Path(core_config.FILES_BULK_IMPORT_DIR) / str(me.user.id)).write_bytes(b"a file, not a folder")

        scan(after=_SETTLED)

        assert all_jobs(committed_sessions) == []
        assert (unknown / "a.gpx").exists()
        assert (named_otherwise / "a.gpx").exists()

    def test_a_deactivated_users_folder_is_left_alone(self, make_signed_in, scan, committed_sessions):
        inactive = make_signed_in()
        folder = _drop(inactive.user.id, {"a.gpx": _ride(1)})
        with committed_sessions() as db:
            db.execute(update(users_models.Users).where(users_models.Users.id == inactive.user.id).values(active=False))
            db.commit()

        scan(after=_SETTLED)

        assert all_jobs(committed_sessions) == []
        assert (folder / "a.gpx").exists()

    def test_the_folder_of_an_account_that_may_not_import_in_bulk_is_left_alone(self, me, scan, committed_sessions):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)

        scan(after=_SETTLED)

        assert all_jobs(committed_sessions) == []
        assert _audit_rows(committed_sessions) == []
        assert (folder / "a.gpx").exists()

    def test_a_folder_that_went_away_is_not_ready(self, tmp_path):
        assert bulk._ready_folder_change(str(tmp_path / "gone"), bulk._generic_format(), 0) is None

    def test_a_file_that_goes_away_while_the_folder_is_read_is_passed_over(self, tmp_path, monkeypatch):
        (tmp_path / "gone.gpx").write_bytes(_ride(1))

        def went_away(_path):
            raise FileNotFoundError

        monkeypatch.setattr(bulk.os, "lstat", went_away)

        assert bulk._ready_folder_change(str(tmp_path), bulk._generic_format(), 2**40) is None


@pytest.mark.usefixtures("switched_on")
class TestAnotherImport:
    def _running(self, sessions, user_id: uuid.UUID) -> None:
        with sessions() as db:
            stage_job(db, user_id, kind=ingestion_constants.IngestionJobKind.BULK_IMPORT, import_source="generic")
            db.commit()

    def test_that_is_running_is_not_joined_and_leaves_no_refusal(self, me, scan, committed_sessions):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})
        self._running(committed_sessions, me.user.id)

        scan(after=_SETTLED)

        assert len(all_jobs(committed_sessions)) == 1
        assert _audit_rows(committed_sessions) == []
        assert (folder / "a.gpx").exists()

    def test_that_starts_while_the_folder_is_read_wins(self, me, make_signed_in, scan, committed_sessions, monkeypatch):
        users = sorted([me, make_signed_in()], key=lambda user: user.user.id)
        for day, user in enumerate(users):
            _drop(user.user.id, {"a.gpx": _ride(day)})
        self._running(committed_sessions, users[0].user.id)
        monkeypatch.setattr(ingestion_crud, "get_active_bulk_import_job_id", lambda _user_id, _db: None)

        scan(after=_SETTLED)

        assert activities_of(committed_sessions, users[0].user.id) == []
        assert len(activities_of(committed_sessions, users[1].user.id)) == 1

    def test_a_full_pool_leaves_the_folders_for_the_next_scan(self, me, platform, committed_sessions, monkeypatch):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})
        release = threading.Event()
        full = core_local_pool.BoundedPool("full", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", full)
        full.submit(release.wait, 10)
        platform.clock.advance(_SETTLED)
        try:
            ingestion_scheduled_jobs.scan_import_folders()
        finally:
            release.set()
            full.shutdown(wait=True)

        assert all_jobs(committed_sessions) == []
        assert (folder / "a.gpx").exists()


@pytest.mark.usefixtures("switched_on")
class TestFilesAnImportLeftBehind:
    @pytest.fixture
    def failed(self, me, scan, ran_now, monkeypatch) -> Path:
        """A folder too large for one import, whose first scan failed."""
        folder = _drop(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        monkeypatch.setattr(bulk.core_file_uploads, "MAX_ARCHIVE_MEMBERS", 1)
        scan(after=600)
        ran_now()
        return folder

    def test_a_failed_folder_is_not_tried_again_while_nothing_in_it_changes(self, failed, scan, committed_sessions):
        for _ in range(3):
            scan(after=3600)

        [job] = all_jobs(committed_sessions)
        assert job.status == "failed"
        assert sorted(path.name for path in failed.iterdir()) == ["a.gpx", "b.gpx"]

    def test_a_failed_folder_is_tried_again_a_day_later(self, failed, scan, committed_sessions, monkeypatch):
        monkeypatch.setattr(bulk.core_file_uploads, "MAX_ARCHIVE_MEMBERS", 100)

        scan(after=24 * 3600)

        assert sorted(job.status for job in all_jobs(committed_sessions)) == ["completed", "failed"]
        assert list(failed.iterdir()) == []

    def test_a_failed_folder_is_tried_again_once_a_file_is_taken_out(self, me, failed, scan, committed_sessions):
        with committed_sessions() as db:
            db.execute(update(ingestion_models.ActivityIngestionJob).values(created_at=datetime.now(UTC)))
            db.commit()
        (failed / "b.gpx").unlink()

        scan(after=3600)

        assert sorted(job.status for job in all_jobs(committed_sessions)) == ["completed", "failed"]
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    @pytest.mark.skipif(os.geteuid() == 0, reason="root can remove a file from a read-only folder")
    def test_files_that_cannot_be_removed_are_imported_once_and_not_every_day(
        self, me, scan, ran_now, committed_sessions
    ):
        folder = _drop(me.user.id, {"a.gpx": _ride(1)})
        folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            scan(after=600)
            ran_now()
            for _ in range(3):
                scan(after=24 * 3600)
        finally:
            folder.chmod(stat.S_IRWXU)

        [job] = all_jobs(committed_sessions)
        assert job.status == "completed"
        assert (folder / "a.gpx").exists()
