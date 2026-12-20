"""The compression walk's module-side surface: list, compress and repoint, and delete the replaced blobs."""

import gzip
import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers
import pytest
from sqlalchemy import select, text

import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.crud as file_crud
import modules.activities.activity_file_storage.files as activity_file_storage_files
import modules.activities.activity_file_storage.migration_service as migration_service
import modules.activities.activity_file_storage.models as file_models
from core import database as core_database
from tests._factories.ingestion import make_file_row
from tests._factories.profile import FaultyStorage
from tests._factories.users import make_user

AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_DATA = b"<gpx>" + b"track point " * 200 + b"</gpx>"
_NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
        return created


def _uncompressed(user_id: uuid.UUID, storage, *, data: bytes = _DATA, prefix: str = "files", attached=True):
    key = f"{prefix}/{uuid.uuid4()}.fit"
    ref = make_file_row(user_id, data, storage_key=key, attached=attached)
    storage.save(AREA, key, data)
    return ref


def _recorded(committed_sessions) -> dict[str, datetime]:
    with committed_sessions() as db:
        return {
            row.storage_key: row.replaced_at for row in db.scalars(select(file_models.ActivityFileReplacedBlob)).all()
        }


def _record(committed_sessions, key: str, replaced_at: datetime) -> None:
    with committed_sessions() as db:
        file_crud.add_replaced_blob(key, replaced_at, db)
        db.commit()


def _key_of(committed_sessions, file_id: uuid.UUID) -> str | None:
    with committed_sessions() as db:
        return db.scalars(
            select(file_models.ActivityFile.storage_key).where(file_models.ActivityFile.id == file_id)
        ).first()


class TestCompressFile:
    def test_writes_the_gz_blob_repoints_the_row_and_records_the_old_key_with_the_time(
        self, storage, committed_sessions, user
    ):
        ref = _uncompressed(user.id, storage)
        new_key = activity_file_storage_files.file_key(ref.file_id, ref.extension)

        assert migration_service.compress_file(ref, storage, _NOW) is True
        old_key = ref.storage_key

        assert _key_of(committed_sessions, ref.file_id) == new_key
        assert _recorded(committed_sessions) == {old_key: _NOW}
        stored = storage.get(AREA, new_key)
        assert stored is not None
        assert gzip.decompress(stored) == _DATA
        assert storage.get(AREA, old_key) == _DATA

    def test_a_missing_blob_returns_false_and_leaves_the_row(self, storage, committed_sessions, user):
        ref = make_file_row(user.id, _DATA, storage_key=f"files/{uuid.uuid4()}.fit")

        assert migration_service.compress_file(ref, storage, _NOW) is False

        assert _key_of(committed_sessions, ref.file_id) == ref.storage_key
        assert _recorded(committed_sessions) == {}
        assert storage.get(AREA, activity_file_storage_files.file_key(ref.file_id, ref.extension)) is None

    def test_a_processed_row_moves_to_the_files_prefix(self, storage, committed_sessions, user):
        ref = _uncompressed(user.id, storage, prefix="processed")
        new_key = activity_file_storage_files.file_key(ref.file_id, ref.extension)

        assert migration_service.compress_file(ref, storage, _NOW) is True
        old_key = ref.storage_key

        assert _key_of(committed_sessions, ref.file_id) == new_key
        assert _recorded(committed_sessions) == {old_key: _NOW}

    def test_a_row_that_is_no_longer_attached_is_left_and_the_new_blob_deleted(self, storage, committed_sessions, user):
        ref = _uncompressed(user.id, storage)
        with committed_sessions() as db:
            db.execute(text("UPDATE activity_files SET state = 'deleting' WHERE id = :id"), {"id": ref.file_id})
            db.commit()

        assert migration_service.compress_file(ref, storage, _NOW) is False

        assert _key_of(committed_sessions, ref.file_id) == ref.storage_key
        assert _recorded(committed_sessions) == {}
        assert storage.get(AREA, activity_file_storage_files.file_key(ref.file_id, ref.extension)) is None

    def test_a_deleted_row_is_left_and_the_new_blob_deleted(self, storage, committed_sessions, user):
        ref = _uncompressed(user.id, storage)
        with committed_sessions() as db:
            file_crud.delete_files([ref.file_id], db, state="attached")
            db.commit()

        assert migration_service.compress_file(ref, storage, _NOW) is False

        assert storage.get(AREA, activity_file_storage_files.file_key(ref.file_id, ref.extension)) is None

    def test_a_row_whose_key_changed_is_left_and_the_new_blob_deleted(self, storage, committed_sessions, user):
        ref = _uncompressed(user.id, storage)
        other_key = f"files/{uuid.uuid4()}.fit"
        with core_database.SessionLocal() as db:
            assert file_crud.repoint_attached(ref.file_id, ref.storage_key, other_key, db)
            db.commit()

        assert migration_service.compress_file(ref, storage, _NOW) is False

        assert _key_of(committed_sessions, ref.file_id) == other_key
        assert storage.get(AREA, activity_file_storage_files.file_key(ref.file_id, ref.extension)) is None


class TestDeleteReplacedBefore:
    def test_deletes_only_the_aged_blobs_and_their_records(self, storage, committed_sessions):
        for key in ("files/old.fit", "files/edge.fit", "files/young.fit"):
            storage.save(AREA, key, b"x")
        _record(committed_sessions, "files/old.fit", _NOW - timedelta(minutes=5))
        _record(committed_sessions, "files/edge.fit", _NOW)
        _record(committed_sessions, "files/young.fit", _NOW + timedelta(seconds=1))

        assert migration_service.delete_replaced_before(_NOW, storage) == 2

        assert storage.get(AREA, "files/old.fit") is None
        assert storage.get(AREA, "files/edge.fit") is None
        assert storage.get(AREA, "files/young.fit") == b"x"
        assert list(_recorded(committed_sessions)) == ["files/young.fit"]

    def test_a_blob_that_is_already_gone_is_still_unrecorded(self, storage, committed_sessions):
        _record(committed_sessions, "files/gone.fit", _NOW)

        assert migration_service.delete_replaced_before(_NOW, storage) == 1

        assert _recorded(committed_sessions) == {}

    def test_a_key_the_storage_could_not_delete_keeps_its_record_and_the_call_ends(self, storage, committed_sessions):
        for key in ("files/a.fit", "files/b.fit"):
            storage.save(AREA, key, b"x")
            _record(committed_sessions, key, _NOW)
        busy = FaultyStorage(
            storage, key_faults={("delete", "files/a.fit"): platform_providers.StorageBackendUnavailableError("busy")}
        )

        assert migration_service.delete_replaced_before(_NOW, busy) == 1

        assert storage.get(AREA, "files/a.fit") == b"x"
        assert list(_recorded(committed_sessions)) == ["files/a.fit"]
        assert migration_service.delete_replaced_before(_NOW, storage) == 1
        assert _recorded(committed_sessions) == {}

    def test_walks_more_than_one_page(self, storage, committed_sessions, monkeypatch):
        monkeypatch.setattr(activity_file_storage_constants, "BATCH_SIZE", 2)
        for index in range(5):
            key = f"files/{index}.fit"
            storage.save(AREA, key, b"x")
            _record(committed_sessions, key, _NOW)

        assert migration_service.delete_replaced_before(_NOW, storage) == 5

        assert _recorded(committed_sessions) == {}

    def test_has_replaced_blobs_tells_whether_one_is_recorded(self, storage, committed_sessions):
        assert migration_service.has_replaced_blobs() is False

        _record(committed_sessions, "files/a.fit", _NOW)

        assert migration_service.has_replaced_blobs() is True


class TestDeleteProcessedLeftovers:
    def test_deletes_the_processed_blobs_no_row_names_and_leaves_the_rest(self, storage, user):
        named = _uncompressed(user.id, storage, prefix="processed")
        storage.save(AREA, "processed/leftover.fit", b"x")
        storage.save(AREA, "files/unrelated.fit", b"x")

        assert migration_service.delete_processed_leftovers(storage) == 1

        assert storage.get(AREA, "processed/leftover.fit") is None
        assert storage.get(AREA, named.storage_key) is not None, "a file the walk could not compress keeps its blob"
        assert storage.get(AREA, "files/unrelated.fit") == b"x"


class TestListing:
    def _rows(self, user_id, storage):
        refs = [_uncompressed(user_id, storage, data=bytes([i]) * 10) for i in range(3)]
        return sorted(refs, key=lambda ref: ref.file_id)

    def test_lists_only_attached_rows_without_a_gz_key_in_id_order(self, storage, user):
        refs = self._rows(user.id, storage)
        make_file_row(user.id, b"compressed")
        make_file_row(user.id, b"pending", storage_key=f"files/{uuid.uuid4()}.fit", attached=False)

        listed = migration_service.list_uncompressed_after(None, 10)

        assert [ref.file_id for ref in listed] == [ref.file_id for ref in refs]
        assert migration_service.count_uncompressed_after(None) == 3

    def test_respects_after_and_limit(self, storage, user):
        refs = self._rows(user.id, storage)

        listed = migration_service.list_uncompressed_after(refs[0].file_id, 1)

        assert [ref.file_id for ref in listed] == [refs[1].file_id]
        assert migration_service.count_uncompressed_after(refs[0].file_id) == 2
        assert migration_service.count_uncompressed_after(refs[2].file_id) == 0
