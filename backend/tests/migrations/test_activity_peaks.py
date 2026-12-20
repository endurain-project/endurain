"""The peaks backfill: the job that computes the peaks of the samples stored without them."""

import dataclasses
import uuid

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import core.config as core_config
import core.job_queues as core_job_queues
import migrations.activity_peaks as peaks_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.threshold_detection as detection_job
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as streams_models
from tests._factories.activities import make_activity, make_samples
from tests._factories.users import make_user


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
def _pending(db: Session) -> None:
    """Set the backfill pending, as on a database that held samples stored before the peaks."""
    db.get(migrations_models.Migration, peaks_job.MIGRATION_ID).executed = False
    db.commit()


def _stored_without_peaks(db: Session, user_id: uuid.UUID, heart_rate: float = 160.0) -> uuid.UUID:
    """Store an activity whose samples have no peaks row, as samples stored before the peaks are.

    Returns:
        The activity id.
    """
    activity = make_activity(db, user_id)
    streams_crud.create_activity_samples(
        activity.id,
        streams_contracts.ParsedSamples(offsets_ms=list(range(0, 11000, 1000)), heart_rate=[heart_rate] * 11),
        db,
    )
    db.execute(sa.delete(streams_models.ActivityPeaks).where(streams_models.ActivityPeaks.activity_id == activity.id))
    db.commit()
    return activity.id


def _activities(db: Session, count: int = 2) -> list[uuid.UUID]:
    user_id = make_user(db).id
    return sorted(_stored_without_peaks(db, user_id, heart_rate=150.0 + index) for index in range(count))


def _peaks(db: Session, activity_ids: list[uuid.UUID]) -> list[bool]:
    db.expire_all()
    peaks = streams_models.ActivityPeaks
    stored = set(db.scalars(sa.select(peaks.activity_id).where(peaks.activity_id.in_(activity_ids))))
    return [activity_id in stored for activity_id in activity_ids]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, peaks_job.MIGRATION_ID).executed


def _failing_for(monkeypatch, activity_id: uuid.UUID, error: Exception) -> None:
    """Make storing the peaks of one activity raise ``error``."""
    real = streams_migration.store_missing_peaks

    def flaky(stored_id):
        if stored_id == activity_id:
            raise error
        return real(stored_id)

    monkeypatch.setattr(streams_migration, "store_missing_peaks", flaky)


class TestRunningABatch:
    def test_computes_every_missing_peaks_row_and_marks_the_migration_executed(self, db, storage, isolation, state):
        activity_ids = _activities(db)

        assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert _peaks(db, activity_ids) == [True, True]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(peaks_job, "_BATCH_SIZE", 1)
        activity_ids = _activities(db, 3)

        assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert _peaks(db, activity_ids) == [True, True, True]

    def test_a_pass_that_spends_its_budget_visits_one_activity_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        activity_ids = _activities(db)

        assert peaks_job.run_batch(storage, isolation, state, 0) is True
        assert _peaks(db, activity_ids) == [True, False]
        assert not _executed(db)

        assert peaks_job.run_batch(storage, isolation, state, 0) is True
        assert peaks_job.run_batch(storage, isolation, state, 0) is False

        assert _peaks(db, activity_ids) == [True, True]
        assert _executed(db)
        assert list(state.iter_keys(migrations_walk.state_key(peaks_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_samples_that_already_have_peaks_are_not_visited(self, db, storage, isolation, state, monkeypatch):
        user_id = make_user(db).id
        with_peaks = make_activity(db, user_id)
        make_samples(db, with_peaks, [0, 1000], heart_rate=[100.0, 101.0])
        db.commit()
        visited: list[uuid.UUID] = []
        real = streams_migration.store_missing_peaks
        monkeypatch.setattr(streams_migration, "store_missing_peaks", lambda a: visited.append(a) or real(a))

        assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert visited == []

    def test_the_operator_sees_the_walk_finish_with_what_it_stored(self, db, storage, isolation, state, caplog):
        _activities(db)

        with caplog.at_level("INFO"):
            assert peaks_job.run_batch(storage, isolation, state, None) is False

        [started] = [r for r in caplog.records if r.getMessage() == "Activity peaks backfill started"]
        [finished] = [r for r in caplog.records if r.getMessage() == "Activity peaks backfill finished"]
        assert started.activities == 2
        assert (finished.stored, finished.skipped, finished.failed) == (2, 0, 0)
        assert all(r.levelname == "INFO" and r.console is True for r in (started, finished))

    def test_an_activity_whose_peaks_fail_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        failing, other = _activities(db)
        error = ValueError("unexpected")
        _failing_for(monkeypatch, failing, error)

        with caplog.at_level("INFO"):
            assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert _peaks(db, [failing, other]) == [False, True]
        [record] = [r for r in caplog.records if getattr(r, "activity_id", None) == failing]
        assert record.levelname == "ERROR" and record.exc_info[1] is error
        [finished] = [r for r in caplog.records if r.getMessage() == "Activity peaks backfill finished"]
        assert (finished.stored, finished.failed) == (1, 1)
        assert _executed(db)

    def test_an_outage_stops_the_pass_and_the_next_one_visits_the_activity_it_hit(
        self, db, storage, isolation, state, monkeypatch
    ):
        first, second = _activities(db)
        outage = platform_providers.StateBackendUnavailableError("state is down")
        _failing_for(monkeypatch, second, outage)

        with pytest.raises(platform_providers.StateBackendUnavailableError):
            peaks_job.run_batch(storage, isolation, state, None)

        assert _peaks(db, [first, second]) == [True, False]
        assert not _executed(db)
        monkeypatch.undo()

        assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert _peaks(db, [first, second]) == [True, True]
        assert _executed(db)


def _set_executed(db: Session, executed: dict[int, bool]) -> None:
    for migration_id, value in executed.items():
        db.get(migrations_models.Migration, migration_id).executed = value
    db.commit()


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    peaks_job.register_durable_handlers(jobs_registry.registry)
    detection_job.register_durable_handlers(jobs_registry.registry)


def _detection_requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.THRESHOLD_DETECTION_REQUESTED},
        )
    )


class TestRequesting:
    def test_the_backfill_is_due_while_it_is_not_executed(self, db):
        assert peaks_job._is_due() is True

        _set_executed(db, {peaks_job.MIGRATION_ID: True})

        assert peaks_job._is_due() is False

    def test_what_is_left_counts_the_samples_without_peaks(self, db, state):
        _activities(db)

        assert peaks_job.WALK.remaining(state) >= 2

    def test_with_durable_jobs_the_end_of_the_walk_requests_the_threshold_detection(
        self, db, storage, isolation, state, durable_jobs
    ):
        _activities(db)
        _set_executed(db, {15: True, 16: True, 25: True, 26: True, detection_job.MIGRATION_ID: False})
        detection_job.request_threshold_detection()
        assert _detection_requests(db) == [], "the detection waits while the peaks are pending"

        assert peaks_job.run_batch(storage, isolation, state, None) is False

        assert len(_detection_requests(db)) == 1

    def test_a_pass_that_leaves_activities_does_not_request_the_threshold_detection(
        self, db, storage, isolation, state, durable_jobs
    ):
        _activities(db)
        _set_executed(db, {15: True, 16: True, 25: True, 26: True, detection_job.MIGRATION_ID: False})

        assert peaks_job.run_batch(storage, isolation, state, 0) is True

        assert _detection_requests(db) == []

    def test_the_request_is_named_after_the_hour(self, durable_jobs, db):
        clock = platform_runtime.get_active_platform().clock

        peaks_job.request_activity_peaks()
        peaks_job.request_activity_peaks()

        requests = list(
            db.scalars(
                sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t"),
                {"t": migrations_events.ACTIVITY_PEAKS_REQUESTED},
            )
        )
        assert requests == [f"activity-peaks-{clock.now():%Y%m%d%H}"]

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = peaks_job.recurring_jobs()

        assert (job.func, job.minutes) == (peaks_job.request_activity_peaks, 60)
        assert job.lock_name not in (None, peaks_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        assert (tasks["request_activity_peaks"].func, tasks["request_activity_peaks"].lock_name) == (
            peaks_job.request_activity_peaks,
            None,
        )

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        peaks_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_PEAKS_REQUESTED) == (peaks_job.PEAKS_SUBSCRIBER_ID,)
        assert registry.queue_for(peaks_job.PEAKS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = peaks_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (peaks_job.PEAKS_SUBSCRIBER_ID, None)
        assert net.exempt_reason

    def test_the_pool_is_released_at_shutdown(self):
        [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_peaks"]

        assert module.shutdown is peaks_job.shutdown_pool
