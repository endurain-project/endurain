"""The training efforts data migration: the walk that computes the effort of the activities stored before it."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.threshold_detection as detection_job
import migrations.training_efforts as efforts_job
import migrations.walk as migrations_walk
import module_registry
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.migration_service as training_load_migration
import modules.training.training_load.models as training_load_models
from tests._factories.activities import make_activity, make_samples, set_activity_trim_window
from tests._factories.training import make_effort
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


def _with_samples(db: Session) -> uuid.UUID:
    activity = make_activity(db, make_user(db).id)
    make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[150.0] * 5)
    return activity.id


def _stored_without_efforts(db: Session) -> list[uuid.UUID]:
    """Store two activities with samples and no effort, and one without samples.

    The migration is set pending, as its revision registers it on such a database.

    Returns:
        The ids of the activities with samples, in id order.
    """
    activity_ids = sorted(_with_samples(db) for _ in range(2))
    make_activity(db, make_user(db).id)
    db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed = False
    db.commit()
    return activity_ids


def _filled(db: Session, activity_ids: list[uuid.UUID]) -> list[bool]:
    efforts = training_load_crud.get_efforts(activity_ids, db)
    return [activity_id in efforts for activity_id in activity_ids]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed


class TestRunningABatch:
    def test_fills_every_effort_and_marks_the_migration_executed(self, db, storage, isolation, state):
        activity_ids = _stored_without_efforts(db)

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, activity_ids) == [True, True]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(efforts_job, "_BATCH_SIZE", 1)
        activity_ids = _stored_without_efforts(db)

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, activity_ids) == [True, True]

    def test_a_pass_that_spends_its_budget_fills_one_effort_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        first, second = _stored_without_efforts(db)

        assert efforts_job.run_batch(storage, isolation, state, 0) is True
        assert _filled(db, [first, second]) == [True, False]
        assert efforts_job.run_batch(storage, isolation, state, 0) is True
        assert _filled(db, [first, second]) == [True, True]
        assert not _executed(db)

        assert efforts_job.run_batch(storage, isolation, state, 0) is False
        assert _executed(db)

    def test_a_current_effort_is_kept_and_counted_as_skipped(self, db, storage, isolation, state, caplog):
        activity_ids = _stored_without_efforts(db)
        kept = make_activity(db, make_user(db).id)
        make_samples(db, kept, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, kept, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
        db.commit()

        with caplog.at_level("INFO"):
            assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert training_load_crud.get_efforts([kept.id], db)[kept.id].hr_min_bpm == 90
        [finished] = [r for r in caplog.records if r.getMessage() == "Training effort computation finished"]
        assert (finished.filled, finished.skipped, finished.failed) == (len(activity_ids), 1, 0)

    def test_an_effort_computed_from_replaced_samples_is_computed_again(self, db, storage, isolation, state):
        activity_ids = _stored_without_efforts(db)
        stale = make_activity(db, make_user(db).id)
        make_samples(db, stale, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, stale, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
        db.execute(
            sa.update(training_load_models.TrainingActivityEffort)
            .where(training_load_models.TrainingActivityEffort.activity_id == stale.id)
            .values(samples_stored_at=None)
        )
        db.commit()

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert training_load_crud.get_efforts([stale.id], db)[stale.id].hr_min_bpm == 120
        assert _filled(db, activity_ids) == [True, True]

    def test_an_effort_with_different_trim_bounds_is_computed_again(self, db, storage, isolation, state):
        activity = make_activity(db, make_user(db).id)
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[100.0, 150.0, 160.0])
        set_activity_trim_window(db, activity.id, 1000, 2000)
        make_effort(db, activity, hr_min_bpm=90, hr_seconds=(1.0,), normalized_graded_speed=None)
        db.get(migrations_models.Migration, efforts_job.MIGRATION_ID).executed = False
        db.commit()

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        effort = training_load_crud.get_efforts([activity.id], db)[activity.id]
        assert (effort.hr_min_bpm, effort.trim_window) == (150, (1000, 2000))

    def test_an_activity_that_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        failing, other = _stored_without_efforts(db)
        real = training_load_migration.settle_effort_if_missing

        def flaky(activity_id, stored_at):
            if activity_id == failing:
                raise ValueError("unexpected")
            return real(activity_id, stored_at)

        monkeypatch.setattr(training_load_migration, "settle_effort_if_missing", flaky)

        with caplog.at_level("INFO"):
            assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert _filled(db, [failing, other]) == [False, True]
        assert _executed(db)
        [finished] = [r for r in caplog.records if r.getMessage() == "Training effort computation finished"]
        assert (finished.filled, finished.failed) == (1, 1)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        activity_ids = _stored_without_efforts(db)

        with caplog.at_level("INFO"):
            results = [efforts_job.run_batch(storage, isolation, state, 0) for _ in range(len(activity_ids) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Training effort computation")]
        [started] = [r for r in walk if r.getMessage() == "Training effort computation started"]
        progress = [r for r in walk if r.getMessage() == "Training effort computation in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Training effort computation finished"]
        assert started.activities == len(activity_ids)
        # A zero budget visits one activity a pass; the pass after the last one finds none left and finishes.
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert [r.filled for r in progress] == [1, 2], "the walk's totals so far"
        assert (finished.filled, finished.skipped, finished.failed) == (len(activity_ids), 0, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))
        assert list(state.iter_keys(migrations_walk.state_key(efforts_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-training-efforts", workers=1, max_pending=2)
    monkeypatch.setattr(efforts_job, "WALK", dataclasses.replace(efforts_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.TRAINING_EFFORTS_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_fills_the_efforts_on_the_pool(self, committed_sessions, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            activity_ids = _stored_without_efforts(db)

        efforts_job.request_training_efforts()
        pool.drain()

        with committed_sessions() as db:
            assert _filled(db, activity_ids) == [True, True]
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        efforts_job.request_training_efforts()

        assert submitted == []
        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = efforts_job.recurring_jobs()

        assert (job.func, job.minutes) == (efforts_job.request_training_efforts, 60)
        assert job.lock_name not in (None, efforts_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_training_efforts"].func, tasks["request_training_efforts"].lock_name) == (
            efforts_job.request_training_efforts,
            None,
        )


def _set_detection_pending(db: Session) -> None:
    """Set the threshold detection pending and the other walks it waits for executed."""
    waited_for = dict.fromkeys((15, 22, 26), True)
    for migration_id, executed in {**waited_for, detection_job.MIGRATION_ID: False}.items():
        db.get(migrations_models.Migration, migration_id).executed = executed
    db.commit()


def _detection_requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THRESHOLD_DETECTION_REQUESTED},
        )
    )


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    detection_job.register_durable_handlers(jobs_registry.registry)


class TestRequestingTheThresholdDetection:
    def test_with_durable_jobs_the_end_of_the_walk_requests_it(self, db, storage, isolation, state, durable_jobs):
        _stored_without_efforts(db)
        _set_detection_pending(db)
        detection_job.request_threshold_detection()
        assert _detection_requests(db) == [], "the detection waits while the efforts are pending"

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert len(_detection_requests(db)) == 1

    def test_a_pass_that_leaves_activities_does_not_request_it(self, db, storage, isolation, state, durable_jobs):
        _stored_without_efforts(db)
        _set_detection_pending(db)

        assert efforts_job.run_batch(storage, isolation, state, 0) is True

        assert _detection_requests(db) == []

    def test_without_durable_jobs_the_end_of_the_walk_hands_a_pass_to_the_detection_pool(
        self, db, storage, isolation, state, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        submitted: list[object] = []
        monkeypatch.setattr(
            detection_job.WALK.pool, "submit", lambda _run, walk, *_args, **_kwargs: submitted.append(walk)
        )
        _stored_without_efforts(db)
        _set_detection_pending(db)

        assert efforts_job.run_batch(storage, isolation, state, None) is False

        assert submitted == [detection_job.WALK]
        assert _detection_requests(db) == []


def _event():
    return new_event(migrations_events.TRAINING_EFFORTS_REQUESTED, {}, source="test")


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_training_efforts"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_fills_the_efforts(self, db):
        activity_ids = _stored_without_efforts(db)

        efforts_job.handle_training_efforts_requested(_event())

        assert _filled(db, activity_ids) == [True, True]
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        efforts_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.TRAINING_EFFORTS_REQUESTED) == (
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


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-training-efforts", workers=1, max_pending=2)
        monkeypatch.setattr(efforts_job, "WALK", dataclasses.replace(efforts_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
