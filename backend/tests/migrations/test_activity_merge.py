"""The merge data migration: the job that walks the users with activities, and how it is requested and run."""

import contextlib
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import psycopg
import pytest
import sqlalchemy as sa
from jasil.events import new_event
from jasil.jobs import ContinueJob, DeferJob
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import migrations.activity_merge as merge_job
import migrations.activity_peaks as peaks_job
import migrations.activity_reprocess as reprocess_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.threshold_detection as detection_job
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.migration_service as ingestion_migration
import modules.activities.computation as activities_computation
from tests._factories.activities import make_activity, make_activity_at
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool

_START = datetime(2026, 12, 5, 19, 15, 25, tzinfo=UTC)

#: Database errors a retry gets past, in the shape psycopg and SQLAlchemy raise them.
_BUSY_DATABASE = [
    OperationalError("UPDATE", {}, psycopg.errors.DeadlockDetected("deadlock detected")),
    OperationalError("UPDATE", {}, psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")),
]
_BUSY_DATABASE_IDS = ["deadlock", "lock timeout"]

pytestmark = pytest.mark.usefixtures("upgrade_pending")


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


def _below_the_analysis_version(db: Session) -> None:
    """Store an activity the reprocess has not recomputed yet, which the merge waits for."""
    make_activity(db, make_user(db).id)
    db.commit()


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, merge_job.MIGRATION_ID).executed


def _owner_with_a_duplicate(db: Session, index: int) -> uuid.UUID:
    """Store a user's run twice, a Garmin sync and a GPX upload, as v0.21 left them and the reprocess recomputed them.

    Returns:
        The user id.
    """
    user = make_user(db, timezone="UTC")
    garmin = activity_contracts.NewSource(
        "garmin",
        str(1000 + index),
        None,
        _START,
        activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
        activity_constants.SOURCE_CHANNEL_GARMIN_SYNC,
    )
    gpx = activity_contracts.NewSource(
        "file", None, f"{index:064d}", _START, 1, activity_constants.SOURCE_CHANNEL_UPLOAD
    )
    for source in (garmin, gpx):
        make_activity_at(db, user.id, _START, duration=timedelta(minutes=58), source=source)
    db.execute(
        sa.update(activity_models.Activity)
        .where(activity_models.Activity.user_id == user.id)
        .values(analysis_version=activities_computation.ANALYSIS_VERSION)
    )
    db.commit()
    return user.id


def _owners(db: Session, count: int = 2) -> list[uuid.UUID]:
    return sorted(_owner_with_a_duplicate(db, index) for index in range(count))


def _activity_counts(db: Session, user_ids: list[uuid.UUID]) -> list[int]:
    db.expire_all()
    return [
        db.scalar(
            sa.select(sa.func.count())
            .select_from(activity_models.Activity)
            .where(activity_models.Activity.user_id == u)
        )
        for u in user_ids
    ]


def _failing_for(monkeypatch, user_id: uuid.UUID, error: Exception, failures: int = 100) -> None:
    """Make merging one user's activities raise ``error`` on its first ``failures`` attempts."""
    real = ingestion_migration.merge_same_efforts
    attempts: list[None] = []

    def flaky(merged_user_id, provider):
        if merged_user_id == user_id and len(attempts) < failures:
            attempts.append(None)
            raise error
        return real(merged_user_id, provider)

    monkeypatch.setattr(ingestion_migration, "merge_same_efforts", flaky)


class TestRunningABatch:
    def test_merges_the_duplicates_of_every_user_and_marks_the_migration_executed(self, db, storage, isolation, state):
        owners = _owners(db)

        assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, owners) == [1, 1]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(merge_job, "_BATCH_SIZE", 1)
        owners = _owners(db, 3)

        assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, owners) == [1, 1, 1]

    def test_a_pass_that_spends_its_budget_finishes_one_user_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        owners = _owners(db)

        assert merge_job.run_batch(storage, isolation, state, 0) is True

        assert _activity_counts(db, owners) == [1, 2]
        assert not _executed(db)

        assert merge_job.run_batch(storage, isolation, state, 0) is True
        assert merge_job.run_batch(storage, isolation, state, 0) is False

        assert _activity_counts(db, owners) == [1, 1]
        assert _executed(db)

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        owners = _owners(db)

        with caplog.at_level("INFO"):
            results = [merge_job.run_batch(storage, isolation, state, 0) for _ in range(len(owners) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Activity merge")]
        [started] = [r for r in walk if r.getMessage() == "Activity merge started"]
        progress = [r for r in walk if r.getMessage() == "Activity merge in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Activity merge finished"]
        assert started.users == len(owners)
        # A zero budget finishes one user a pass; the pass after the last one finds none left and finishes.
        assert [r.left for r in progress] == list(range(len(owners) - 1, -1, -1)), (
            "one line per pass, with what is left"
        )
        assert [r.merged for r in progress] == list(range(1, len(owners) + 1)), "the walk's totals so far"
        assert (finished.users, finished.merged, finished.conflicts, finished.failed) == (
            len(owners),
            len(owners),
            0,
            0,
        )
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))
        assert list(state.iter_keys(migrations_walk.state_key(merge_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_a_user_whose_merge_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        bad, good = _owners(db)
        error = RuntimeError("boom")
        _failing_for(monkeypatch, bad, error)

        with caplog.at_level("INFO"):
            assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, [bad, good]) == [2, 1]
        [record] = [r for r in caplog.records if getattr(r, "user_id", None) == bad]
        assert record.levelname == "ERROR" and record.exc_info[1] is error
        [summary] = [r for r in caplog.records if r.getMessage() == "Activity merge finished"]
        assert (summary.users, summary.failed) == (2, 1)
        assert _executed(db)

    @pytest.mark.parametrize(
        "outage",
        [
            platform_providers.StorageBackendUnavailableError("storage is down"),
            platform_providers.StateBackendUnavailableError("state is down"),
            core_exceptions.ServiceUnavailableError("busy"),
            OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
            *_BUSY_DATABASE,
        ],
        ids=["storage", "state", "service", "database", *_BUSY_DATABASE_IDS],
    )
    def test_an_outage_stops_the_pass_and_the_next_one_merges_the_user_it_hit(
        self, db, storage, isolation, state, monkeypatch, outage
    ):
        first, second = _owners(db)
        _failing_for(monkeypatch, second, outage, failures=1)

        with pytest.raises(type(outage)):
            merge_job.run_batch(storage, isolation, state, None)

        assert _activity_counts(db, [first, second]) == [1, 2]
        assert not _executed(db)

        assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, [first, second]) == [1, 1]
        assert _executed(db)


def _retried_counts(state) -> dict[str, bytes | None]:
    return {key: state.get(key) for key in state.iter_keys("endurain:") if "activity_merge:retried" in key}


#: Errors counted against the user they stop: a busy dependency, and storage refusing one object.
_COUNTED = [
    core_exceptions.ServiceUnavailableError("busy"),
    *_BUSY_DATABASE,
    platform_providers.StorageBackendUnavailableError("access denied", transient=False),
]
_COUNTED_IDS = ["service", *_BUSY_DATABASE_IDS, "refused"]


class TestAUserThatKeepsStoppingThePass:
    @pytest.mark.parametrize("error", _COUNTED, ids=_COUNTED_IDS)
    def test_four_failures_then_a_success_merge_the_user(self, db, storage, isolation, state, monkeypatch, error):
        first, second = _owners(db)
        _failing_for(monkeypatch, first, error, failures=4)

        for _ in range(4):
            with pytest.raises(type(error)):
                merge_job.run_batch(storage, isolation, state, None)
            assert _activity_counts(db, [first, second]) == [2, 2]

        assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, [first, second]) == [1, 1]
        assert _retried_counts(state) == {}, "the count is dropped once the user is finished"

    @pytest.mark.parametrize("error", _COUNTED, ids=_COUNTED_IDS)
    def test_the_fifth_failure_counts_the_user_failed_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog, error
    ):
        poison, other = _owners(db)
        _failing_for(monkeypatch, poison, error)
        for _ in range(4):
            with pytest.raises(type(error)):
                merge_job.run_batch(storage, isolation, state, None)

        with caplog.at_level("INFO"):
            assert merge_job.run_batch(storage, isolation, state, None) is False

        assert _activity_counts(db, [poison, other]) == [2, 1]
        [record] = [r for r in caplog.records if getattr(r, "user_id", None) == poison and r.levelname == "ERROR"]
        assert record.exc_info[1] is error
        [summary] = [r for r in caplog.records if r.getMessage() == "Activity merge finished"]
        assert (summary.users, summary.failed) == (2, 1)
        assert _executed(db)
        assert _retried_counts(state) == {}

    @pytest.mark.parametrize(
        "error",
        [
            platform_providers.StorageBackendUnavailableError("storage is down"),
            platform_providers.StateBackendUnavailableError("state is down"),
            OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
        ],
        ids=["storage", "state", "database"],
    )
    def test_a_dependency_out_of_reach_is_retried_and_never_counted(
        self, db, storage, isolation, state, monkeypatch, error
    ):
        # An outage of the whole dependency stops every pass at its first user; counting it would fail that one.
        poison, other = _owners(db)
        _failing_for(monkeypatch, poison, error, failures=6)

        for _ in range(6):
            with pytest.raises(type(error)):
                merge_job.run_batch(storage, isolation, state, None)
        assert _retried_counts(state) == {}

        assert merge_job.run_batch(storage, isolation, state, None) is False
        assert _activity_counts(db, [poison, other]) == [1, 1]


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    merge_job.register_durable_handlers(jobs_registry.registry)


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-merge", workers=1, max_pending=2)
    monkeypatch.setattr(merge_job, "WALK", dataclasses.replace(merge_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


@pytest.fixture
def one_user_per_pass(monkeypatch):
    """A durable pass budget of nothing, so a pass finishes one user."""
    monkeypatch.setattr(core_config.settings, "JOBS_LEASE_SECONDS", 0)
    monkeypatch.setattr(core_config, "PASS_MIN_SECONDS", 0)


def _detection_requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THRESHOLD_DETECTION_REQUESTED},
        )
    )


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.ACTIVITY_MERGE_REQUESTED},
        )
    )


class TestRequestingTheMerge:
    def test_with_durable_jobs_nothing_is_requested_while_an_activity_is_below_the_analysis_version(
        self, db, durable_jobs
    ):
        _below_the_analysis_version(db)

        merge_job.request_merge()

        assert _requests(db) == []

    def test_without_durable_jobs_nothing_is_run_while_an_activity_is_below_the_analysis_version(
        self, db, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        _below_the_analysis_version(db)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        merge_job.request_merge()

        assert submitted == []

    def test_with_durable_jobs_the_requests_of_one_hour_queue_one_pass_and_the_next_hour_another(
        self, db, durable_jobs
    ):
        clock = platform_runtime.get_active_platform().clock
        hour = f"{clock.now():%Y%m%d%H}"

        merge_job.request_merge()
        merge_job.request_merge()

        assert _requests(db) == [f"activity-merge-{hour}"]

        clock.advance(3600)
        merge_job.request_merge()

        assert len(_requests(db)) == 2

    def test_without_durable_jobs_the_run_goes_to_the_pool_and_publishes_nothing(
        self, committed_sessions, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            owners = _owners(db)

        merge_job.request_merge()
        pool.drain()

        with committed_sessions() as db:
            assert _activity_counts(db, owners) == [1, 1]
            assert _executed(db)
            assert _requests(db) == []

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        db.get(migrations_models.Migration, merge_job.MIGRATION_ID).executed = True
        db.commit()
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        merge_job.request_merge()

        assert submitted == []
        assert _requests(db) == []

    def test_with_durable_jobs_the_reprocess_requests_it_when_its_walk_ends(
        self, db, storage, isolation, state, durable_jobs
    ):
        _below_the_analysis_version(db)
        merge_job.request_merge()
        assert _requests(db) == []

        assert reprocess_job.run_batch(storage, isolation, state, None) is False

        assert len(_requests(db)) == 1

    def test_with_durable_jobs_the_end_of_the_walk_requests_the_threshold_detection(
        self, db, storage, isolation, state, durable_jobs
    ):
        detection_job.register_durable_handlers(jobs_registry.registry)
        _owners(db)
        pending = {reprocess_job.MIGRATION_ID: False, peaks_job.MIGRATION_ID: False, detection_job.MIGRATION_ID: True}
        for migration_id, is_pending in pending.items():
            db.get(migrations_models.Migration, migration_id).executed = not is_pending
        db.commit()
        detection_job.request_threshold_detection()
        assert _detection_requests(db) == [], "the detection waits while the merge is pending"

        assert merge_job.run_batch(storage, isolation, state, None) is False

        assert len(_detection_requests(db)) == 1

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = merge_job.recurring_jobs()

        assert (job.func, job.minutes) == (merge_job.request_merge, 60)
        assert job.lock_name not in (None, merge_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_activity_merge"].func, tasks["request_activity_merge"].lock_name) == (
            merge_job.request_merge,
            None,
        )


def _event():
    return new_event(migrations_events.ACTIVITY_MERGE_REQUESTED, {}, source="test")


class TestTheDurableHandler:
    def test_a_pass_with_users_left_continues_the_same_job_until_the_last_one_ends_it(
        self, db, storage, one_user_per_pass
    ):
        owners = _owners(db)
        # A continued job runs again with its own event.
        event = _event()

        with pytest.raises(ContinueJob):
            merge_job.handle_merge_requested(event)

        assert not _executed(db)
        for _ in owners:
            with contextlib.suppress(ContinueJob):
                merge_job.handle_merge_requested(event)
        assert _activity_counts(db, owners) == [1, 1]
        assert _executed(db)

    def test_the_job_of_a_later_request_ends_at_once_while_another_walks(self, db, storage, one_user_per_pass):
        owners = _owners(db)
        walking = _event()
        with pytest.raises(ContinueJob):
            merge_job.handle_merge_requested(walking)

        merge_job.handle_merge_requested(_event())

        assert sorted(_activity_counts(db, owners)) == [1, 2]
        for _ in owners:
            with contextlib.suppress(ContinueJob):
                merge_job.handle_merge_requested(walking)
        assert _activity_counts(db, owners) == [1, 1]

    def test_a_walk_whose_job_stopped_is_taken_over_once_its_lease_lapses(self, db, storage, one_user_per_pass):
        owners = _owners(db)
        stopped = _event()
        with pytest.raises(ContinueJob):
            merge_job.handle_merge_requested(stopped)

        platform_runtime.get_active_platform().clock.advance(migrations_walk.CHAIN_LEASE_SECONDS + 1)
        taking_over = _event()
        with pytest.raises(ContinueJob):
            merge_job.handle_merge_requested(taking_over)
        merge_job.handle_merge_requested(stopped)

        assert _activity_counts(db, owners) == [1, 1]
        assert not _executed(db), "the job that took over marks the migration executed on its next pass"

    @pytest.mark.parametrize(
        "error",
        [core_exceptions.ServiceUnavailableError("busy"), *_BUSY_DATABASE],
        ids=["service", *_BUSY_DATABASE_IDS],
    )
    def test_a_busy_dependency_defers_the_job(self, db, storage, monkeypatch, error):
        [owner] = _owners(db, 1)
        _failing_for(monkeypatch, owner, error)
        now = platform_runtime.get_active_platform().clock.now()

        with pytest.raises(DeferJob) as deferred:
            merge_job.handle_merge_requested(_event())

        assert deferred.value.retry_at > now
        assert deferred.value.__cause__ is error
        assert _activity_counts(db, [owner]) == [2]

    @pytest.mark.parametrize(
        "outage",
        [
            platform_providers.StorageBackendUnavailableError("storage is down"),
            OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
        ],
        ids=["storage", "database"],
    )
    def test_an_outage_is_left_to_the_runners_own_deferral(self, db, storage, monkeypatch, outage):
        [owner] = _owners(db, 1)
        _failing_for(monkeypatch, owner, outage)

        with pytest.raises(type(outage)):
            merge_job.handle_merge_requested(_event())

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        merge_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_MERGE_REQUESTED) == (merge_job.MERGE_SUBSCRIBER_ID,)
        assert registry.queue_for(merge_job.MERGE_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = merge_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (merge_job.MERGE_SUBSCRIBER_ID, None)
        assert net.exempt_reason


class TestThePoolRun:
    def test_a_pass_with_users_left_queues_the_next_one_until_the_walk_ends(
        self, committed_sessions, storage, pool, monkeypatch, one_user_per_pass
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            owners = _owners(db)

        merge_job.request_merge()
        pool.drain()

        assert len(pool.futures) == len(owners) + 1
        with committed_sessions() as db:
            assert _activity_counts(db, owners) == [1, 1]
            assert _executed(db)

    @pytest.mark.parametrize(
        "error",
        [platform_providers.StorageBackendUnavailableError("down"), *_BUSY_DATABASE],
        ids=["storage", *_BUSY_DATABASE_IDS],
    )
    def test_a_busy_dependency_ends_the_run_with_a_warning_for_the_hourly_request_to_resume(
        self, db, storage, pool, monkeypatch, caplog, error
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        [owner] = _owners(db, 1)
        _failing_for(monkeypatch, owner, error)

        merge_job.request_merge()
        pool.drain()

        assert len(pool.futures) == 1
        assert pool.futures[0].exception() is None
        assert [r.levelname for r in caplog.records if r.name == migrations_walk.logger.name] == ["WARNING"]
        assert _activity_counts(db, [owner]) == [2]


class _HeldLock:
    """A lock provider whose locks another replica already holds."""

    @contextlib.contextmanager
    def try_acquire(self, name: str, ttl_seconds: int | None = None):
        yield False


class _RecordingLock:
    """A lock provider that grants every lock and remembers the names it was asked for."""

    def __init__(self) -> None:
        self.names: list[str] = []

    @contextlib.contextmanager
    def try_acquire(self, name: str, ttl_seconds: int | None = None):
        self.names.append(name)
        yield True


def _use_lock(lock) -> None:
    platform_runtime.set_active_platform(dataclasses.replace(platform_runtime.get_active_platform(), lock=lock))


class TestTwoPassesNeverRunAtOnce:
    def test_a_pass_takes_the_migration_lock(self, db, storage):
        lock = _RecordingLock()
        _use_lock(lock)

        merge_job.handle_merge_requested(_event())

        assert lock.names == [merge_job.LOCK_NAME]

    def test_a_pass_defers_its_job_while_another_pass_holds_the_lock(self, db, storage):
        owners = _owners(db, 1)
        _use_lock(_HeldLock())
        now = platform_runtime.get_active_platform().clock.now()

        with pytest.raises(DeferJob) as deferred:
            merge_job.handle_merge_requested(_event())

        assert deferred.value.retry_at > now
        assert _activity_counts(db, owners) == [2]
        assert not _executed(db)


class TestShutdown:
    def test_stops_the_pool(self, monkeypatch):
        stub = MagicMock()
        monkeypatch.setattr(merge_job, "WALK", dataclasses.replace(merge_job.WALK, pool=stub))

        merge_job.shutdown_pool()

        stub.shutdown.assert_called_once_with()

    def test_the_pool_is_released_at_shutdown(self):
        [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_merge"]

        assert module.shutdown is merge_job.shutdown_pool
