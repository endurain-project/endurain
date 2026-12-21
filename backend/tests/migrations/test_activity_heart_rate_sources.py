"""The heart-rate sources data migration: the walk that reads the source of stored activities from their files."""

import dataclasses
import uuid
from pathlib import Path

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_heart_rate_sources as sources_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.threshold_detection as detection_job
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_ingestion.migration_service as ingestion_migration
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
from tests._factories.activities import make_activity
from tests._factories.ingestion import activity_tcx, fit_file
from tests._factories.profile import FaultyStorage
from tests._factories.reprocess import OLD, RUN, STRENGTH, TRIATHLON, import_fixture
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool

_EXTERNAL = activity_constants.HeartRateSource.EXTERNAL.stored
_WRIST = activity_constants.HeartRateSource.WRIST.stored
_MIXED = activity_constants.HeartRateSource.MIXED.stored


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


@pytest.fixture
def stored_before(tmp_path, storage):
    """Return a function that imports a file and leaves its activities as an upgrade finds them, without a source."""

    def store(db: Session, source: Path | bytes, *, extension: str = ".fit") -> uuid.UUID:
        if isinstance(source, bytes):
            path = tmp_path / f"{uuid.uuid4().hex}{extension}"
            path.write_bytes(source)
        else:
            path = source
        user = make_user(db)
        db.commit()
        [activity_id] = import_fixture(db, user.id, path, tmp_path, storage)
        _set(db, [activity_id, *_legs(db, activity_id)], heart_rate_source=None, updated_at=OLD)
        migration = db.get(migrations_models.Migration, sources_job.MIGRATION_ID)
        assert migration is not None
        migration.executed = False
        db.commit()
        return activity_id

    return store


@pytest.fixture
def parsed_files(monkeypatch) -> list[uuid.UUID]:
    """The owners of the files parsed after the test called ``clear``, in order; the parse itself runs."""
    owners: list[uuid.UUID] = []
    real = pipeline_service.parse_file

    def recording(user_id, *args, **kwargs):
        owners.append(user_id)
        return real(user_id, *args, **kwargs)

    monkeypatch.setattr(pipeline_service, "parse_file", recording)
    return owners


def _set(db: Session, activity_ids: list[uuid.UUID], **values: object) -> None:
    """Write columns of activities, ``updated_at`` left alone unless it is one of them."""
    values.setdefault("updated_at", activity_models.Activity.updated_at)
    db.execute(
        sa.update(activity_models.Activity).where(activity_models.Activity.id.in_(activity_ids)).values(**values)
    )
    db.commit()


def _legs(db: Session, parent_id: uuid.UUID) -> list[uuid.UUID]:
    activity = activity_models.Activity
    return list(
        db.scalars(sa.select(activity.id).where(activity.parent_activity_id == parent_id).order_by(activity.start_time))
    )


def _columns(db: Session, activity_id: uuid.UUID) -> dict[str, object]:
    """Return every stored column of an activity."""
    table = activity_models.Activity.__table__
    return dict(db.execute(sa.select(table).where(table.c.id == activity_id)).mappings().one())


def _sources(db: Session, *activity_ids: uuid.UUID) -> list[object]:
    return [_columns(db, activity_id)["heart_rate_source"] for activity_id in activity_ids]


def _untouched(db: Session, *activity_ids: uuid.UUID) -> bool:
    return all(_columns(db, activity_id)["updated_at"] == OLD for activity_id in activity_ids)


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, sources_job.MIGRATION_ID).executed


def _retained_key(db: Session, activity_id: uuid.UUID) -> str:
    ref = file_storage.get_activity_file_ref(activity_id, db)
    assert ref is not None
    return ref.storage_key


def _finished(caplog) -> tuple[int, int, int]:
    """Return the filled, skipped and failed counts the walk reported at its end."""
    [record] = [r for r in caplog.records if r.getMessage() == "Heart-rate source reading finished"]
    return record.filled, record.skipped, record.failed


class TestRunningABatch:
    def test_fills_the_source_each_file_names_and_marks_the_migration_executed(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        external = stored_before(db, STRENGTH)
        wrist = stored_before(db, RUN)

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, external, wrist) == [_EXTERNAL, _WRIST]
        assert _executed(db)
        assert _finished(caplog) == (2, 0, 0)

    def test_writes_the_source_and_updated_at_and_nothing_else(self, db, storage, isolation, state, stored_before):
        activity_id = stored_before(db, RUN)
        before = _columns(db, activity_id)

        sources_job.run_batch(storage, isolation, state, None)

        after = _columns(db, activity_id)
        assert {name for name in after if after[name] != before[name]} == {"heart_rate_source", "updated_at"}
        assert after["updated_at"] > OLD

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, stored_before, monkeypatch):
        monkeypatch.setattr(sources_job, "_BATCH_SIZE", 1)
        activity_ids = [stored_before(db, RUN) for _ in range(2)]

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, *activity_ids) == [_WRIST, _WRIST]

    def test_a_multisport_file_gives_its_source_to_the_activity_and_its_legs_with_a_heart_rate(
        self, db, storage, isolation, state, stored_before, parsed_files
    ):
        parent = stored_before(db, TRIATHLON)
        without_heart_rate, with_a_source, *others = _legs(db, parent)
        _set(db, [without_heart_rate], average_hr=None)
        _set(db, [with_a_source], heart_rate_source=_MIXED)
        assert others
        parsed_files.clear()

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, parent, *others) == [_EXTERNAL] * (1 + len(others))
        assert _sources(db, without_heart_rate, with_a_source) == [None, _MIXED]
        assert _untouched(db, without_heart_rate, with_a_source)
        assert not any(_untouched(db, activity_id) for activity_id in (parent, *others))
        assert len(parsed_files) == 1

    def test_a_leg_with_a_file_of_its_own_takes_the_source_that_file_names(
        self, db, storage, isolation, state, stored_before
    ):
        parent = stored_before(db, TRIATHLON)
        run = stored_before(db, RUN)
        own_file, *others = _legs(db, parent)
        _set(db, [own_file], file_id=_columns(db, run)["file_id"])

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, own_file) == [_WRIST]
        assert _sources(db, parent, *others) == [_EXTERNAL] * (1 + len(others))

    def test_the_file_of_a_multisport_activity_leaves_out_a_leg_with_a_file_of_its_own(
        self, db, storage, isolation, stored_before
    ):
        parent = stored_before(db, TRIATHLON)
        run = stored_before(db, RUN)
        own_file, *others = _legs(db, parent)
        _set(db, [own_file], file_id=_columns(db, run)["file_id"])

        assert ingestion_migration.fill_heart_rate_source(parent, storage, isolation) is True

        assert _sources(db, parent, *others) == [_EXTERNAL] * (1 + len(others))
        assert _sources(db, own_file) == [None]

    def test_a_file_that_names_no_sensor_leaves_the_source_unknown_and_is_read_once(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        activity_id = stored_before(db, fit_file())
        assert _columns(db, activity_id)["average_hr"] is not None
        parsed_files.clear()

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(storage, isolation, state, 0) is True
            assert sources_job.run_batch(storage, isolation, state, 0) is False

        assert len(parsed_files) == 1
        assert _sources(db, activity_id) == [None]
        assert _untouched(db, activity_id)
        assert _executed(db)
        assert _finished(caplog) == (0, 1, 0)

    def test_an_activity_without_a_file_or_with_one_that_can_name_no_sensor_has_nothing_read(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        tcx = stored_before(db, activity_tcx(), extension=".tcx")
        without_file = make_activity(db, make_user(db).id, average_hr=150).id
        _set(db, [without_file], updated_at=OLD)
        parsed_files.clear()
        unreadable = FaultyStorage(
            storage, faults={"get": platform_providers.StorageBackendUnavailableError("storage was read")}
        )

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(unreadable, isolation, state, None) is False

        assert parsed_files == []
        assert _sources(db, tcx, without_file) == [None, None]
        assert _untouched(db, tcx, without_file)
        assert _finished(caplog) == (0, 1, 0)

    def test_a_source_already_stored_is_kept_and_its_file_not_read(
        self, db, storage, isolation, state, stored_before, parsed_files
    ):
        activity_id = stored_before(db, RUN)
        _set(db, [activity_id], heart_rate_source=_MIXED)
        before = _columns(db, activity_id)
        parsed_files.clear()

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _columns(db, activity_id) == before
        assert parsed_files == []

    @pytest.mark.parametrize("lost", [True, False], ids=["gone from storage", "unreadable"])
    def test_a_file_that_cannot_be_read_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, stored_before, caplog, lost
    ):
        failing, other = sorted(stored_before(db, RUN) for _ in range(2))
        area, key = file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, _retained_key(db, failing)
        if lost:
            storage.delete(area, key)
        else:
            storage.save(area, key, b"this is not a fit file at all")

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, failing, other) == [None, _WRIST]
        assert _untouched(db, failing)
        assert _executed(db)
        assert _finished(caplog) == (1, 0, 1)
        [logged] = [
            r
            for r in caplog.records
            if r.getMessage() == "Could not read the heart-rate source of an activity from its file; the walk moves on"
        ]
        assert str(logged.activity_id) == str(failing)

    def test_an_activity_that_takes_another_file_while_the_old_one_is_parsed_is_not_written(
        self, db, storage, isolation, state, stored_before, monkeypatch, caplog
    ):
        parent = stored_before(db, TRIATHLON)
        legs = _legs(db, parent)
        owner_id = _columns(db, parent)["user_id"]
        real = pipeline_service.parse_file

        def parse_while_the_file_changes(*args, **kwargs):
            parsed = real(*args, **kwargs)
            staged = file_storage.stage_file(owner_id, "9" * 64, ".fit", b"better", storage)
            with core_database.SessionLocal() as other_session:
                _set(other_session, [parent], file_id=staged.ref.file_id)
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_while_the_file_changes)

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _sources(db, parent, *legs) == [None] * (1 + len(legs))
        assert _untouched(db, parent, *legs)
        assert _finished(caplog) == (0, 1, 0)


class TestResuming:
    def test_a_pass_that_spends_its_budget_fills_one_activity_and_the_next_resumes_after_it(
        self, db, storage, isolation, state, stored_before
    ):
        first, second = sorted(stored_before(db, RUN) for _ in range(2))

        assert sources_job.run_batch(storage, isolation, state, 0) is True
        assert _sources(db, first, second) == [_WRIST, None]
        assert sources_job.run_batch(storage, isolation, state, 0) is True
        assert _sources(db, first, second) == [_WRIST, _WRIST]
        assert not _executed(db)

        assert sources_job.run_batch(storage, isolation, state, 0) is False
        assert _executed(db)

    def test_a_file_that_cannot_be_read_is_not_visited_again_by_the_next_pass(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        failing, other = sorted(stored_before(db, RUN) for _ in range(2))
        storage.delete(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, _retained_key(db, failing))

        with caplog.at_level("INFO"):
            results = [sources_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert results == [True, True, False]
        assert _sources(db, failing, other) == [None, _WRIST]
        assert _finished(caplog) == (1, 0, 1)

    def test_storage_out_of_reach_stops_the_pass_and_the_next_one_fills_the_activity(
        self, db, storage, isolation, state, stored_before
    ):
        activity_id = stored_before(db, RUN)
        down = FaultyStorage(
            storage, faults={"get": platform_providers.StorageBackendUnavailableError("storage is down")}
        )

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            sources_job.run_batch(down, isolation, state, None)

        assert _sources(db, activity_id) == [None]
        assert not _executed(db)
        assert sources_job.run_batch(storage, isolation, state, None) is False
        assert _sources(db, activity_id) == [_WRIST]

    def test_a_parse_that_could_not_run_stops_the_pass_and_the_next_one_fills_the_activity(
        self, db, storage, isolation, state, stored_before, monkeypatch
    ):
        activity_id = stored_before(db, RUN)

        def unavailable(*_args, **_kwargs):
            raise core_exceptions.ServiceUnavailableError("the parser could not start")

        with monkeypatch.context() as patch:
            patch.setattr(pipeline_service, "parse_file", unavailable)
            with pytest.raises(core_exceptions.ServiceUnavailableError):
                sources_job.run_batch(storage, isolation, state, None)

        assert not _executed(db)
        assert sources_job.run_batch(storage, isolation, state, None) is False
        assert _sources(db, activity_id) == [_WRIST]

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        activity_ids = [stored_before(db, RUN) for _ in range(2)]

        with caplog.at_level("INFO"):
            results = [sources_job.run_batch(storage, isolation, state, 0) for _ in range(len(activity_ids) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Heart-rate source reading")]
        [started] = [r for r in walk if r.getMessage() == "Heart-rate source reading started"]
        progress = [r for r in walk if r.getMessage() == "Heart-rate source reading in progress"]
        assert started.activities == len(activity_ids)
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert [r.filled for r in progress] == [1, 2], "the walk's totals so far"
        assert _finished(caplog) == (2, 0, 0)
        assert all(r.console is True for r in walk)
        assert list(state.iter_keys(migrations_walk.state_key(sources_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-heart-rate-sources", workers=1, max_pending=2)
    monkeypatch.setattr(sources_job, "WALK", dataclasses.replace(sources_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.ACTIVITY_HEART_RATE_SOURCES_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_fills_the_sources_on_the_pool(
        self, committed_sessions, pool, stored_before, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            activity_id = stored_before(db, RUN)

        sources_job.request_activity_heart_rate_sources()
        pool.drain()

        with committed_sessions() as db:
            assert _sources(db, activity_id) == [_WRIST]
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))
        assert _executed(db)

        sources_job.request_activity_heart_rate_sources()

        assert submitted == []
        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = sources_job.recurring_jobs()

        assert (job.func, job.minutes) == (sources_job.request_activity_heart_rate_sources, 60)
        assert job.lock_name not in (None, sources_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        task = tasks["request_activity_heart_rate_sources"]
        assert (task.func, task.lock_name) == (sources_job.request_activity_heart_rate_sources, None)


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    detection_job.register_durable_handlers(jobs_registry.registry)


def _set_detection_pending(db: Session) -> None:
    """Set the threshold detection pending and the other walks it waits for executed."""
    for migration_id, executed in {15: True, 16: True, 22: True, 25: True, detection_job.MIGRATION_ID: False}.items():
        db.get(migrations_models.Migration, migration_id).executed = executed
    db.commit()


def _detection_requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THRESHOLD_DETECTION_REQUESTED},
        )
    )


class TestRequestingTheThresholdDetection:
    def test_with_durable_jobs_the_end_of_the_walk_requests_it(
        self, db, storage, isolation, state, stored_before, durable_jobs
    ):
        stored_before(db, RUN)
        _set_detection_pending(db)
        detection_job.request_threshold_detection()
        assert _detection_requests(db) == [], "the detection waits while the sources are pending"

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert len(_detection_requests(db)) == 1

    def test_a_walk_that_fills_no_source_requests_it(
        self, db, storage, isolation, state, stored_before, durable_jobs, caplog
    ):
        stored_before(db, fit_file())
        _set_detection_pending(db)

        with caplog.at_level("INFO"):
            assert sources_job.run_batch(storage, isolation, state, None) is False

        assert _finished(caplog) == (0, 1, 0)
        assert len(_detection_requests(db)) == 1

    def test_without_durable_jobs_the_end_of_the_walk_hands_a_pass_to_the_detection_pool(
        self, db, storage, isolation, state, stored_before, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        submitted: list[object] = []
        monkeypatch.setattr(
            detection_job.WALK.pool, "submit", lambda _run, walk, *_args, **_kwargs: submitted.append(walk)
        )
        stored_before(db, RUN)
        _set_detection_pending(db)

        assert sources_job.run_batch(storage, isolation, state, None) is False

        assert submitted == [detection_job.WALK]
        assert _detection_requests(db) == []


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_heart_rate_sources"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_fills_the_sources(self, db, stored_before):
        activity_id = stored_before(db, RUN)

        sources_job.handle_activity_heart_rate_sources_requested(
            new_event(migrations_events.ACTIVITY_HEART_RATE_SOURCES_REQUESTED, {}, source="test")
        )

        assert _sources(db, activity_id) == [_WRIST]
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        sources_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_HEART_RATE_SOURCES_REQUESTED) == (
            sources_job.SOURCES_SUBSCRIBER_ID,
        )
        assert registry.queue_for(sources_job.SOURCES_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = sources_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (sources_job.SOURCES_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            sources_job.register_durable_handlers,
            sources_job.DURABLE_SUBSCRIBER_NETS,
        )


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-heart-rate-sources", workers=1, max_pending=2)
        monkeypatch.setattr(sources_job, "WALK", dataclasses.replace(sources_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
