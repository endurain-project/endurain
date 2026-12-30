"""The media size data migration: the walk that reads the size of the activity media stored before it was recorded."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from jasil.backends.storage_local import LocalStorage
from jasil.events import new_event
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_media_sizes as sizes_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity_media.constants as media_constants
import modules.activities.activity_media.crud as media_crud
import modules.activities.activity_media.models as media_models
from tests._factories.activities import make_activity, make_stored_media
from tests._factories.users import make_user
from tests._helpers import images
from tests._helpers.clock import platform_clock
from tests._helpers.pools import DrainedPool

_AREA = media_constants.MEDIA_STORAGE_AREA
_MEDIA = media_models.ActivityMedia


class ConvertingStorage(LocalStorage):
    """Local storage that runs a callable while a file's size is read, as a conversion at that moment would."""

    def __init__(self, *args, meanwhile, **kwargs):
        super().__init__(*args, **kwargs)
        self._meanwhile = meanwhile

    def stat(self, area: str, key: str):
        self._meanwhile(key)
        return platform_providers.ObjectStat(size=7, modified_epoch=0.0)


class UnavailableStorage(LocalStorage):
    """Local storage that is out of reach."""

    def stat(self, area: str, key: str):
        raise platform_providers.StorageBackendUnavailableError("storage down")


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


def _stored_before_the_size(db: Session) -> dict[uuid.UUID, int | None]:
    """Store two photos without a size, as they were before it was recorded, and set the migration pending.

    Returns:
        The size each photo is to get, by media id.
    """
    activity = make_activity(db, make_user(db).id)
    storage = platform_runtime.get_active_platform().storage
    expected: dict[uuid.UUID, int | None] = {}
    for data, name in ((images.png_with_text(), "a.png"), (images.jpeg_with_exif(), "b.jpg")):
        record = make_stored_media(db, activity, data, name)
        stored = storage.get(_AREA, record.media_path)
        assert stored is not None
        expected[record.id] = len(stored)
    db.execute(update(_MEDIA).values(size_bytes=None))
    db.get(migrations_models.Migration, sizes_job.MIGRATION_ID).executed = False
    db.commit()
    return expected


def _sizes(db: Session) -> dict[uuid.UUID, int | None]:
    db.expire_all()
    return {row.id: row.size_bytes for row in db.execute(select(_MEDIA.id, _MEDIA.size_bytes))}


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, sizes_job.MIGRATION_ID).executed


def _storage(tmp_path, cls, **kwargs):
    return cls(str(tmp_path / "other"), clock=platform_clock(), plain_areas=frozenset({_AREA}), **kwargs)


class TestRunningABatch:
    def test_records_the_size_of_every_file_and_marks_the_migration_executed(self, db, storage, isolation, state):
        expected = _stored_before_the_size(db)

        assert sizes_job.run_batch(storage, isolation, state, None) is False

        assert _sizes(db) == expected
        assert _executed(db)

    def test_a_missing_file_keeps_no_size_and_does_not_hold_the_walk(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(sizes_job, "_BATCH_SIZE", 1)
        expected = _stored_before_the_size(db)
        missing = min(expected)
        storage.delete(_AREA, db.get(_MEDIA, missing).media_path)

        assert sizes_job.run_batch(storage, isolation, state, None) is False

        assert _sizes(db) == {**expected, missing: None}
        assert _executed(db)

    def test_a_pass_that_spends_its_budget_reads_one_file_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        expected = _stored_before_the_size(db)
        first, second = sorted(expected)

        assert sizes_job.run_batch(storage, isolation, state, 0) is True
        assert _sizes(db) == {first: expected[first], second: None}
        assert sizes_job.run_batch(storage, isolation, state, 0) is True
        assert _sizes(db) == expected
        assert not _executed(db)

        assert sizes_job.run_batch(storage, isolation, state, 0) is False
        assert _executed(db)

    def test_a_photo_converted_while_its_size_is_read_keeps_the_size_of_the_copy(self, db, isolation, state, tmp_path):
        expected = _stored_before_the_size(db)

        def convert(key: str) -> None:
            [media_id] = db.scalars(select(_MEDIA.id).where(_MEDIA.media_path == key))
            media_crud.replace_media_blob(media_id, key, f"{media_id}.webp", 42, platform_clock().now(), db)
            db.commit()

        sizes_job.run_batch(_storage(tmp_path, ConvertingStorage, meanwhile=convert), isolation, state, None)

        assert _sizes(db) == dict.fromkeys(expected, 42)

    def test_a_storage_out_of_reach_stops_the_pass_with_nothing_visited(self, db, storage, isolation, state, tmp_path):
        expected = _stored_before_the_size(db)

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            sizes_job.run_batch(_storage(tmp_path, UnavailableStorage), isolation, state, None)
        assert not _executed(db)

        assert sizes_job.run_batch(storage, isolation, state, None) is False
        assert _sizes(db) == expected

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        expected = _stored_before_the_size(db)

        with caplog.at_level("INFO"):
            for _ in range(len(expected) + 1):
                sizes_job.run_batch(storage, isolation, state, 0)

        started, *progress, finished = [
            r for r in caplog.records if r.getMessage().startswith("Activity media size reading")
        ]
        assert started.media == len(expected)
        assert [(r.filled, r.left) for r in progress] == [(1, 1), (2, 0)]
        assert (finished.filled, finished.skipped, finished.failed) == (len(expected), 0, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))
        assert list(state.iter_keys(migrations_walk.state_key(sizes_job.WALK, ""))) == []


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-activity-media-sizes", workers=1, max_pending=2)
    monkeypatch.setattr(sizes_job, "WALK", dataclasses.replace(sizes_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.ACTIVITY_MEDIA_SIZES_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_records_the_sizes_on_the_pool(self, committed_sessions, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            expected = _stored_before_the_size(db)

        sizes_job.request_activity_media_sizes()
        pool.drain()

        with committed_sessions() as db:
            assert _sizes(db) == expected
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        sizes_job.request_activity_media_sizes()

        assert submitted == []
        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = sizes_job.recurring_jobs()

        assert (job.func, job.minutes) == (sizes_job.request_activity_media_sizes, 60)
        assert job.lock_name not in (None, sizes_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_activity_media_sizes"].func, tasks["request_activity_media_sizes"].lock_name) == (
            sizes_job.request_activity_media_sizes,
            None,
        )


def _event():
    return new_event(migrations_events.ACTIVITY_MEDIA_SIZES_REQUESTED, {}, source="test")


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_media_sizes"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_records_the_sizes(self, db):
        expected = _stored_before_the_size(db)

        sizes_job.handle_activity_media_sizes_requested(_event())

        assert _sizes(db) == expected
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        sizes_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_MEDIA_SIZES_REQUESTED) == (
            sizes_job.SIZES_SUBSCRIBER_ID,
        )
        assert registry.queue_for(sizes_job.SIZES_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = sizes_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (sizes_job.SIZES_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            sizes_job.register_durable_handlers,
            sizes_job.DURABLE_SUBSCRIBER_NETS,
        )


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-activity-media-sizes", workers=1, max_pending=2)
        monkeypatch.setattr(sizes_job, "WALK", dataclasses.replace(sizes_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
