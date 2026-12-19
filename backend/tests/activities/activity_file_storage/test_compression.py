"""Retained source files are stored gzip-compressed under a ``.gz`` key; callers see the uncompressed bytes."""

import gzip
import hashlib
import uuid

import pytest
from sqlalchemy import select

import modules.activities.activity_file_storage.constants as activity_file_storage_constants
import modules.activities.activity_file_storage.contracts as activity_file_storage_contracts
import modules.activities.activity_file_storage.crud as file_crud
import modules.activities.activity_file_storage.files as activity_file_storage_files
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_file_storage.service as file_service
from core import database as core_database
from tests._factories.users import make_user

AREA = activity_file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_DATA = b"<gpx>" + b"track point " * 200 + b"</gpx>"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
        return created


def _row(committed_sessions, file_id: uuid.UUID) -> file_models.ActivityFile:
    with committed_sessions() as db:
        return db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.id == file_id)).one()


def _attached_ref(
    user_id: uuid.UUID, data: bytes, key: str | None, extension: str = ".fit"
) -> activity_file_storage_contracts.ActivityFileRef:
    """Insert an ``attached`` row whose key is ``key`` (or the compressed default) and return its reference."""
    with core_database.SessionLocal() as db:
        ref, _state, _created = file_crud.take_live_file(user_id, _sha(data), extension, len(data), db, storage_key=key)
        file_crud.mark_attached(ref.file_id, db)
        db.commit()
    return ref


class TestKeys:
    def test_a_file_key_ends_in_the_compressed_suffix(self):
        file_id = uuid.uuid4()

        assert activity_file_storage_files.file_key(file_id, "FIT") == f"files/{file_id}.fit.gz"

    @pytest.mark.parametrize(
        ("key", "compressed"),
        [("files/a.fit.gz", True), ("files/a.fit", False), ("processed/a.gpx", False)],
    )
    def test_the_suffix_tells_whether_a_blob_is_compressed(self, key, compressed):
        assert activity_file_storage_files.is_compressed_key(key) is compressed

    def test_an_uncompressed_key_passes_bytes_through_both_ways(self):
        assert activity_file_storage_files.encode_blob("files/a.fit", b"raw") == b"raw"
        assert activity_file_storage_files.decode_blob("files/a.fit", b"raw") == b"raw"

    def test_a_compressed_key_round_trips(self):
        encoded = activity_file_storage_files.encode_blob("files/a.fit.gz", _DATA)

        assert encoded != _DATA
        assert activity_file_storage_files.decode_blob("files/a.fit.gz", encoded) == _DATA


class TestStageFile:
    def test_stores_a_gzip_blob_under_a_gz_key_and_reads_the_original(self, storage, committed_sessions, user):
        staged = file_service.stage_file(user.id, _sha(_DATA), ".gpx", _DATA, storage)

        assert staged.ref.storage_key == f"files/{staged.ref.file_id}.gpx.gz"
        stored = storage.get(AREA, staged.ref.storage_key)
        assert stored is not None
        assert gzip.decompress(stored) == _DATA
        assert len(stored) < len(_DATA)
        assert file_service.read_file(uuid.uuid4(), staged.ref, storage) == (".gpx", _DATA)

    def test_the_row_holds_the_hash_and_size_of_the_uncompressed_bytes(self, storage, committed_sessions, user):
        staged = file_service.stage_file(user.id, _sha(_DATA), ".gpx", _DATA, storage)

        row = _row(committed_sessions, staged.ref.file_id)
        assert (row.sha256, row.size_bytes) == (_sha(_DATA), len(_DATA))
        assert (staged.ref.sha256, staged.ref.size_bytes) == (_sha(_DATA), len(_DATA))

    def test_the_same_bytes_twice_share_one_row(self, storage, user):
        first = file_service.stage_file(user.id, _sha(_DATA), ".gpx", _DATA, storage)
        second = file_service.stage_file(user.id, _sha(_DATA), ".gpx", _DATA, storage)

        assert second.created is False
        assert second.ref.file_id == first.ref.file_id

    def test_the_blob_is_a_standard_deterministic_gzip_stream(self, storage, user):
        first = file_service.stage_file(user.id, _sha(_DATA), ".gpx", _DATA, storage)
        stored = storage.get(AREA, first.ref.storage_key)

        assert stored is not None
        assert stored[:2] == b"\x1f\x8b"
        assert activity_file_storage_files.encode_blob(first.ref.storage_key, _DATA) == stored

    def test_a_taken_attached_row_with_an_older_key_and_a_lost_blob_is_written_back_uncompressed(self, storage, user):
        old_key = f"files/{uuid.uuid4()}.fit"
        ref = _attached_ref(user.id, _DATA, old_key)

        staged = file_service.stage_file(user.id, _sha(_DATA), ".fit", _DATA, storage)

        assert staged.ref.file_id == ref.file_id
        assert storage.get(AREA, old_key) == _DATA


class TestReadFile:
    def test_a_row_with_an_older_uncompressed_key_is_read_as_is(self, storage, user):
        key = f"files/{uuid.uuid4()}.fit"
        ref = _attached_ref(user.id, _DATA, key)
        storage.save(AREA, key, _DATA)

        assert file_service.read_file(uuid.uuid4(), ref, storage) == (".fit", _DATA)

    def test_a_row_given_a_processed_key_is_read_as_is(self, storage, user):
        key = f"processed/{uuid.uuid4()}.fit"
        ref = _attached_ref(user.id, _DATA, key)
        storage.save(AREA, key, _DATA)

        assert file_service.read_file(uuid.uuid4(), ref, storage) == (".fit", _DATA)


class TestRestoreBlob:
    def test_writes_compressed_bytes_under_a_gz_key(self, storage, user):
        ref = _attached_ref(user.id, _DATA, None)

        assert file_service.restore_blob(ref, _DATA, storage) is True

        stored = storage.get(AREA, ref.storage_key)
        assert stored is not None
        assert gzip.decompress(stored) == _DATA

    def test_writes_uncompressed_bytes_under_an_older_key(self, storage, user):
        key = f"files/{uuid.uuid4()}.fit"
        ref = _attached_ref(user.id, _DATA, key)

        assert file_service.restore_blob(ref, _DATA, storage) is True

        assert storage.get(AREA, key) == _DATA

    def test_other_bytes_are_refused(self, storage, user):
        ref = _attached_ref(user.id, _DATA, None)

        assert file_service.restore_blob(ref, b"other", storage) is False
        assert storage.get(AREA, ref.storage_key) is None


class TestSettleAdoptedFile:
    def _adopt(self, user_id: uuid.UUID, shared_key: str | None, storage):
        shared = _attached_ref(user_id, _DATA, shared_key)
        activity_id = uuid.uuid4()
        own_key = activity_file_storage_files.legacy_file_key(activity_id, ".fit")
        storage.save(AREA, own_key, _DATA)
        staged = activity_file_storage_contracts.StagedAdoption(ref=shared, created=False, own_key=own_key)
        file_service.settle_adopted_file(activity_id, staged, _DATA, storage)
        return shared, own_key

    def test_writes_the_shared_blob_compressed_under_a_gz_key(self, storage, user):
        shared, own_key = self._adopt(user.id, None, storage)

        stored = storage.get(AREA, shared.storage_key)
        assert stored is not None
        assert gzip.decompress(stored) == _DATA
        assert storage.get(AREA, own_key) is None

    def test_writes_the_shared_blob_uncompressed_under_an_older_key(self, storage, user):
        key = f"files/{uuid.uuid4()}.fit"

        shared, own_key = self._adopt(user.id, key, storage)

        assert storage.get(AREA, shared.storage_key) == _DATA
        assert storage.get(AREA, own_key) is None


class _RepointingStorage:
    """Storage that runs a hook after every delete, to change a row between erasure's listing and its row delete."""

    def __init__(self, inner, hook):
        self._inner = inner
        self._hook = hook

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def delete(self, area: str, key: str) -> None:
        self._inner.delete(area, key)
        self._hook(key)


class TestEraseUserFiles:
    def test_a_row_repointed_while_erasure_ran_loses_its_new_blob_and_the_row(self, storage, committed_sessions, user):
        old_key = f"files/{uuid.uuid4()}.fit"
        ref = _attached_ref(user.id, _DATA, old_key)
        storage.save(AREA, old_key, _DATA)
        new_key = activity_file_storage_files.file_key(ref.file_id, ref.extension)
        repointed = False

        def repoint(deleted_key: str) -> None:
            nonlocal repointed
            if repointed or deleted_key != old_key:
                return
            repointed = True
            storage.save(AREA, new_key, activity_file_storage_files.encode_blob(new_key, _DATA))
            with core_database.SessionLocal() as db:
                assert file_crud.repoint_attached(ref.file_id, old_key, new_key, db)
                db.commit()

        file_service.erase_user_files(user.id, _RepointingStorage(storage, repoint), None)

        assert repointed
        assert storage.get(AREA, old_key) is None
        assert storage.get(AREA, new_key) is None
        with committed_sessions() as db:
            assert db.scalars(select(file_models.ActivityFile.id)).all() == []
