"""The activity file compression data migration: the walk that stores the retained files compressed."""

import dataclasses
import gzip
import hashlib
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.blob_sweep as core_blob_sweep
import core.config as core_config
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_file_compression as compression_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.crud as file_crud
import modules.activities.activity_file_storage.files as file_storage_files
import modules.activities.activity_file_storage.migration_service as file_migration
import modules.activities.activity_file_storage.models as file_models
from tests._factories.ingestion import stored_bytes
from tests._factories.profile import FaultyStorage
from tests._factories.users import make_user
from tests._helpers.clock import platform_clock
from tests._helpers.pools import DrainedPool

_AREA = file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_DATA = b"<gpx>" + b"track point " * 100 + b"</gpx>"


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


@pytest.fixture(autouse=True)
def _pending(request: pytest.FixtureRequest) -> None:
    """Set the migration pending, as its revision registers it on a database with activities.

    The row is written in the session the test uses: ``committed_sessions`` when it asks for it, the rolled-back ``db``
    otherwise.
    """

    def set_pending(db: Session) -> None:
        db.get(migrations_models.Migration, compression_job.MIGRATION_ID).executed = False
        db.commit()

    if "committed_sessions" in request.fixturenames:
        with request.getfixturevalue("committed_sessions")() as db:
            set_pending(db)
    else:
        set_pending(request.getfixturevalue("db"))


@pytest.fixture
def user_id(db: Session) -> uuid.UUID:
    return make_user(db).id


def _file(db: Session, storage, user_id: uuid.UUID, *, prefix: str = "files", blob: bool = True) -> uuid.UUID:
    """Retain a file stored uncompressed, as before v2027.1, and return its row's id; each file has bytes of its own."""
    data = _DATA + uuid.uuid4().bytes
    key = f"{prefix}/{uuid.uuid4()}.gpx"
    ref, _state, _created = file_crud.take_live_file(user_id, hashlib.sha256(data).hexdigest(), ".gpx", len(data), db)
    db.execute(
        sa.update(file_models.ActivityFile).where(file_models.ActivityFile.id == ref.file_id).values(storage_key=key)
    )
    file_crud.mark_attached(ref.file_id, db)
    db.commit()
    if blob:
        storage.save(_AREA, key, data)
    return ref.file_id


def _files(db: Session, user_id: uuid.UUID, count: int = 2, **kwargs) -> list[uuid.UUID]:
    storage = platform_runtime.get_active_platform().storage
    return sorted(_file(db, storage, user_id, **kwargs) for _ in range(count))


def _row(db: Session, file_id: uuid.UUID) -> file_models.ActivityFile | None:
    db.expire_all()
    return db.get(file_models.ActivityFile, file_id)


def _key(db: Session, file_id: uuid.UUID) -> str:
    row = _row(db, file_id)
    assert row is not None
    return row.storage_key


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, compression_job.MIGRATION_ID).executed


def _replaced(db: Session) -> list[str]:
    """Return the keys recorded as replaced and not deleted yet, in key order."""
    return sorted(db.scalars(sa.select(file_models.ActivityFileReplacedBlob.storage_key)))


def _age(seconds: float | None = None) -> None:
    """Advance the clock past the age a replaced blob is kept for, or by ``seconds``."""
    platform_clock().advance(core_blob_sweep.MIN_AGE_SECONDS + 1 if seconds is None else seconds)


class TestRunningABatch:
    def test_compresses_each_file_repoints_its_row_and_records_the_old_blob_for_the_grace(
        self, db, storage, isolation, state, user_id
    ):
        file_ids = _files(db, user_id)
        old_keys = [_key(db, file_id) for file_id in file_ids]
        sha_and_size = [(_row(db, f).sha256, _row(db, f).size_bytes) for f in file_ids]

        assert compression_job.run_batch(storage, isolation, state, None) is False

        for file_id, old_key, expected in zip(file_ids, old_keys, sha_and_size, strict=True):
            new_key = file_storage_files.file_key(file_id, ".gpx")
            assert _key(db, file_id) == new_key
            assert gzip.decompress(storage.get(_AREA, new_key)) == stored_bytes(storage, new_key)
            assert (_row(db, file_id).sha256, _row(db, file_id).size_bytes) == expected
            assert storage.get(_AREA, old_key) == stored_bytes(storage, new_key), (
                "a reader that looked up the old key still finds it"
            )
        assert _replaced(db) == sorted(old_keys)
        assert {row.replaced_at for row in db.scalars(sa.select(file_models.ActivityFileReplacedBlob))} == {
            platform_clock().now()
        }
        assert not _executed(db), "the replaced blobs are not deleted yet"

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, user_id, monkeypatch):
        monkeypatch.setattr(compression_job, "_BATCH_SIZE", 1)
        file_ids = _files(db, user_id, 3)

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert all(file_storage_files.is_compressed_key(_key(db, file_id)) for file_id in file_ids)

    def test_deletes_the_old_blobs_only_once_they_aged_the_sweep_minimum_and_then_completes(
        self, db, storage, isolation, state, user_id, caplog
    ):
        file_ids = _files(db, user_id)
        old_keys = [_key(db, file_id) for file_id in file_ids]
        compression_job.run_batch(storage, isolation, state, None)

        platform_clock().advance(core_blob_sweep.MIN_AGE_SECONDS - 1)
        assert compression_job.run_batch(storage, isolation, state, None) is False
        assert all(storage.get(_AREA, key) is not None for key in old_keys)
        assert not _executed(db)

        _age(2)
        with caplog.at_level("INFO"):
            assert compression_job.run_batch(storage, isolation, state, None) is False

        assert [storage.get(_AREA, key) for key in old_keys] == [None, None]
        assert _replaced(db) == []
        assert _executed(db)
        [finished] = [r for r in caplog.records if r.getMessage() == "Activity file compression finished"]
        assert (finished.compressed, finished.skipped, finished.failed, finished.removed) == (2, 0, 0, 2)
        assert list(state.iter_keys(migrations_walk.state_key(compression_job.WALK, ""))) == []

    def test_files_exhausted_with_young_replaced_blobs_ends_the_chain_without_completing(
        self, db, storage, isolation, state, user_id, caplog
    ):
        _files(db, user_id)

        with caplog.at_level("INFO"):
            assert compression_job.run_batch(storage, isolation, state, None) is False

        assert not _executed(db)
        assert [r for r in caplog.records if "waits for the replaced files to age" in r.getMessage()]

    def test_a_pass_that_finds_the_files_exhausted_and_old_blobs_deletes_them_and_completes(
        self, db, storage, isolation, state, user_id
    ):
        _files(db, user_id, 1)
        compression_job.run_batch(storage, isolation, state, None)
        _age()

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert _executed(db)

    def test_the_pass_that_completes_deletes_the_processed_blobs_no_row_names(
        self, db, storage, isolation, state, user_id
    ):
        storage.save(_AREA, "processed/leftover.fit", b"x")
        _files(db, user_id, 1)
        compression_job.run_batch(storage, isolation, state, None)
        assert storage.get(_AREA, "processed/leftover.fit") == b"x", "a pass that waits for the replaced blobs keeps it"
        _age()

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert storage.get(_AREA, "processed/leftover.fit") is None
        assert _executed(db)

    def test_a_pass_that_spends_its_budget_compresses_one_file_and_the_next_resumes_after_it(
        self, db, storage, isolation, state, user_id
    ):
        first, second = _files(db, user_id)
        old_keys = [_key(db, first), _key(db, second)]

        assert compression_job.run_batch(storage, isolation, state, 0) is True
        assert file_storage_files.is_compressed_key(_key(db, first))
        assert not file_storage_files.is_compressed_key(_key(db, second))
        assert compression_job.WALK.remaining(state) == 1

        assert compression_job.run_batch(storage, isolation, state, 0) is True
        assert file_storage_files.is_compressed_key(_key(db, second))
        assert _replaced(db) == sorted(old_keys)

    def test_a_pass_that_ends_an_hour_after_the_one_before_deletes_only_that_passs_blobs(
        self, db, storage, isolation, state, user_id
    ):
        first, second = _files(db, user_id)
        first_old = _key(db, first)
        compression_job.run_batch(storage, isolation, state, 0)
        second_old = _key(db, second)
        _age()

        assert compression_job.run_batch(storage, isolation, state, 0) is True

        assert storage.get(_AREA, first_old) is None, "the first pass's blob aged an hour"
        assert storage.get(_AREA, second_old) is not None, "the blob this pass replaced waits an hour"
        assert _replaced(db) == [second_old]

    def test_running_it_again_changes_nothing(self, db, storage, isolation, state, user_id):
        file_ids = _files(db, user_id)
        compression_job.run_batch(storage, isolation, state, None)
        _age()
        compression_job.run_batch(storage, isolation, state, None)
        keys = [_key(db, file_id) for file_id in file_ids]
        blobs = [storage.get(_AREA, key) for key in keys]

        assert file_migration.list_uncompressed_after(None, 10) == []
        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert [_key(db, file_id) for file_id in file_ids] == keys
        assert [storage.get(_AREA, key) for key in keys] == blobs
        assert _replaced(db) == []

    def test_a_processed_file_moves_to_the_files_prefix_and_its_old_blob_is_deleted_later(
        self, db, storage, isolation, state, user_id
    ):
        [file_id] = _files(db, user_id, 1, prefix="processed")
        old_key = _key(db, file_id)
        assert old_key.startswith("processed/")

        compression_job.run_batch(storage, isolation, state, None)

        assert _key(db, file_id) == file_storage_files.file_key(file_id, ".gpx")
        assert storage.get(_AREA, old_key) is not None
        _age()
        compression_job.run_batch(storage, isolation, state, None)
        assert storage.get(_AREA, old_key) is None
        assert stored_bytes(storage, _key(db, file_id)).startswith(_DATA)

    def test_a_file_without_a_blob_is_skipped_and_the_walk_moves_past_it(
        self, db, storage, isolation, state, user_id, caplog
    ):
        missing = _file(db, storage, user_id, blob=False)
        other = _file(db, storage, user_id)

        with caplog.at_level("INFO"):
            assert compression_job.run_batch(storage, isolation, state, None) is False

        assert not file_storage_files.is_compressed_key(_key(db, missing))
        assert file_storage_files.is_compressed_key(_key(db, other))
        assert compression_job.WALK.remaining(state) == 0, "the position passed the file with no blob"
        _age()
        with caplog.at_level("INFO"):
            compression_job.run_batch(storage, isolation, state, None)
        assert _executed(db), "a skipped file does not hold the migration back"
        [finished] = [r for r in caplog.records if r.getMessage() == "Activity file compression finished"]
        assert (finished.compressed, finished.skipped, finished.removed) == (1, 1, 1)

    def test_a_row_changed_during_the_pass_is_skipped_and_its_new_blob_deleted(
        self, db, storage, isolation, state, user_id, monkeypatch
    ):
        [file_id] = _files(db, user_id, 1)
        old_key = _key(db, file_id)
        real = file_storage_files.encode_blob

        def encode_then_delete_the_row(key, data):
            blob = real(key, data)
            db.execute(sa.text("UPDATE activity_files SET state = 'deleting' WHERE id = :id"), {"id": file_id})
            db.commit()
            return blob

        monkeypatch.setattr(file_storage_files, "encode_blob", encode_then_delete_the_row)

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert _key(db, file_id) == old_key
        assert storage.get(_AREA, file_storage_files.file_key(file_id, ".gpx")) is None
        assert storage.get(_AREA, old_key) is not None
        assert _replaced(db) == []

    def test_a_file_that_fails_is_logged_counted_and_kept_and_the_walk_goes_on(
        self, db, storage, isolation, state, user_id, monkeypatch, caplog
    ):
        failing, other = _files(db, user_id)
        real = file_migration.compress_file

        def flaky(ref, provider, replaced_at):
            if ref.file_id == failing:
                raise ValueError("unexpected")
            return real(ref, provider, replaced_at)

        monkeypatch.setattr(file_migration, "compress_file", flaky)

        with caplog.at_level("INFO"):
            compression_job.run_batch(storage, isolation, state, None)
        _age()
        with caplog.at_level("INFO"):
            assert compression_job.run_batch(storage, isolation, state, None) is False

        assert not file_storage_files.is_compressed_key(_key(db, failing))
        assert file_storage_files.is_compressed_key(_key(db, other))
        assert _executed(db)
        [record] = [r for r in caplog.records if getattr(r, "file_id", None) == failing]
        assert record.levelname == "ERROR"
        [finished] = [r for r in caplog.records if r.getMessage() == "Activity file compression finished"]
        assert (finished.compressed, finished.failed, finished.removed) == (1, 1, 1)

    def test_an_outage_stops_the_pass_and_keeps_the_replaced_blobs_of_the_files_repointed_before_it(
        self, db, storage, isolation, state, user_id, monkeypatch
    ):
        first, second = _files(db, user_id)
        first_key = _key(db, first)
        real = file_migration.compress_file
        calls = {"second": 0}

        def flaky(ref, provider, replaced_at):
            if ref.file_id == second and calls["second"] == 0:
                calls["second"] += 1
                raise platform_providers.StorageBackendUnavailableError("storage is down")
            return real(ref, provider, replaced_at)

        monkeypatch.setattr(file_migration, "compress_file", flaky)

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            compression_job.run_batch(storage, isolation, state, None)

        assert _replaced(db) == [first_key], "recorded with the repoint, before the outage"
        assert not file_storage_files.is_compressed_key(_key(db, second))
        assert not _executed(db)

        assert compression_job.run_batch(storage, isolation, state, None) is False
        assert file_storage_files.is_compressed_key(_key(db, second))
        _age()
        assert compression_job.run_batch(storage, isolation, state, None) is False
        assert _executed(db)
        assert storage.get(_AREA, first_key) is None

    def test_a_platform_state_lost_between_passes_still_deletes_the_old_blobs_and_finishes(
        self, db, storage, isolation, state, user_id
    ):
        file_ids = _files(db, user_id)
        old_keys = [_key(db, file_id) for file_id in file_ids]
        compression_job.run_batch(storage, isolation, state, None)
        for key in list(state.iter_keys(migrations_walk.state_key(compression_job.WALK, ""))):
            state.delete(key)
        _age()

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert [storage.get(_AREA, key) for key in old_keys] == [None, None]
        assert _replaced(db) == []
        assert _executed(db)

    def test_a_replaced_blob_whose_file_row_was_deleted_meanwhile_is_still_deleted_once_aged(
        self, db, storage, isolation, state, user_id
    ):
        [file_id] = _files(db, user_id, 1)
        old_key = _key(db, file_id)
        compression_job.run_batch(storage, isolation, state, None)
        file_crud.delete_files([file_id], db, state="attached")
        db.commit()
        _age()

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert storage.get(_AREA, old_key) is None
        assert _replaced(db) == []
        assert _executed(db)

    def test_a_blob_the_storage_could_not_delete_stays_recorded_and_a_later_pass_deletes_it(
        self, db, storage, isolation, state, user_id
    ):
        stuck, other = _files(db, user_id)
        stuck_key, other_key = _key(db, stuck), _key(db, other)
        compression_job.run_batch(storage, isolation, state, None)
        _age()
        busy = FaultyStorage(
            storage, key_faults={("delete", stuck_key): platform_providers.StorageBackendUnavailableError("busy")}
        )

        assert compression_job.run_batch(busy, isolation, state, None) is False

        assert storage.get(_AREA, other_key) is None
        assert storage.get(_AREA, stuck_key) is not None
        assert _replaced(db) == [stuck_key]
        assert not _executed(db)

        assert compression_job.run_batch(storage, isolation, state, None) is False

        assert storage.get(_AREA, stuck_key) is None
        assert _replaced(db) == []
        assert _executed(db)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, user_id, caplog
    ):
        files = _files(db, user_id)

        with caplog.at_level("INFO"):
            for _ in range(len(files)):
                assert compression_job.run_batch(storage, isolation, state, 0) is True
            compression_job.run_batch(storage, isolation, state, 0)
            _age()
            compression_job.run_batch(storage, isolation, state, 0)

        walk = [r for r in caplog.records if r.getMessage().startswith("Activity file compression")]
        [started] = [r for r in walk if r.getMessage() == "Activity file compression started"]
        progress = [r for r in walk if r.getMessage() == "Activity file compression in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Activity file compression finished"]
        assert started.files == len(files)
        assert [r.left for r in progress] == [1, 0]
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))


class TestWhenTheWalkIsDue:
    def test_is_due_while_pending(self, db):
        assert compression_job._is_due() is True

    def test_is_not_due_once_executed(self, db):
        db.get(migrations_models.Migration, compression_job.MIGRATION_ID).executed = True
        db.commit()

        assert compression_job._is_due() is False


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    compression_job.register_durable_handlers(jobs_registry.registry)


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-activity-file-compression", workers=1, max_pending=2)
    monkeypatch.setattr(compression_job, "WALK", dataclasses.replace(compression_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.ACTIVITY_FILE_COMPRESSION_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_with_durable_jobs_the_requests_of_one_hour_queue_one_pass_and_the_next_hour_another(
        self, db, durable_jobs
    ):
        clock = platform_clock()
        hour = f"{clock.now():%Y%m%d%H}"

        compression_job.request_activity_file_compression()
        compression_job.request_activity_file_compression()

        assert _requests(db) == [f"activity-file-compression-{hour}"]

        clock.advance(3600)
        compression_job.request_activity_file_compression()

        assert len(_requests(db)) == 2

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        db.get(migrations_models.Migration, compression_job.MIGRATION_ID).executed = True
        db.commit()
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        compression_job.request_activity_file_compression()

        assert submitted == []
        assert _requests(db) == []

    def test_without_durable_jobs_a_request_runs_a_pass_on_the_pool(
        self, committed_sessions, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            user_id = make_user(db).id
            db.commit()
            file_ids = _files(db, user_id)

        compression_job.request_activity_file_compression()
        pool.drain()

        with committed_sessions() as db:
            assert all(file_storage_files.is_compressed_key(_key(db, file_id)) for file_id in file_ids)

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = compression_job.recurring_jobs()

        assert (job.func, job.minutes) == (compression_job.request_activity_file_compression, 60)
        assert job.lock_name not in (None, compression_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (
            tasks["request_activity_file_compression"].func,
            tasks["request_activity_file_compression"].lock_name,
        ) == (compression_job.request_activity_file_compression, None)


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_file_compression"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_compresses_the_files(self, db, user_id):
        file_ids = _files(db, user_id)
        event = new_event(migrations_events.ACTIVITY_FILE_COMPRESSION_REQUESTED, {}, source="test")

        compression_job.handle_activity_file_compression_requested(event)

        assert all(file_storage_files.is_compressed_key(_key(db, file_id)) for file_id in file_ids)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        compression_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_FILE_COMPRESSION_REQUESTED) == (
            compression_job.COMPRESSION_SUBSCRIBER_ID,
        )
        assert registry.queue_for(compression_job.COMPRESSION_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = compression_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (compression_job.COMPRESSION_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            compression_job.register_durable_handlers,
            compression_job.DURABLE_SUBSCRIBER_NETS,
        )


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-activity-file-compression", workers=1, max_pending=2)
        monkeypatch.setattr(compression_job, "WALK", dataclasses.replace(compression_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
