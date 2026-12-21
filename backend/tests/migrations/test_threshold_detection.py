"""The threshold detection replay: the job that settles the detected thresholds of every user with activities."""

import dataclasses
import uuid
from datetime import UTC, datetime

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.threshold_detection as detection_job
import migrations.walk as migrations_walk
import module_registry
import modules.training.training_threshold_detection.migration_service as detection_migration
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.crud as training_thresholds_crud
from tests._factories.activities import make_activity_at, make_samples
from tests._factories.users import make_user

_DETECTED = training_thresholds_constants.ThresholdSource.DETECTED
#: The migration rows the detection waits for: the reprocess, the merge, the peaks, the efforts and the heart-rate
#: sources.
_WAITED_FOR = (15, 16, 22, 25, 26)


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def state():
    return platform_runtime.get_active_platform().state


def _set_executed(db: Session, executed: dict[int, bool]) -> None:
    for migration_id, value in executed.items():
        db.get(migrations_models.Migration, migration_id).executed = value
    db.commit()


@pytest.fixture(autouse=True)
def _pending(db: Session) -> None:
    """Set the replay pending and what it waits for executed, as once the other walks have ended."""
    _set_executed(db, {detection_job.MIGRATION_ID: False, **dict.fromkeys(_WAITED_FOR, True)})


def _owner(db: Session) -> uuid.UUID:
    """Store a user with two runs of an hour at the same heart rate, which settling turns into detected values.

    Returns:
        The user id.
    """
    user = make_user(db, timezone="UTC")
    offsets = list(range(0, 3_600_001, 60_000))
    for start in (datetime(2024, 2, 26, 8, tzinfo=UTC), datetime(2024, 3, 4, 8, tzinfo=UTC)):
        run = make_activity_at(db, user.id, start)
        make_samples(db, run, offsets, heart_rate=[150.0] * len(offsets))
    db.commit()
    return user.id


def _owners(db: Session, count: int = 2) -> list[uuid.UUID]:
    return sorted(_owner(db) for _ in range(count))


def _detected(db: Session, user_ids: list[uuid.UUID]) -> list[int]:
    """Count each user's detected values."""
    db.expire_all()
    return [
        sum(1 for row in training_thresholds_crud.list_thresholds(user_id, db) if row.source == _DETECTED)
        for user_id in user_ids
    ]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, detection_job.MIGRATION_ID).executed


def _failing_for(monkeypatch, user_id: uuid.UUID, error: Exception) -> None:
    """Make settling one user raise ``error``."""
    real = detection_migration.settle_user

    def flaky(settled_user_id):
        if settled_user_id == user_id:
            raise error
        return real(settled_user_id)

    monkeypatch.setattr(detection_migration, "settle_user", flaky)


class TestRunningABatch:
    def test_settles_every_user_and_marks_the_migration_executed(self, db, storage, isolation, state):
        owners = _owners(db)

        assert detection_job.run_batch(storage, isolation, state, None) is False

        assert _detected(db, owners) == [2, 2]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(detection_job, "_BATCH_SIZE", 1)
        owners = _owners(db, 3)

        assert detection_job.run_batch(storage, isolation, state, None) is False

        assert _detected(db, owners) == [2, 2, 2]

    def test_a_pass_that_spends_its_budget_settles_one_user_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        owners = _owners(db)

        assert detection_job.run_batch(storage, isolation, state, 0) is True

        assert _detected(db, owners) == [2, 0]
        assert not _executed(db)
        assert detection_job.WALK.remaining(state) == 1

        assert detection_job.run_batch(storage, isolation, state, 0) is True
        assert detection_job.run_batch(storage, isolation, state, 0) is False

        assert _detected(db, owners) == [2, 2]
        assert _executed(db)
        assert list(state.iter_keys(migrations_walk.state_key(detection_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, caplog
    ):
        owners = _owners(db)

        with caplog.at_level("INFO"):
            results = [detection_job.run_batch(storage, isolation, state, 0) for _ in range(len(owners) + 1)]

        assert results[-1] is False
        walk = [r for r in caplog.records if r.getMessage().startswith("Threshold detection")]
        [started] = [r for r in walk if r.getMessage() == "Threshold detection started"]
        progress = [r for r in walk if r.getMessage() == "Threshold detection in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Threshold detection finished"]
        assert started.users == len(owners)
        assert [r.left for r in progress] == list(range(len(owners) - 1, -1, -1))
        assert [r.settled for r in progress] == list(range(1, len(owners) + 1))
        assert (finished.settled, finished.failed) == (len(owners), 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))

    def test_a_user_whose_settling_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        bad, good = _owners(db)
        error = RuntimeError("boom")
        _failing_for(monkeypatch, bad, error)

        with caplog.at_level("INFO"):
            assert detection_job.run_batch(storage, isolation, state, None) is False

        assert _detected(db, [bad, good]) == [0, 2]
        [record] = [r for r in caplog.records if getattr(r, "user_id", None) == bad]
        assert record.levelname == "ERROR" and record.exc_info[1] is error
        [summary] = [r for r in caplog.records if r.getMessage() == "Threshold detection finished"]
        assert (summary.settled, summary.failed) == (1, 1)
        assert _executed(db)

    def test_an_outage_stops_the_pass_and_the_next_one_settles_the_user_it_hit(
        self, db, storage, isolation, state, monkeypatch
    ):
        first, second = _owners(db)
        outage = platform_providers.StateBackendUnavailableError("state is down")
        _failing_for(monkeypatch, second, outage)

        with pytest.raises(platform_providers.StateBackendUnavailableError):
            detection_job.run_batch(storage, isolation, state, None)

        assert _detected(db, [first, second]) == [2, 0]
        assert not _executed(db)
        monkeypatch.undo()

        assert detection_job.run_batch(storage, isolation, state, None) is False

        assert _detected(db, [first, second]) == [2, 2]
        assert _executed(db)

    def test_a_user_settled_twice_keeps_the_same_values(self, db, storage, isolation, state):
        [owner] = _owners(db, 1)
        detection_migration.settle_user(owner)

        assert detection_job.run_batch(storage, isolation, state, None) is False

        assert _detected(db, [owner]) == [2]


class TestWhenItIsDue:
    def test_it_is_due_when_only_its_own_row_is_pending(self):
        assert detection_job._is_due() is True

    @pytest.mark.parametrize("waited_for", _WAITED_FOR, ids=["reprocess", "merge", "peaks", "efforts", "sources"])
    def test_it_waits_while_a_walk_it_reads_is_pending(self, db, waited_for):
        _set_executed(db, {waited_for: False})

        assert detection_job._is_due() is False

        _set_executed(db, {waited_for: True})

        assert detection_job._is_due() is True

    def test_once_the_migration_is_executed_it_is_not_due(self, db):
        _set_executed(db, {detection_job.MIGRATION_ID: True})

        assert detection_job._is_due() is False

    def test_what_is_left_counts_the_owners_after_the_position(self, db, state):
        _owners(db)

        assert detection_job.WALK.remaining(state) >= 2


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    detection_job.register_durable_handlers(jobs_registry.registry)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THRESHOLD_DETECTION_REQUESTED},
        )
    )


class TestRequesting:
    def test_with_durable_jobs_the_requests_of_one_hour_queue_one_pass_and_the_next_hour_another(
        self, db, durable_jobs
    ):
        clock = platform_runtime.get_active_platform().clock
        hour = f"{clock.now():%Y%m%d%H}"

        detection_job.request_threshold_detection()
        detection_job.request_threshold_detection()

        assert _requests(db) == [f"threshold-detection-{hour}"]

        clock.advance(3600)
        detection_job.request_threshold_detection()

        assert len(_requests(db)) == 2

    @pytest.mark.parametrize("waited_for", _WAITED_FOR, ids=["reprocess", "merge", "peaks", "efforts", "sources"])
    def test_with_durable_jobs_nothing_is_requested_while_a_walk_it_reads_is_pending(
        self, db, durable_jobs, waited_for
    ):
        _set_executed(db, {waited_for: False})

        detection_job.request_threshold_detection()

        assert _requests(db) == []

    def test_once_the_migration_is_executed_it_requests_nothing(self, db, durable_jobs):
        _set_executed(db, {detection_job.MIGRATION_ID: True})

        detection_job.request_threshold_detection()

        assert _requests(db) == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = detection_job.recurring_jobs()

        assert (job.func, job.minutes) == (detection_job.request_threshold_detection, 60)
        assert job.lock_name not in (None, detection_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (
            tasks["request_threshold_detection"].func,
            tasks["request_threshold_detection"].lock_name,
        ) == (detection_job.request_threshold_detection, None)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        detection_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.THRESHOLD_DETECTION_REQUESTED) == (
            detection_job.DETECTION_SUBSCRIBER_ID,
        )
        assert registry.queue_for(detection_job.DETECTION_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = detection_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (detection_job.DETECTION_SUBSCRIBER_ID, None)
        assert net.exempt_reason

    def test_the_pool_is_released_at_shutdown(self):
        [module] = [module for module in module_registry.MODULES if module.name == "migrations_threshold_detection"]

        assert module.shutdown is detection_job.shutdown_pool
