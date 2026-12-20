"""The daily sweep is a database query: it resolves what a crash or a lost event left, and lists no storage."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import jasil.runtime as platform_runtime
import pytest
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import delete, select, text

import migrations.activity_reprocess as reprocess_job
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_file_storage.scheduled_jobs as file_jobs
import modules.activities.activity_file_storage.service as file_storage_service
import modules.activities.activity_ingestion.migration_service as ingestion_migration
import modules.activities.computation as activities_computation
from tests._factories.activities import make_activity, make_activity_at
from tests._factories.ingestion import age_stored_objects, retain_file, store_legacy_file, stored_bytes
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker
from tests.performance import _support as support

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_State = activity_file_storage_constants.ActivityFileState


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _age(committed_sessions, file_id: uuid.UUID, days: float = 2) -> None:
    with committed_sessions() as db:
        db.execute(
            text("UPDATE activity_files SET updated_at = now() - make_interval(days => :days) WHERE id = :id"),
            {"days": days, "id": file_id},
        )
        db.commit()


def _ids(committed_sessions) -> set[uuid.UUID]:
    with committed_sessions() as db:
        return set(db.scalars(select(file_models.ActivityFile.id)).all())


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
        return created


def test_a_crashed_upload_older_than_a_day_loses_its_blob_and_row(storage, committed_sessions, user):
    crashed = file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)
    _age(committed_sessions, crashed.ref.file_id)

    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, crashed.ref.storage_key) is None
    assert _ids(committed_sessions) == set()


def test_a_recent_pending_row_may_belong_to_an_upload_still_running(storage, committed_sessions, user):
    recent = file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)

    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, recent.ref.storage_key) == b"a"
    assert _ids(committed_sessions) == {recent.ref.file_id}


def test_an_upload_taking_a_pending_row_again_keeps_it_from_the_sweep(storage, committed_sessions, user):
    first = file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)
    _age(committed_sessions, first.ref.file_id)
    file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)

    file_jobs.sweep_orphaned_activity_files()

    assert _ids(committed_sessions) == {first.ref.file_id}


def _delete_without_the_event(committed_sessions, user_id: uuid.UUID) -> None:
    """Delete the user's activities as the delete paths do, leaving a tombstone, and publish no ``activity.deleted``."""
    with committed_sessions() as db:
        activity_crud.delete_activities_batch_for_user(user_id, 100, db)
        db.commit()


def _age_tombstones(committed_sessions, days: float) -> None:
    with committed_sessions() as db:
        db.execute(text("UPDATE activity_deletions SET deleted_at = now() - make_interval(days => :d)"), {"d": days})
        db.commit()


def test_a_file_whose_deletion_event_was_lost_is_removed_by_the_sweep(storage, committed_sessions, user):
    with committed_sessions() as db:
        activity = make_activity(db, user.id)
        db.commit()
    lost = retain_file(user.id, activity.id, b"a", storage)
    _delete_without_the_event(committed_sessions, user.id)

    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, f"files/{lost}.fit.gz") is None
    assert _ids(committed_sessions) == set()


def test_a_file_another_activity_still_references_survives_the_deletion_of_the_first(storage, committed_sessions, user):
    with committed_sessions() as db:
        gone = make_activity(db, user.id)
        kept = make_activity_at(db, user.id, gone.start_time + timedelta(days=1))
        db.commit()
    shared = retain_file(user.id, gone.id, b"a", storage)
    with committed_sessions() as db:
        assert activity_integration.set_file_id(kept.id, shared, db)
        db.commit()
    with committed_sessions() as db:
        activity_crud.delete_activity(gone.id, user.id, db, if_match="*")
        db.commit()

    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, f"files/{shared}.fit.gz") == b"a"
    assert _ids(committed_sessions) == {shared}


def test_the_sweep_locks_no_file_an_activity_still_references(storage, committed_sessions, user):
    # Only an unreferenced candidate is locked and checked again, so a transaction holding a file that a remaining
    # activity references does not hold the sweep up.
    with committed_sessions() as db:
        gone = make_activity_at(db, user.id, _NOW)
        kept = make_activity_at(db, user.id, _NOW + timedelta(days=1))
        db.commit()
    shared = retain_file(user.id, gone.id, b"a", storage)
    with committed_sessions() as db:
        assert activity_integration.set_file_id(kept.id, shared, db)
        db.commit()
    with committed_sessions() as db:
        activity_crud.delete_activity(gone.id, user.id, db, if_match="*")
        db.commit()

    with committed_sessions() as holder:
        holder.execute(text("SELECT id FROM activity_files WHERE id = :id FOR SHARE"), {"id": shared})
        sweep = Worker(file_jobs.sweep_orphaned_activity_files)
        sweep.join()
        holder.rollback()

    assert sweep.error is None
    assert _ids(committed_sessions) == {shared}


def test_a_deletion_older_than_the_window_is_no_longer_read(storage, committed_sessions, user):
    with committed_sessions() as db:
        activity = make_activity(db, user.id)
        db.commit()
    lost = retain_file(user.id, activity.id, b"a", storage)
    _delete_without_the_event(committed_sessions, user.id)
    _age_tombstones(committed_sessions, activity_file_storage_constants.DELETION_WINDOW.days + 1)

    file_jobs.sweep_orphaned_activity_files()

    assert _ids(committed_sessions) == {lost}


def test_a_sweep_skipped_for_days_still_finds_a_deletion_inside_the_window(storage, committed_sessions, user):
    with committed_sessions() as db:
        activity = make_activity(db, user.id)
        db.commit()
    lost = retain_file(user.id, activity.id, b"a", storage)
    _delete_without_the_event(committed_sessions, user.id)
    _age_tombstones(committed_sessions, activity_file_storage_constants.DELETION_WINDOW.days - 1)

    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, f"files/{lost}.fit.gz") is None
    assert lost not in _ids(committed_sessions)


def test_the_net_pages_through_more_deletions_than_a_batch(storage, committed_sessions, user, monkeypatch):
    monkeypatch.setattr(activity_file_storage_constants, "BATCH_SIZE", 2)
    with committed_sessions() as db:
        activities = [make_activity_at(db, user.id, _NOW + timedelta(days=day)) for day in range(5)]
        db.commit()
    files = [retain_file(user.id, activity.id, bytes([index]), storage) for index, activity in enumerate(activities)]
    _delete_without_the_event(committed_sessions, user.id)

    file_jobs.sweep_orphaned_activity_files()

    assert not _ids(committed_sessions) & set(files)


def test_the_net_reads_no_attached_row_of_a_user_who_deleted_nothing(storage, committed_sessions, user):
    with committed_sessions() as db:
        bystander = make_user(db)
        untouched = make_activity(db, bystander.id)
        db.commit()
    kept = retain_file(bystander.id, untouched.id, b"a", storage)
    _age(committed_sessions, kept, days=30)

    with support.captured_statements() as seen:
        file_jobs.sweep_orphaned_activity_files()

    attached_reads = [
        statement.statement
        for statement in seen
        if "FROM activity_files" in statement.statement and "attached" in str(statement.parameters)
    ]
    assert not attached_reads, "the net reads no attached row it has no tombstone for"
    assert _ids(committed_sessions) == {kept}


def test_a_deleting_row_whose_blob_could_not_be_deleted_stays_and_is_retried(
    storage, committed_sessions, user, break_storage
):
    staged = file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)
    with committed_sessions() as db:
        db.execute(text("UPDATE activity_files SET state = 'deleting'"))
        db.commit()
    break_storage(delete=StorageBackendUnavailableError("down"))
    file_jobs.sweep_orphaned_activity_files()
    assert _ids(committed_sessions) == {staged.ref.file_id}, "the row names the blob until it is deleted"

    break_storage()
    file_jobs.sweep_orphaned_activity_files()

    assert stored_bytes(storage, staged.ref.storage_key) is None
    assert _ids(committed_sessions) == set()


def test_an_unavailable_storage_logs_one_warning_for_the_files_it_could_not_delete(
    storage, committed_sessions, user, break_storage, caplog
):
    for data in (b"a", b"b", b"c"):
        file_storage.stage_file(user.id, _sha(data), ".fit", data, storage)
    with committed_sessions() as db:
        db.execute(text("UPDATE activity_files SET state = 'deleting'"))
        db.commit()

    assert file_storage_service.sweep(break_storage(delete=StorageBackendUnavailableError("down"))) == 0

    assert [record.failed for record in caplog.records if record.levelname == "WARNING"] == [3]
    assert len(_ids(committed_sessions)) == 3


def test_the_row_sweep_lists_no_storage(storage, committed_sessions, user):
    crashed = file_storage.stage_file(user.id, _sha(b"a"), ".fit", b"a", storage)
    _age(committed_sessions, crashed.ref.file_id)

    with patch.object(type(storage), "iter_objects", side_effect=AssertionError("listed")) as listing:
        assert file_storage_service.sweep(storage) == 1
    listing.assert_not_called()


class TestLegacyFiles:
    def test_deletes_the_file_of_an_activity_that_is_gone_and_spares_files_with_a_row(
        self, storage, committed_sessions, user, tmp_path
    ):
        with committed_sessions() as db:
            alive = make_activity(db, user.id)
            holder = make_activity(db, user.id)
            db.commit()
        with_row = retain_file(user.id, holder.id, b"row", storage)
        orphan = uuid.uuid4()
        store_legacy_file(alive.id, b"alive", storage)
        store_legacy_file(orphan, b"orphan", storage)
        storage.save(AREA, "upload_staging/staged.fit", b"staged")
        age_stored_objects(tmp_path, 2 * 3600)
        recent = uuid.uuid4()
        store_legacy_file(recent, b"just written", storage)

        file_jobs.sweep_orphaned_activity_files()

        assert file_storage.read_file(orphan, None, storage) is None
        assert file_storage.read_file(alive.id, None, storage) == (".fit", b"alive")
        assert file_storage.read_file(recent, None, storage) is not None, "its activity row may not have committed"
        assert stored_bytes(storage, f"files/{with_row}.fit.gz") == b"row"
        assert stored_bytes(storage, "upload_staging/staged.fit") == b"staged"


class TestAdoptedLegacyFiles:
    """A file adopted at its ``processed/`` key is named by its row, whichever activity the key carries."""

    @staticmethod
    def _adopt_for_two(committed_sessions, user_id: uuid.UUID, data: bytes):
        """Adopt one legacy blob for two activities of a user, under the key of the first."""
        with committed_sessions() as db:
            owner_of_key = make_activity(db, user_id)
            sharer = make_activity(db, user_id, start_time=owner_of_key.start_time.replace(day=2))
            db.commit()
        with committed_sessions() as db:
            staged = file_storage.stage_adoption(owner_of_key.id, user_id, _sha(data), ".fit", len(data), db)
            for activity_id in (owner_of_key.id, sharer.id):
                assert activity_integration.set_file_id(activity_id, staged.ref.file_id, db)
            file_storage.mark_attached(staged.ref.file_id, db)
            db.commit()
        return owner_of_key.id, sharer.id, staged.ref

    def test_the_blob_a_row_names_survives_the_deletion_of_the_activity_its_key_carries(
        self, storage, committed_sessions, user, tmp_path
    ):
        data = b"shared bytes"
        owner_of_key, sharer, ref = self._adopt_for_two(committed_sessions, user.id, data)
        store_legacy_file(owner_of_key, data, storage)
        with committed_sessions() as db:
            db.execute(delete(activity_models.Activity).where(activity_models.Activity.id == owner_of_key))
            db.commit()
        age_stored_objects(tmp_path, 2 * 3600)

        file_jobs.sweep_orphaned_activity_files()

        assert ref.storage_key == f"processed/{owner_of_key}.fit"
        assert stored_bytes(storage, ref.storage_key) == data
        assert file_storage.read_file(sharer, ref, storage) == (".fit", data)

    def test_settling_deletes_the_activitys_own_blob_whatever_extension_the_shared_row_has(
        self, storage, committed_sessions, user
    ):
        data = b"identical bytes"
        with committed_sessions() as db:
            first = make_activity(db, user.id)
            second = make_activity(db, user.id, start_time=first.start_time.replace(day=2))
            db.commit()
        store_legacy_file(first.id, data, storage, extension=".fit")
        store_legacy_file(second.id, data, storage, extension=".gpx")
        for activity_id, extension in ((first.id, ".fit"), (second.id, ".gpx")):
            with committed_sessions() as db:
                staged = file_storage.stage_adoption(activity_id, user.id, _sha(data), extension, len(data), db)
                assert activity_integration.set_file_id(activity_id, staged.ref.file_id, db)
                file_storage.mark_attached(staged.ref.file_id, db)
                db.commit()
            file_storage.settle_adopted_file(activity_id, staged, data, storage)

        assert stored_bytes(storage, f"processed/{first.id}.fit") == data
        assert stored_bytes(storage, f"processed/{second.id}.gpx") is None

    @pytest.mark.usefixtures("compression_requests")
    def test_the_blob_of_a_leg_whose_visit_failed_is_kept(
        self, storage, isolation, committed_sessions, user, tmp_path, monkeypatch
    ):
        # The failure stamps the leg with no file row; its blob may be its own recording, so the sweep keeps it.
        with committed_sessions() as db:
            parent = make_activity(db, user.id)
            leg = make_activity(db, user.id, parent_activity_id=parent.id)
            db.commit()
        store_legacy_file(leg.id, b"own recording", storage)

        def broken(_activity_id, _storage):
            raise RuntimeError("boom")

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", broken)
        reprocess_job.run_batch(storage, isolation, platform_runtime.get_active_platform().state, None)
        with committed_sessions() as db:
            row = db.get(activity_models.Activity, leg.id)
            assert (row.analysis_version, row.file_id) == (activities_computation.ANALYSIS_VERSION, None)
        age_stored_objects(tmp_path, 2 * 3600)

        file_jobs.sweep_orphaned_activity_files()

        assert stored_bytes(storage, f"processed/{leg.id}.fit") == b"own recording"

    def test_the_blob_of_a_leg_the_walk_has_not_visited_is_kept(self, storage, committed_sessions, user, tmp_path):
        # It may be the leg's own recording, which only the walk tells from a copy of the multisport file.
        with committed_sessions() as db:
            parent = make_activity(db, user.id)
            leg = make_activity(db, user.id, parent_activity_id=parent.id)
            db.commit()
        store_legacy_file(leg.id, b"own recording", storage)
        age_stored_objects(tmp_path, 2 * 3600)

        file_jobs.sweep_orphaned_activity_files()

        assert stored_bytes(storage, f"processed/{leg.id}.fit") == b"own recording"

    def test_the_blob_of_a_standalone_activity_not_yet_adopted_is_kept(
        self, storage, committed_sessions, user, tmp_path
    ):
        with committed_sessions() as db:
            waiting = make_activity(db, user.id)
            db.commit()
        store_legacy_file(waiting.id, b"not yet adopted", storage)
        age_stored_objects(tmp_path, 2 * 3600)

        file_jobs.sweep_orphaned_activity_files()

        assert stored_bytes(storage, f"processed/{waiting.id}.fit") == b"not yet adopted"

    def test_the_blob_of_an_activity_with_a_row_of_its_own_is_deleted_when_no_row_names_it(
        self, storage, committed_sessions, user, tmp_path
    ):
        with committed_sessions() as db:
            adopted = make_activity(db, user.id)
            db.commit()
        row = retain_file(user.id, adopted.id, b"row", storage)
        store_legacy_file(adopted.id, b"left over", storage)
        age_stored_objects(tmp_path, 2 * 3600)

        file_jobs.sweep_orphaned_activity_files()

        assert stored_bytes(storage, f"processed/{adopted.id}.fit") is None
        assert stored_bytes(storage, f"files/{row}.fit.gz") == b"row"
