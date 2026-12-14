"""The track overview data migration: the walk that fills the overview of the samples stored before it."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.track_overviews as overview_job
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as activity_streams_models
from tests._factories.activities import make_activity, make_samples
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool

_SAMPLES = activity_streams_models.ActivitySamples
_ENCODED_TRACK = "_atqG_{rc@o}@o}@"


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


def _stored_before_the_overview(db: Session) -> dict[uuid.UUID, str]:
    """Store an outdoor and an indoor activity's samples without an overview, as a v0.22 beta left them.

    The migration is set pending, as its revision registers it on such a database.

    Returns:
        The overview each activity's samples are to get, by activity id: an encoded line, and empty without GPS.
    """
    outdoor = make_activity(db, make_user(db).id)
    make_samples(db, outdoor, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
    indoor = make_activity(db, make_user(db).id)
    make_samples(db, indoor, [0, 1000], heart_rate=[140.0, 141.0])
    db.execute(update(_SAMPLES).values(track_overview=None))
    db.get(migrations_models.Migration, overview_job.MIGRATION_ID).executed = False
    db.commit()
    return {outdoor.id: _ENCODED_TRACK, indoor.id: ""}


def _overview(db: Session, activity_id: uuid.UUID) -> str | None:
    db.expire_all()
    return db.scalar(select(_SAMPLES.track_overview).where(_SAMPLES.activity_id == activity_id))


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, overview_job.MIGRATION_ID).executed


class TestRunningABatch:
    def test_fills_the_samples_stored_before_the_overview_and_marks_the_migration_executed(
        self, db, storage, isolation, state
    ):
        expected = _stored_before_the_overview(db)

        assert overview_job.run_batch(storage, isolation, state, None) is False

        assert {activity_id: _overview(db, activity_id) for activity_id in expected} == expected
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(overview_job, "_BATCH_SIZE", 1)
        expected = _stored_before_the_overview(db)

        assert overview_job.run_batch(storage, isolation, state, None) is False

        assert {activity_id: _overview(db, activity_id) for activity_id in expected} == expected

    def test_a_pass_that_spends_its_budget_fills_one_activity_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        """The budget is checked after each activity, so a pass never holds more than one activity's positions."""
        expected = _stored_before_the_overview(db)
        first, second = sorted(expected)

        assert overview_job.run_batch(storage, isolation, state, 0) is True
        assert (_overview(db, first), _overview(db, second)) == (expected[first], None)
        assert overview_job.run_batch(storage, isolation, state, 0) is True
        assert _overview(db, second) == expected[second]
        assert not _executed(db)

        assert overview_job.run_batch(storage, isolation, state, 0) is False
        assert _executed(db)

    def test_an_activity_whose_overview_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        expected = _stored_before_the_overview(db)
        failing, other = sorted(expected)
        real = streams_migration.fill_track_overview

        def flaky(activity_id):
            if activity_id == failing:
                raise ValueError("unexpected")
            return real(activity_id)

        monkeypatch.setattr(streams_migration, "fill_track_overview", flaky)

        with caplog.at_level("INFO"):
            assert overview_job.run_batch(storage, isolation, state, None) is False

        assert (_overview(db, failing), _overview(db, other)) == (None, expected[other])
        assert _executed(db)
        [finished] = [r for r in caplog.records if r.getMessage() == "Track overview computation finished"]
        assert (finished.filled, finished.failed) == (1, 1)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        expected = _stored_before_the_overview(db)

        with caplog.at_level("INFO"):
            results = [overview_job.run_batch(storage, isolation, state, 0) for _ in range(len(expected) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Track overview computation")]
        [started] = [r for r in walk if r.getMessage() == "Track overview computation started"]
        progress = [r for r in walk if r.getMessage() == "Track overview computation in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Track overview computation finished"]
        assert started.samples == len(expected)
        # A zero budget fills one activity a pass; the pass after the last one finds none left and finishes.
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert [r.filled for r in progress] == [1, 2], "the walk's totals so far"
        assert (finished.filled, finished.skipped, finished.failed) == (len(expected), 0, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))
        assert list(state.iter_keys(migrations_walk.state_key(overview_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-track-overviews", workers=1, max_pending=2)
    monkeypatch.setattr(overview_job, "WALK", dataclasses.replace(overview_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.TRACK_OVERVIEWS_REQUESTED},
        )
    )


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_fills_the_samples_on_the_pool(self, committed_sessions, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            expected = _stored_before_the_overview(db)

        overview_job.request_track_overviews()
        pool.drain()

        with committed_sessions() as db:
            assert {activity_id: _overview(db, activity_id) for activity_id in expected} == expected
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        overview_job.request_track_overviews()

        assert submitted == []
        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = overview_job.recurring_jobs()

        assert (job.func, job.minutes) == (overview_job.request_track_overviews, 60)
        assert job.lock_name not in (None, overview_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_track_overviews"].func, tasks["request_track_overviews"].lock_name) == (
            overview_job.request_track_overviews,
            None,
        )


def _event():
    return new_event(migrations_events.TRACK_OVERVIEWS_REQUESTED, {}, source="test")


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_track_overviews"]
    return module


class TestTheDurableHandler:
    def test_the_job_of_a_request_fills_the_samples(self, db):
        expected = _stored_before_the_overview(db)

        overview_job.handle_track_overviews_requested(_event())

        assert {activity_id: _overview(db, activity_id) for activity_id in expected} == expected
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        overview_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.TRACK_OVERVIEWS_REQUESTED) == (
            overview_job.OVERVIEWS_SUBSCRIBER_ID,
        )
        assert registry.queue_for(overview_job.OVERVIEWS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = overview_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (overview_job.OVERVIEWS_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            overview_job.register_durable_handlers,
            overview_job.DURABLE_SUBSCRIBER_NETS,
        )


class TestShutdown:
    def test_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-track-overviews", workers=1, max_pending=2)
        monkeypatch.setattr(overview_job, "WALK", dataclasses.replace(overview_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
