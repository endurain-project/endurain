"""The best efforts backfill: the job that computes the best efforts of the samples stored without them."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_best_efforts as efforts_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as streams_models
from tests._factories.activities import make_activity
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool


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
def pending(db: Session) -> None:
    """Set the backfill pending, as on a database that held samples stored before the best efforts."""
    db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed = False
    db.commit()


def _stored(db: Session, user_id: uuid.UUID, **channels: list[float | None]) -> uuid.UUID:
    """Store an activity with ten seconds of samples, which hold a 5 s power effort unless ``channels`` say otherwise.

    Returns:
        The activity id.
    """
    activity = make_activity(db, user_id)
    samples = streams_contracts.ParsedSamples(
        offsets_ms=list(range(0, 11000, 1000)), **(channels or {"power": [200.0] * 11})
    )
    streams_crud.create_activity_samples(activity.id, samples, db)
    db.commit()
    return activity.id


def _forget_efforts(db: Session, activity_ids: list[uuid.UUID]) -> None:
    """Delete the efforts of activities, as samples stored before the table have none."""
    efforts = streams_models.ActivityBestEffort
    db.execute(sa.delete(efforts).where(efforts.activity_id.in_(activity_ids)))
    db.commit()


def _activities(db: Session, count: int = 2, **channels: list[float | None]) -> list[uuid.UUID]:
    """Store ``count`` activities with samples and no efforts, and return their ids in the walk's order."""
    user_id = make_user(db).id
    activity_ids = sorted(_stored(db, user_id, **channels) for _ in range(count))
    _forget_efforts(db, activity_ids)
    return activity_ids


def _values(db: Session, activity_id: uuid.UUID) -> list[float]:
    efforts = streams_models.ActivityBestEffort
    return list(db.scalars(sa.select(efforts.value).where(efforts.activity_id == activity_id).order_by(efforts.kind)))


def _filled(db: Session, activity_ids: list[uuid.UUID]) -> list[bool]:
    db.expire_all()
    return [bool(_values(db, activity_id)) for activity_id in activity_ids]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed


def _visits(monkeypatch) -> list[uuid.UUID]:
    """Record the activities the walk hands to the store, which still stores their efforts."""
    visited: list[uuid.UUID] = []
    real = streams_migration.store_missing_best_efforts
    monkeypatch.setattr(streams_migration, "store_missing_best_efforts", lambda a: visited.append(a) or real(a))
    return visited


def _failing_for(monkeypatch, activity_id: uuid.UUID, error: Exception) -> None:
    """Make storing the efforts of one activity raise ``error``."""
    real = streams_migration.store_missing_best_efforts

    def flaky(stored_id):
        if stored_id == activity_id:
            raise error
        return real(stored_id)

    monkeypatch.setattr(streams_migration, "store_missing_best_efforts", flaky)


@pytest.mark.usefixtures("pending")
class TestRunningABatch:
    def test_fills_the_activities_without_efforts_and_marks_the_migration_executed(self, db, storage, isolation, state):
        activity_ids = _activities(db)

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert [_values(db, activity_id) for activity_id in activity_ids] == [[200.0], [200.0]]
        assert _executed(db)

    def test_efforts_that_are_stored_are_left_as_they_are(self, db, storage, isolation, state):
        activity_id = _stored(db, make_user(db).id)
        db.execute(sa.update(streams_models.ActivityBestEffort).values(value=1.0))
        db.commit()

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        db.expire_all()
        assert _values(db, activity_id) == [1.0]

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(efforts_job, "_BATCH_SIZE", 1)
        activity_ids = _activities(db, 3)

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, activity_ids) == [True, True, True]

    def test_a_pass_that_spends_its_budget_visits_one_activity_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        activity_ids = _activities(db)

        assert efforts_job.run_batch(storage, isolation, state, 0) is True
        assert _filled(db, activity_ids) == [True, False]
        assert efforts_job.WALK.remaining(state) == 1
        assert not _executed(db)

        assert efforts_job.run_batch(storage, isolation, state, 0) is True
        assert efforts_job.run_batch(storage, isolation, state, 0) is False

        assert _filled(db, activity_ids) == [True, True]
        assert _executed(db)
        assert list(state.iter_keys(migrations_walk.state_key(efforts_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_an_activity_without_any_effort_is_visited_once(self, db, storage, isolation, state, monkeypatch):
        activity_ids = _activities(db, elevation=[10.0] * 11)
        visited = _visits(monkeypatch)

        passes = [efforts_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert passes == [True, True, False]
        assert visited == activity_ids
        assert _filled(db, activity_ids) == [False, False]
        assert _executed(db)

    def test_an_install_without_samples_has_nothing_to_do(self, db, storage, isolation, state, monkeypatch):
        visited = _visits(monkeypatch)

        assert efforts_job.WALK.remaining(state) == 0
        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert visited == []
        assert _executed(db)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        user_id = make_user(db).id
        first, _ = sorted([_stored(db, user_id), _stored(db, user_id)])
        _forget_efforts(db, [first])

        with caplog.at_level("INFO"):
            assert efforts_job.run_batch(storage, isolation, state, 0) is True
            assert efforts_job.run_batch(storage, isolation, state, None) is False

        [started] = [r for r in caplog.records if r.getMessage() == "Best effort backfill started"]
        [progress] = [r for r in caplog.records if r.getMessage() == "Best effort backfill in progress"]
        [finished] = [r for r in caplog.records if r.getMessage() == "Best effort backfill finished"]
        assert (started.activities, progress.left) == (2, 1)
        assert (finished.stored, finished.skipped, finished.failed) == (1, 1, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, progress, finished))

    def test_an_activity_that_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        failing, other = _activities(db)
        error = ValueError("unexpected")
        _failing_for(monkeypatch, failing, error)

        with caplog.at_level("INFO"):
            assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, [failing, other]) == [False, True]
        [record] = [r for r in caplog.records if getattr(r, "activity_id", None) == failing]
        assert record.levelname == "ERROR" and record.exc_info[1] is error
        [finished] = [r for r in caplog.records if r.getMessage() == "Best effort backfill finished"]
        assert (finished.stored, finished.failed) == (1, 1)
        assert _executed(db)

    def test_an_outage_stops_the_pass_and_the_next_one_visits_the_activity_it_hit(
        self, db, storage, isolation, state, monkeypatch
    ):
        first, second = _activities(db)
        outage = platform_providers.StateBackendUnavailableError("state is down")
        _failing_for(monkeypatch, second, outage)

        with pytest.raises(platform_providers.StateBackendUnavailableError):
            efforts_job.run_batch(storage, isolation, state, None)

        assert _filled(db, [first, second]) == [True, False]
        assert not _executed(db)
        monkeypatch.undo()

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, [first, second]) == [True, True]
        assert _executed(db)


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-activity-best-efforts", workers=1, max_pending=2)
    monkeypatch.setattr(efforts_job, "WALK", dataclasses.replace(efforts_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    efforts_job.register_durable_handlers(jobs_registry.registry)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t"),
            {"t": migrations_events.ACTIVITY_BEST_EFFORTS_REQUESTED},
        )
    )


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_best_efforts"]
    return module


class TestRequesting:
    def test_without_durable_jobs_a_request_fills_the_efforts_on_the_pool(self, committed_sessions, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed = False
            activity_ids = _activities(db)

        efforts_job.request_activity_best_efforts()
        pool.drain()

        with committed_sessions() as db:
            assert _filled(db, activity_ids) == [True, True]
            assert _executed(db)

    @pytest.mark.usefixtures("pending")
    def test_the_request_is_named_after_the_hour(self, durable_jobs, db):
        clock = platform_runtime.get_active_platform().clock

        efforts_job.request_activity_best_efforts()
        efforts_job.request_activity_best_efforts()

        assert _requests(db) == [f"activity-best-efforts-{clock.now():%Y%m%d%H}"]

    def test_once_the_migration_is_executed_it_is_not_requested(self, durable_jobs, db):
        db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed = True
        db.commit()

        efforts_job.request_activity_best_efforts()

        assert _requests(db) == []

    @pytest.mark.usefixtures("pending")
    def test_the_job_of_a_request_fills_the_efforts(self, db):
        activity_ids = _activities(db)

        efforts_job.handle_activity_best_efforts_requested(
            new_event(migrations_events.ACTIVITY_BEST_EFFORTS_REQUESTED, {}, source="test")
        )

        assert _filled(db, activity_ids) == [True, True]
        assert _executed(db)

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = efforts_job.recurring_jobs()

        assert (job.func, job.minutes) == (efforts_job.request_activity_best_efforts, 60)
        assert job.lock_name not in (None, efforts_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (
            tasks["request_activity_best_efforts"].func,
            tasks["request_activity_best_efforts"].lock_name,
        ) == (efforts_job.request_activity_best_efforts, None)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        efforts_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_BEST_EFFORTS_REQUESTED) == (
            efforts_job.EFFORTS_SUBSCRIBER_ID,
        )
        assert registry.queue_for(efforts_job.EFFORTS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = efforts_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (efforts_job.EFFORTS_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            efforts_job.register_durable_handlers,
            efforts_job.DURABLE_SUBSCRIBER_NETS,
        )

    def test_the_pool_is_released_at_shutdown(self, monkeypatch):
        replaced = core_local_pool.BoundedPool("test-activity-best-efforts", workers=1, max_pending=2)
        monkeypatch.setattr(efforts_job, "WALK", dataclasses.replace(efforts_job.WALK, pool=replaced))

        _module().shutdown()

        assert replaced.submit_if_running(lambda: None) is None
