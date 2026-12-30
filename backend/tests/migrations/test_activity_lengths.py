"""The pool lengths data migration: the walk that reads the lengths of the lap swims stored before them."""

import dataclasses
import uuid
from pathlib import Path

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_lengths as lengths_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_lengths.crud as lengths_crud
from tests._factories.activities import make_activity
from tests._factories.profile import FaultyStorage
from tests._factories.reprocess import (
    OLD,
    POOL_COLUMNS,
    POOL_SWIM,
    RUN,
    TRIATHLON,
    forget_pool_lengths,
    import_fixture,
)
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool
from tests.activities.activity_file_import import synthetic_files

_TYPE = activity_constants.ActivityType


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
    """Return a function that imports a file and leaves its activities, legs included, without what the walk reads."""

    def store(db: Session, source: Path | bytes) -> uuid.UUID:
        if isinstance(source, bytes):
            path = tmp_path / f"{uuid.uuid4().hex}.fit"
            path.write_bytes(source)
        else:
            path = source
        user = make_user(db)
        db.commit()
        [activity_id] = import_fixture(db, user.id, path, tmp_path, storage)
        for stored_id in (activity_id, *_legs(db, activity_id)):
            forget_pool_lengths(db, stored_id)
        migration = db.get(migrations_models.Migration, lengths_job.MIGRATION_ID)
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


def _legs(db: Session, activity_id: uuid.UUID) -> list[uuid.UUID]:
    """The legs of a multisport activity, in start order."""
    activity = activity_models.Activity
    return list(
        db.scalars(
            sa.select(activity.id).where(activity.parent_activity_id == activity_id).order_by(activity.start_time)
        )
    )


def _set(db: Session, activity_id: uuid.UUID, **values: object) -> None:
    db.execute(
        sa.update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id)
        .values(updated_at=OLD, **values)
    )
    db.commit()


def _columns(db: Session, activity_id: uuid.UUID) -> dict[str, object]:
    """Return every stored column of an activity."""
    db.expire_all()
    table = activity_models.Activity.__table__
    return dict(db.execute(sa.select(table).where(table.c.id == activity_id)).mappings().one())


def _length_count(db: Session, activity_id: uuid.UUID) -> object:
    return _columns(db, activity_id)["length_count"]


def _stored_lengths(db: Session, activity_id: uuid.UUID) -> int:
    return lengths_crud.count_activity_lengths(activity_id, db)


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, lengths_job.MIGRATION_ID).executed


def _finished(caplog) -> tuple[int, int, int]:
    """Return the filled, skipped and failed counts the walk reported at its end."""
    [record] = [r for r in caplog.records if r.getMessage() == "Pool length reading finished"]
    return record.filled, record.skipped, record.failed


class TestRunningABatch:
    def test_gives_a_swim_its_lengths_and_what_sums_them_up_and_changes_nothing_else(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        swim = stored_before(db, POOL_SWIM)
        before = _columns(db, swim)

        with caplog.at_level("INFO"):
            assert lengths_job.run_batch(storage, isolation, state, None) is False

        after = _columns(db, swim)
        assert [after[column] for column in POOL_COLUMNS] == [
            25,
            activity_constants.PoolLengthUnit.METRES.stored,
            63,
            activity_constants.SwimStroke.FREESTYLE.stored,
        ]
        lengths = lengths_crud.get_activity_lengths(swim, db)
        assert [length.number for length in lengths] == list(range(1, 64))
        assert sum(length.strokes or 0 for length in lengths) == after["total_cycles"] == 832
        assert after["updated_at"] > OLD, "a syncing client reads it again"
        changed = {*POOL_COLUMNS, "updated_at"}
        assert {name for name in after if after[name] != before[name]} == changed, "the version included"
        assert _executed(db)
        assert _finished(caplog) == (1, 0, 0)

    def test_a_swim_leg_of_a_multisport_activity_takes_its_lengths_from_the_file_of_that_activity(
        self, db, storage, isolation, state, stored_before
    ):
        parent = stored_before(db, synthetic_files.fit_swim_and_run())
        [swim, run] = _legs(db, parent)

        assert lengths_job.run_batch(storage, isolation, state, None) is False

        assert [_length_count(db, activity_id) for activity_id in (parent, swim, run)] == [None, 2, None]
        assert [_stored_lengths(db, activity_id) for activity_id in (parent, swim, run)] == [0, 2, 0]

    def test_what_was_read_stays_when_the_walk_runs_again(
        self, db, storage, isolation, state, stored_before, parsed_files
    ):
        swim = stored_before(db, POOL_SWIM)
        lengths_job.run_batch(storage, isolation, state, None)
        before = _columns(db, swim)
        parsed_files.clear()

        assert lengths_job.run_batch(storage, isolation, state, None) is False

        assert parsed_files == []
        assert (_columns(db, swim), _stored_lengths(db, swim)) == (before, 63)

    def test_a_file_without_lengths_leaves_its_swim_as_it_is_and_is_read_once(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        swims = [stored_before(db, RUN) for _ in range(2)]
        for swim in swims:
            _set(db, swim, activity_type=_TYPE.LAP_SWIMMING.stored)
        before = [_columns(db, swim) for swim in swims]
        parsed_files.clear()

        with caplog.at_level("INFO"):
            results = [lengths_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert results == [True, True, False]
        assert len(parsed_files) == 2
        assert [_columns(db, swim) for swim in swims] == before
        assert _finished(caplog) == (0, 2, 0)

    def test_another_sport_and_a_swim_without_a_file_are_not_read(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        stored_before(db, RUN)
        stored_before(db, TRIATHLON)
        make_activity(db, make_user(db).id, activity_type=_TYPE.LAP_SWIMMING)
        db.commit()
        parsed_files.clear()

        with caplog.at_level("INFO"):
            assert lengths_job.run_batch(storage, isolation, state, None) is False

        assert parsed_files == []
        assert _finished(caplog) == (0, 0, 0)

    def test_a_swim_that_takes_another_file_while_the_old_one_is_parsed_is_not_written(
        self, db, storage, isolation, state, stored_before, monkeypatch, caplog
    ):
        swim = stored_before(db, POOL_SWIM)
        owner_id = _columns(db, swim)["user_id"]
        real = pipeline_service.parse_file

        def parse_while_the_file_changes(*args, **kwargs):
            parsed = real(*args, **kwargs)
            staged = file_storage.stage_file(owner_id, "9" * 64, ".fit", b"better", storage)
            with core_database.SessionLocal() as other_session:
                _set(other_session, swim, file_id=staged.ref.file_id)
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_while_the_file_changes)

        with caplog.at_level("INFO"):
            assert lengths_job.run_batch(storage, isolation, state, None) is False

        assert (_length_count(db, swim), _stored_lengths(db, swim)) == (None, 0)
        assert _finished(caplog) == (0, 1, 0)

    @pytest.mark.parametrize("lost", [True, False], ids=["gone from storage", "unreadable"])
    def test_a_file_that_cannot_be_read_is_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, stored_before, caplog, lost
    ):
        failing, other = sorted(stored_before(db, POOL_SWIM) for _ in range(2))
        ref = file_storage.get_activity_file_ref(failing, db)
        assert ref is not None
        if lost:
            storage.delete(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, ref.storage_key)
        else:
            storage.save(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, ref.storage_key, b"not a fit file at all")

        with caplog.at_level("INFO"):
            assert lengths_job.run_batch(storage, isolation, state, None) is False

        assert [_length_count(db, swim) for swim in (failing, other)] == [None, 63]
        assert _executed(db)
        assert _finished(caplog) == (1, 0, 1)

    def test_storage_out_of_reach_stops_the_pass_and_the_next_one_reads_the_swim(
        self, db, storage, isolation, state, stored_before
    ):
        swim = stored_before(db, POOL_SWIM)
        down = FaultyStorage(
            storage, faults={"get": platform_providers.StorageBackendUnavailableError("storage is down")}
        )

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            lengths_job.run_batch(down, isolation, state, None)

        assert (_length_count(db, swim), _executed(db)) == (None, False)
        assert lengths_job.run_batch(storage, isolation, state, None) is False
        assert _length_count(db, swim) == 63

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        for _ in range(2):
            stored_before(db, synthetic_files.fit_swim_and_run())

        with caplog.at_level("INFO"):
            results = [lengths_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert results == [True, True, False]
        walk = [r for r in caplog.records if r.getMessage().startswith("Pool length reading")]
        [started] = [r for r in walk if r.getMessage() == "Pool length reading started"]
        progress = [r for r in walk if r.getMessage() == "Pool length reading in progress"]
        assert started.activities == 2
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert all(r.console is True for r in walk)
        assert list(state.iter_keys(migrations_walk.state_key(lengths_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-activity-lengths", workers=1, max_pending=2)
    monkeypatch.setattr(lengths_job, "WALK", dataclasses.replace(lengths_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_lengths"]
    return module


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_reads_the_lengths_on_the_pool(
        self, committed_sessions, pool, stored_before, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            activity_id = stored_before(db, POOL_SWIM)

        lengths_job.request_activity_lengths()
        pool.drain()

        with committed_sessions() as db:
            assert _length_count(db, activity_id) == 63
            assert _executed(db)

    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch):
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))
        assert _executed(db)

        lengths_job.request_activity_lengths()

        assert submitted == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = lengths_job.recurring_jobs()

        assert (job.func, job.minutes) == (lengths_job.request_activity_lengths, 60)
        assert job.lock_name not in (None, lengths_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        task = tasks["request_activity_lengths"]
        assert (task.func, task.lock_name) == (lengths_job.request_activity_lengths, None)


class TestTheDurableHandler:
    def test_the_job_of_a_request_reads_the_lengths(self, db, stored_before):
        activity_id = stored_before(db, POOL_SWIM)

        lengths_job.handle_activity_lengths_requested(
            new_event(migrations_events.ACTIVITY_LENGTHS_REQUESTED, {}, source="test")
        )

        assert _length_count(db, activity_id) == 63
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        lengths_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_LENGTHS_REQUESTED) == (
            lengths_job.LENGTHS_SUBSCRIBER_ID,
        )
        assert registry.queue_for(lengths_job.LENGTHS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = lengths_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (lengths_job.LENGTHS_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            lengths_job.register_durable_handlers,
            lengths_job.DURABLE_SUBSCRIBER_NETS,
        )

    def test_shutdown_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-activity-lengths", workers=1, max_pending=2)
        monkeypatch.setattr(lengths_job, "WALK", dataclasses.replace(lengths_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
