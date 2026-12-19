"""The reprocess data migration: the job that walks the old activities, and how it is requested and run."""

import contextlib
import dataclasses
import errno
import uuid
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import MagicMock

import jasil.jobs.registry as jobs_registry
import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import psycopg
import pytest
import sqlalchemy as sa
from jasil.backends.state_memory import MemoryState
from jasil.events import new_event
from jasil.jobs import ContinueJob, DeferJob
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import core.scheduler as core_scheduler
import migrations.activity_file_compression as migrations_activity_file_compression
import migrations.activity_reprocess as reprocess_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.outages as migrations_outages
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_ingestion.migration_service as ingestion_migration
import modules.activities.activity_laps.models as lap_models
import modules.activities.activity_streams.constants as stream_constants
import modules.activities.activity_streams.models as stream_models
import modules.activities.computation as activities_computation
from tests._factories.activities import make_activity
from tests._factories.reprocess import BOGUS_DERIVED, OLD, RUN, STRENGTH, TRIATHLON, degrade, import_fixture
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool

_CURRENT = activities_computation.ANALYSIS_VERSION

#: A walk that ends requests the merge; no test here runs one.
pytestmark = pytest.mark.usefixtures("upgrade_pending", "merge_requests")


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


def _state() -> platform_providers.StateProvider:
    return platform_runtime.get_active_platform().state


@pytest.fixture
def state():
    return _state()


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(
        sa.select(activity_models.Activity).where(activity_models.Activity.id == activity_id)
    ).scalar_one()


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, reprocess_job.MIGRATION_ID).executed


def _snapshot(db: Session, activity_ids: list[uuid.UUID]) -> list[tuple]:
    """Every column of the activities, and how many laps each has, so two runs compare by content."""
    db.expire_all()
    rows = []
    for activity_id in activity_ids:
        row = db.get(activity_models.Activity, activity_id)
        values = tuple((column.key, getattr(row, column.key)) for column in activity_models.Activity.__table__.columns)
        laps = db.scalar(
            sa.select(sa.func.count())
            .select_from(lap_models.ActivityLaps)
            .where(lap_models.ActivityLaps.activity_id == activity_id)
        )
        rows.append((values, laps))
    return rows


def _values(db: Session, activity_ids: list[uuid.UUID]) -> list[tuple]:
    """Every column of the activities but the analysis version."""
    db.expire_all()
    return [
        tuple(
            (column.key, getattr(db.get(activity_models.Activity, activity_id), column.key))
            for column in activity_models.Activity.__table__.columns
            if column.key != "analysis_version"
        )
        for activity_id in activity_ids
    ]


def _old_activities(db: Session, tmp_path: Path, storage, *, users: int = 2) -> list[uuid.UUID]:
    """Import a run and a strength session for each of several users, then make each look like an old analysis."""
    ids: list[uuid.UUID] = []
    for _ in range(users):
        user = make_user(db, timezone="Europe/Lisbon")
        db.commit()
        for source in (RUN, STRENGTH):
            [activity_id] = import_fixture(db, user.id, source, tmp_path, storage)
            degrade(db, activity_id)
            ids.append(activity_id)
    return ids


def _reprocessed(db: Session, activity_id: uuid.UUID) -> bool:
    row = _row(db, activity_id)
    return row.analysis_version == _CURRENT and row.distance != BOGUS_DERIVED["distance"]


#: Database errors a retry gets past, in the shape psycopg and SQLAlchemy raise them.
_BUSY_DATABASE = [
    OperationalError("UPDATE", {}, psycopg.errors.DeadlockDetected("deadlock detected")),
    OperationalError("UPDATE", {}, psycopg.errors.SerializationFailure("could not serialize access")),
    OperationalError("UPDATE", {}, psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")),
    OperationalError("SELECT", {}, psycopg.errors.QueryCanceled("canceling statement due to statement timeout")),
]
_BUSY_DATABASE_IDS = ["deadlock", "serialization failure", "lock timeout", "statement timeout"]


def _logged(caplog, activity_id: uuid.UUID) -> list:
    return [r for r in caplog.records if str(getattr(r, "activity_id", None)) == str(activity_id)]


class TestRunningABatch:
    def test_reprocesses_every_old_activity_of_several_users_and_marks_the_migration_executed(
        self, db, tmp_path, storage, isolation
    ):
        ids = _old_activities(db, tmp_path, storage)
        assert not _executed(db)

        remaining = reprocess_job.run_batch(storage, isolation, _state(), None)

        assert remaining is False
        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert _executed(db)

    def test_a_walk_that_ends_requests_the_merge_once(self, db, tmp_path, storage, isolation, merge_requests):
        _old_activities(db, tmp_path, storage, users=1)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert merge_requests == [None]

    def test_a_walk_that_ends_requests_the_file_compression_once(self, db, tmp_path, storage, isolation, monkeypatch):
        compression_requests: list[None] = []
        monkeypatch.setattr(
            migrations_activity_file_compression,
            "request_activity_file_compression",
            lambda: compression_requests.append(None),
        )
        _old_activities(db, tmp_path, storage, users=1)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert compression_requests == [None]

    def test_a_pass_with_work_left_requests_no_merge(self, db, tmp_path, storage, isolation, merge_requests):
        _old_activities(db, tmp_path, storage, users=1)

        assert reprocess_job.run_batch(storage, isolation, _state(), 0) is True

        assert merge_requests == []

    def test_walks_more_than_one_listed_batch(self, db, tmp_path, storage, isolation, monkeypatch):
        monkeypatch.setattr(reprocess_job, "_BATCH_SIZE", 1)
        ids = _old_activities(db, tmp_path, storage)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert all(_reprocessed(db, activity_id) for activity_id in ids)

    def test_a_pass_that_spends_its_budget_stops_part_way_and_the_next_one_finishes(
        self, db, tmp_path, storage, isolation
    ):
        ids = _old_activities(db, tmp_path, storage)

        first = reprocess_job.run_batch(storage, isolation, _state(), 0)

        assert first is True
        assert 0 < sum(_reprocessed(db, activity_id) for activity_id in ids) < len(ids)
        assert not _executed(db)

        results = [reprocess_job.run_batch(storage, isolation, _state(), 0) for _ in range(len(ids))]

        assert results[-1] is False
        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert _executed(db)

    def test_the_summary_counts_the_whole_walk_not_only_its_last_pass(
        self, db, tmp_path, storage, isolation, state, caplog
    ):
        ids = _old_activities(db, tmp_path, storage)

        with caplog.at_level("INFO"):
            while reprocess_job.run_batch(storage, isolation, state, 0):
                pass

        [summary] = [r for r in caplog.records if r.getMessage() == "Activity reprocess finished"]
        assert (summary.reprocessed + summary.skipped, summary.failed) == (len(ids), 0)
        assert summary.reprocessed == len(ids)
        assert list(state.iter_keys(migrations_walk.state_key(reprocess_job.WALK, "total:"))) == [], (
            "the totals are cleared once reported"
        )

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, tmp_path, storage, isolation, state, caplog
    ):
        ids = _old_activities(db, tmp_path, storage)

        with caplog.at_level("INFO"):
            while reprocess_job.run_batch(storage, isolation, state, 0):
                pass

        walk = [r for r in caplog.records if r.getMessage().startswith("Activity reprocess")]
        [started] = [r for r in walk if r.getMessage() == "Activity reprocess started"]
        progress = [r for r in walk if r.getMessage() == "Activity reprocess in progress"]
        [finished] = [r for r in walk if r.getMessage() == "Activity reprocess finished"]
        assert started.due == len(ids)
        # A zero budget settles one activity a pass; the pass after the last one finds none left and finishes.
        assert [r.left for r in progress] == list(range(len(ids) - 1, -1, -1)), "one line per pass, with what is left"
        assert [r.reprocessed + r.skipped for r in progress] == list(range(1, len(ids) + 1)), "the walk's totals so far"
        assert all(r.levelname == "INFO" and r.console is True for r in (started, *progress, finished))

    @pytest.mark.parametrize("trial", range(4))
    def test_a_multisport_group_is_recomputed_whichever_ids_its_legs_have(
        self, db, tmp_path, storage, isolation, trial
    ):
        user = make_user(db)
        groups = [import_fixture(db, user.id, TRIATHLON, tmp_path, storage)[0] for _ in range(2)]
        legs = [
            leg_id
            for parent_id in groups
            for leg_id in db.scalars(
                sa.select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id == parent_id)
            )
        ]
        for activity_id in (*groups, *legs):
            degrade(db, activity_id)
        db.commit()

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert all(_reprocessed(db, activity_id) for activity_id in (*groups, *legs))
        assert _executed(db)

    def test_a_second_full_run_changes_nothing(self, db, tmp_path, storage, isolation):
        ids = _old_activities(db, tmp_path, storage)
        reprocess_job.run_batch(storage, isolation, _state(), None)
        after_first = _snapshot(db, ids)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert _snapshot(db, ids) == after_first
        assert _executed(db)

    def test_an_activity_without_a_file_and_a_strava_activity_are_stamped_and_keep_their_values(
        self, db, tmp_path, storage, isolation
    ):
        user = make_user(db)
        manual = make_activity(db, user.id, start_time=OLD)
        strava = make_activity(db, user.id, start_time=OLD.replace(day=2), strava_activity_id=1234)
        db.commit()
        ids = [manual.id, strava.id]
        before = _values(db, ids)

        reprocess_job.run_batch(storage, isolation, _state(), None)

        assert _values(db, ids) == before
        assert all(_row(db, activity_id).analysis_version == _CURRENT for activity_id in ids)
        assert _executed(db)

    def test_a_corrupted_file_is_stamped_and_logged_and_the_run_goes_on(self, db, tmp_path, storage, isolation, caplog):
        broken, healthy = _old_activities(db, tmp_path, storage, users=1)
        file_id = activity_integration.get_file_ids([broken], db)[broken]
        storage.save(
            file_storage_constants.ACTIVITY_FILE_STORAGE_AREA,
            file_storage.resolve_refs([file_id], db)[file_id].storage_key,
            b"this is not a fit file at all",
        )
        before = _values(db, [broken])

        reprocess_job.run_batch(storage, isolation, _state(), None)

        assert _row(db, broken).analysis_version == _CURRENT
        assert _values(db, [broken]) == before
        assert _logged(caplog, broken)
        assert _reprocessed(db, healthy)
        assert _executed(db)

    @pytest.mark.parametrize(
        "error",
        [RuntimeError("boom"), IntegrityError("INSERT", {}, Exception("duplicate key"))],
        ids=["a bug", "a regroup parent key taken by a concurrent import"],
    )
    def test_an_exception_in_one_activity_is_isolated_logged_and_the_activity_stamped(
        self, db, tmp_path, storage, isolation, monkeypatch, caplog, error
    ):
        bad, *others = sorted(_old_activities(db, tmp_path, storage))
        real = ingestion_migration.reprocess_activity

        def flaky(activity_id, provider, isolation):
            if activity_id == bad:
                raise error
            return real(activity_id, provider, isolation)

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", flaky)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert _row(db, bad).analysis_version == _CURRENT
        assert all(_reprocessed(db, activity_id) for activity_id in others)
        [record] = [r for r in _logged(caplog, bad) if r.levelname == "ERROR"]
        assert record.exc_info is not None
        assert _executed(db)

    def test_a_strava_activity_has_its_old_streams_converted_and_the_summary_counts_it(
        self, db, storage, isolation, caplog
    ):
        user = make_user(db)
        strava = make_activity(db, user.id, start_time=OLD, strava_activity_id=1234)
        db.commit()
        db.add(
            stream_models.ActivityStreams(
                activity_id=strava.id,
                stream_type=stream_constants.STREAM_TYPE_MAP,
                stream_waypoints=[{"time": 0, "lat": 38.7, "lon": -9.1}, {"time": 1, "lat": 38.8, "lon": -9.1}],
            )
        )
        db.commit()

        with caplog.at_level("INFO"):
            reprocess_job.run_batch(storage, isolation, _state(), None)

        db.expire_all()
        assert db.get(stream_models.ActivitySamples, strava.id) is not None
        assert db.scalars(sa.select(stream_models.ActivityStreams.id)).all() == []
        assert (_row(db, strava.id).start_latitude, _row(db, strava.id).start_longitude) == (38.7, -9.1)
        [summary] = [r for r in caplog.records if r.getMessage() == "Activity reprocess finished"]
        assert (summary.converted, summary.failed) == (1, 0)

    def test_a_failed_conversion_is_logged_once_in_the_summary_and_the_walk_still_ends(
        self, db, storage, isolation, monkeypatch, caplog
    ):
        user = make_user(db)
        strava = make_activity(db, user.id, start_time=OLD, strava_activity_id=1234)
        db.commit()

        def broken(_activity_id):
            raise RuntimeError("bad waypoints")

        monkeypatch.setattr(ingestion_migration, "convert_legacy_streams", broken)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        assert _row(db, strava.id).analysis_version == _CURRENT
        assert _executed(db)
        [summary] = [r for r in caplog.records if r.levelname == "ERROR" and getattr(r, "failed", None) == 1]
        assert not hasattr(summary, "activity_id")

    def test_an_activity_is_stamped_whatever_its_outcome_so_the_walk_always_ends(
        self, db, tmp_path, storage, isolation, monkeypatch
    ):
        # A reprocess that reports success without stamping would otherwise be listed again and again.
        activity_id, *_ = sorted(_old_activities(db, tmp_path, storage, users=1))
        monkeypatch.setattr(
            ingestion_migration,
            "reprocess_activity",
            lambda _activity_id, _provider: ingestion_migration.ReprocessOutcome.REPROCESSED,
        )

        reprocess_job.run_batch(storage, isolation, _state(), 0)

        assert _row(db, activity_id).analysis_version == _CURRENT

    @pytest.mark.parametrize(
        "outage",
        [
            platform_providers.StorageBackendUnavailableError("storage is down"),
            core_exceptions.ServiceUnavailableError("busy"),
            OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
            platform_providers.StateBackendUnavailableError("state is down"),
            *_BUSY_DATABASE,
        ],
        ids=["storage", "service", "database", "state", *_BUSY_DATABASE_IDS],
    )
    def test_an_outage_propagates_so_the_attempt_is_retried_and_the_activity_is_not_stamped(
        self, db, tmp_path, storage, isolation, monkeypatch, outage
    ):
        ids = _old_activities(db, tmp_path, storage, users=1)

        def down(*_args):
            raise outage

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", down)

        with pytest.raises(type(outage)):
            reprocess_job.run_batch(storage, isolation, _state(), None)

        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)
        assert not _executed(db)


class TestTellingARetryableErrorFromADefect:
    @pytest.mark.parametrize("error", _BUSY_DATABASE, ids=_BUSY_DATABASE_IDS)
    def test_a_busy_database_is_retried(self, error):
        assert migrations_outages.is_outage(error)

    @pytest.mark.parametrize(
        "error",
        [
            IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate key value")),
            OperationalError("SELECT", {}, psycopg.errors.DivisionByZero("division by zero")),
            RuntimeError("boom"),
            core_exceptions.ProcessingError("unreadable"),
        ],
        ids=["unique violation", "another server error", "a bug", "a domain error"],
    )
    def test_anything_else_is_not(self, error):
        assert not migrations_outages.is_outage(error)


class TestABusyDatabase:
    def test_a_lock_timeout_on_a_row_the_reprocess_replaces_leaves_the_activity_unstamped_for_the_next_pass(
        self, committed_sessions, tmp_path, storage, isolation, monkeypatch
    ):
        with committed_sessions() as db:
            ids = _old_activities(db, tmp_path, storage, users=1)
        locked = min(ids)

        @sa.event.listens_for(core_database.engine, "checkout")
        def short_lock_timeout(dbapi_connection, _record, _proxy):
            with dbapi_connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '200ms'")

        holder = committed_sessions()
        try:
            # The laps the reprocess replaces, not the activity row: the stamp after a failure still gets through.
            holder.execute(
                sa.select(lap_models.ActivityLaps.id)
                .where(lap_models.ActivityLaps.activity_id == locked)
                .with_for_update()
            )
            with pytest.raises(OperationalError) as raised:
                reprocess_job.run_batch(storage, isolation, _state(), None)
        finally:
            holder.rollback()
            holder.close()
            sa.event.remove(core_database.engine, "checkout", short_lock_timeout)
            core_database.engine.dispose()

        assert isinstance(raised.value.orig, psycopg.errors.LockNotAvailable)
        with committed_sessions() as db:
            assert _row(db, locked).analysis_version == 0
            assert not _executed(db)

        assert reprocess_job.run_batch(storage, isolation, _state(), None) is False

        with committed_sessions() as db:
            assert all(_reprocessed(db, activity_id) for activity_id in ids)


def _busy_for(monkeypatch, activity_id: uuid.UUID, error: Exception, failures: int) -> None:
    """Make the reprocess of one activity raise ``error`` on its first ``failures`` attempts."""
    real = ingestion_migration.reprocess_activity
    attempts: list[None] = []

    def flaky(reprocessed_id, provider, isolation):
        if reprocessed_id == activity_id and len(attempts) < failures:
            attempts.append(None)
            raise error
        return real(reprocessed_id, provider, isolation)

    monkeypatch.setattr(ingestion_migration, "reprocess_activity", flaky)


def _busy_counts(state) -> dict[str, bytes | None]:
    return {key: state.get(key) for key in state.iter_keys("endurain:") if "activity_reprocess:retried" in key}


#: Storage refusing one activity's file, while every other file reads.
_STORAGE_REFUSALS = [platform_providers.StorageBackendUnavailableError("access denied", transient=False)]
_STORAGE_REFUSAL_IDS = ["refused"]


class TestAnActivityThatKeepsStoppingThePass:
    @pytest.mark.parametrize(
        "error",
        [core_exceptions.ServiceUnavailableError("busy"), *_BUSY_DATABASE, *_STORAGE_REFUSALS],
        ids=["service", *_BUSY_DATABASE_IDS, *_STORAGE_REFUSAL_IDS],
    )
    def test_four_failures_then_a_success_reprocess_it(
        self, db, tmp_path, storage, isolation, state, monkeypatch, error
    ):
        ids = sorted(_old_activities(db, tmp_path, storage, users=1))
        _busy_for(monkeypatch, ids[0], error, failures=4)

        for _ in range(4):
            with pytest.raises(type(error)):
                reprocess_job.run_batch(storage, isolation, state, None)
            assert _row(db, ids[0]).analysis_version == 0

        assert reprocess_job.run_batch(storage, isolation, state, None) is False

        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert _busy_counts(state) == {}, "the count is dropped once the activity is settled"

    @pytest.mark.parametrize(
        "error",
        [core_exceptions.ServiceUnavailableError("busy"), *_BUSY_DATABASE, *_STORAGE_REFUSALS],
        ids=["service", *_BUSY_DATABASE_IDS, *_STORAGE_REFUSAL_IDS],
    )
    def test_the_fifth_failure_stamps_it_failed_and_the_walk_goes_on(
        self, db, tmp_path, storage, isolation, state, monkeypatch, caplog, error
    ):
        poison, *others = sorted(_old_activities(db, tmp_path, storage, users=1))
        _busy_for(monkeypatch, poison, error, failures=100)
        before = _values(db, [poison])
        for _ in range(4):
            with pytest.raises(type(error)):
                reprocess_job.run_batch(storage, isolation, state, None)

        with caplog.at_level("INFO"):
            assert reprocess_job.run_batch(storage, isolation, state, None) is False

        assert _row(db, poison).analysis_version == _CURRENT
        assert _values(db, [poison]) == before
        assert all(_reprocessed(db, activity_id) for activity_id in others)
        [record] = [r for r in _logged(caplog, poison) if r.levelname == "ERROR"]
        assert record.exc_info is not None and record.exc_info[1] is error
        [summary] = [r for r in caplog.records if r.getMessage() == "Activity reprocess finished"]
        assert summary.failed == 1
        assert _executed(db)
        assert _busy_counts(state) == {}

    def test_storage_out_of_reach_is_retried_and_never_counted(
        self, db, tmp_path, storage, isolation, state, monkeypatch
    ):
        # A store-wide outage stops every pass at its first activity; counting it would settle that one as failed.
        poison, *_others = sorted(_old_activities(db, tmp_path, storage, users=1))
        error = platform_providers.StorageBackendUnavailableError("storage is down")
        _busy_for(monkeypatch, poison, error, failures=migrations_outages.MAX_RETRIED_FAILURES + 1)

        for _ in range(migrations_outages.MAX_RETRIED_FAILURES + 1):
            with pytest.raises(type(error)):
                reprocess_job.run_batch(storage, isolation, state, None)
            assert _row(db, poison).analysis_version == 0
        assert _busy_counts(state) == {}

        assert reprocess_job.run_batch(storage, isolation, state, None) is False
        assert _reprocessed(db, poison)

    def test_the_count_is_kept_in_the_state_provider_the_pass_is_given(
        self, db, tmp_path, storage, isolation, state, monkeypatch
    ):
        poison, *_others = sorted(_old_activities(db, tmp_path, storage, users=1))
        error = core_exceptions.ServiceUnavailableError("busy")
        _busy_for(monkeypatch, poison, error, failures=100)
        for _ in range(4):
            with pytest.raises(type(error)):
                reprocess_job.run_batch(storage, isolation, state, None)
        [count] = _busy_counts(state).values()
        assert count == b"4"

        # Another state store, empty as a replica sees it when the shared one was cleared, starts the count afresh.
        with pytest.raises(type(error)):
            reprocess_job.run_batch(storage, isolation, MemoryState(platform_runtime.get_active_platform().clock), None)
        assert _row(db, poison).analysis_version == 0

        assert reprocess_job.run_batch(storage, isolation, state, None) is False
        assert _row(db, poison).analysis_version == _CURRENT


class _FailsOnce:
    """An isolation provider whose first call fails as a parse that could not run does; the later ones run."""

    def __init__(self, error: Exception, isolation: platform_providers.IsolationProvider) -> None:
        self.error = error
        self.isolation = isolation
        self.failed = False

    def run(self, target, /, *args, timeout, memory_limit=None, cpu_limit=None):
        if not self.failed:
            self.failed = True
            raise self.error
        return self.isolation.run(target, *args, timeout=timeout, memory_limit=memory_limit, cpu_limit=cpu_limit)


class TestAParseThatCouldNotRun:
    @pytest.mark.parametrize(
        "error",
        [
            platform_providers.IsolationCrashedError("the isolated call ended without an answer", signal=9),
            OSError(errno.EAGAIN, "Resource temporarily unavailable"),
            platform_providers.IsolationTimeoutError("the isolated call ran past its timeout of 600 s"),
        ],
        ids=["crashed", "not started", "timed out on a busy host"],
    )
    def test_leaves_the_activity_unstamped_for_the_next_pass(self, db, tmp_path, storage, isolation, state, error):
        ids = _old_activities(db, tmp_path, storage, users=1)
        failing = _FailsOnce(error, isolation)

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            reprocess_job.run_batch(storage, failing, state, None)
        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)

        assert reprocess_job.run_batch(storage, failing, state, None) is False
        assert all(_reprocessed(db, activity_id) for activity_id in ids)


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


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: the request is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    reprocess_job.register_durable_handlers(jobs_registry.registry)


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-reprocess", workers=1, max_pending=2)
    monkeypatch.setattr(reprocess_job, "WALK", dataclasses.replace(reprocess_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _requests(db: Session) -> list[str]:
    return list(
        db.scalars(
            sa.text("SELECT event_id FROM jasil_event_outbox WHERE event_type = :t ORDER BY created_at"),
            {"t": migrations_events.ACTIVITY_REPROCESS_REQUESTED},
        )
    )


class TestRequestingTheReprocessAtStartup:
    def test_with_durable_jobs_the_requests_of_one_hour_queue_one_pass_and_the_next_hour_another(
        self, db, durable_jobs
    ):
        clock = platform_runtime.get_active_platform().clock
        hour = f"{clock.now():%Y%m%d%H}"

        reprocess_job.request_reprocess()
        reprocess_job.request_reprocess()

        assert _requests(db) == [f"activity-reprocess-v{_CURRENT}-{hour}"]

        clock.advance(3600)
        reprocess_job.request_reprocess()

        assert len(_requests(db)) == 2

    def test_with_durable_jobs_it_runs_nothing_itself(self, db, tmp_path, storage, durable_jobs):
        ids = _old_activities(db, tmp_path, storage, users=1)

        reprocess_job.request_reprocess()

        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)
        assert not _executed(db)

    def test_without_durable_jobs_the_run_goes_to_the_pool_and_publishes_nothing(
        self, committed_sessions, tmp_path, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            ids = _old_activities(db, tmp_path, storage, users=1)

        reprocess_job.request_reprocess()
        pool.drain()

        with committed_sessions() as db:
            assert all(_reprocessed(db, activity_id) for activity_id in ids)
            assert _executed(db)
            assert _requests(db) == []

    def test_a_request_while_a_run_is_queued_does_not_queue_another(self, db, storage, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args) or Future())
        reprocess_job.request_reprocess()
        monkeypatch.setattr(
            pool, "submit", lambda *args, **kwargs: (_ for _ in ()).throw(core_local_pool.PoolFullError("full"))
        )

        reprocess_job.request_reprocess()

        assert len(submitted) == 1

    @pytest.mark.parametrize("durable", [True, False])
    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch, durable):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        db.get(migrations_models.Migration, reprocess_job.MIGRATION_ID).executed = True
        db.commit()
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))

        reprocess_job.request_reprocess()

        assert submitted == []
        assert _requests(db) == []


def _restored_after_the_migration(db: Session, tmp_path: Path, storage) -> list[uuid.UUID]:
    """Old activities of an install whose migration is executed: what a profile restore stores after the walk."""
    ids = _old_activities(db, tmp_path, storage, users=1)
    db.get(migrations_models.Migration, reprocess_job.MIGRATION_ID).executed = True
    db.commit()
    return ids


class TestRequestingTheReprocessWhileActivitiesAreBelowTheVersion:
    def test_without_durable_jobs_an_activity_restored_after_the_migration_ran_is_reprocessed(
        self, committed_sessions, tmp_path, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            ids = _restored_after_the_migration(db, tmp_path, storage)

        reprocess_job.request_reprocess()
        pool.drain()

        with committed_sessions() as db:
            assert all(_reprocessed(db, activity_id) for activity_id in ids)
            assert _executed(db)

    def test_with_durable_jobs_an_activity_restored_after_the_migration_ran_is_requested(
        self, db, tmp_path, storage, durable_jobs
    ):
        _restored_after_the_migration(db, tmp_path, storage)

        reprocess_job.request_reprocess()

        assert len(_requests(db)) == 1

    def test_a_pending_migration_with_nothing_below_the_version_is_requested_so_the_walk_marks_it_executed(
        self, committed_sessions, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)

        reprocess_job.request_reprocess()
        pool.drain()

        with committed_sessions() as db:
            assert _executed(db)

    def test_runs_every_hour_under_a_lock_of_its_own_from_the_migrations_module(self):
        [job] = reprocess_job.recurring_jobs()

        assert (job.func, job.minutes) == (reprocess_job.request_reprocess, 60)
        assert job.lock_name not in (None, reprocess_job.LOCK_NAME)
        [module] = [module for module in module_registry.MODULES if module.name == "migrations"]
        assert module.recurring_jobs is reprocess_job.recurring_jobs
        assert job in module_registry.recurring_jobs()

    def test_a_dead_lettered_request_is_followed_by_a_new_one_the_next_hour(self, db, tmp_path, storage, durable_jobs):
        _old_activities(db, tmp_path, storage, users=1)
        clock = platform_runtime.get_active_platform().clock
        [job] = reprocess_job.recurring_jobs()
        core_scheduler.run_locked_job(job.lock_name, job.func)
        # The request dead-letters; a restart within the hour names the same event, which queues nothing new.
        reprocess_job.request_reprocess()
        [first] = _requests(db)

        clock.advance(3600)
        core_scheduler.run_locked_job(job.lock_name, job.func)

        assert _requests(db)[0] == first
        assert len(_requests(db)) == 2


def _event():
    return new_event(migrations_events.ACTIVITY_REPROCESS_REQUESTED, {}, source="test")


@pytest.fixture
def one_activity_per_pass(monkeypatch):
    """A durable pass budget of nothing, so a pass settles one activity."""
    monkeypatch.setattr(core_config.settings, "JOBS_LEASE_SECONDS", 0)
    monkeypatch.setattr(core_config, "PASS_MIN_SECONDS", 0)


class TestTheDurableHandler:
    def test_a_pass_with_work_left_continues_the_same_job_until_the_last_one_ends_it(
        self, db, tmp_path, storage, one_activity_per_pass
    ):
        ids = _old_activities(db, tmp_path, storage, users=1)
        # A continued job runs again with its own event.
        event = _event()

        with pytest.raises(ContinueJob) as continued:
            reprocess_job.handle_reprocess_requested(event)

        assert continued.value.delay_seconds == 0
        assert not _executed(db)
        for _ in range(len(ids)):
            with contextlib.suppress(ContinueJob):
                reprocess_job.handle_reprocess_requested(event)
        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert _executed(db)

    def test_the_job_of_a_later_request_ends_at_once_while_another_walks(
        self, db, tmp_path, storage, one_activity_per_pass
    ):
        ids = _old_activities(db, tmp_path, storage, users=1)
        walking = _event()
        with pytest.raises(ContinueJob):
            reprocess_job.handle_reprocess_requested(walking)

        reprocess_job.handle_reprocess_requested(_event())

        assert [_reprocessed(db, activity_id) for activity_id in ids].count(True) == 1
        for _ in range(len(ids)):
            with contextlib.suppress(ContinueJob):
                reprocess_job.handle_reprocess_requested(walking)
        assert all(_reprocessed(db, activity_id) for activity_id in ids)

    def test_a_walk_whose_job_stopped_is_taken_over_once_its_lease_lapses(
        self, db, tmp_path, storage, one_activity_per_pass
    ):
        ids = _old_activities(db, tmp_path, storage, users=1)
        stopped = _event()
        with pytest.raises(ContinueJob):
            reprocess_job.handle_reprocess_requested(stopped)

        platform_runtime.get_active_platform().clock.advance(migrations_walk.CHAIN_LEASE_SECONDS + 1)
        taking_over = _event()
        with pytest.raises(ContinueJob):
            reprocess_job.handle_reprocess_requested(taking_over)
        reprocess_job.handle_reprocess_requested(stopped)

        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert not _executed(db), "the job that took over marks the migration executed on its next pass"

    def test_a_pass_that_finishes_everything_ends_without_continuing(self, db, tmp_path, storage):
        ids = _old_activities(db, tmp_path, storage, users=1)

        reprocess_job.handle_reprocess_requested(_event())

        assert all(_reprocessed(db, activity_id) for activity_id in ids)
        assert _executed(db)

    @pytest.mark.parametrize(
        "error",
        [core_exceptions.ServiceUnavailableError("busy"), *_BUSY_DATABASE],
        ids=["service", *_BUSY_DATABASE_IDS],
    )
    def test_a_busy_dependency_defers_the_job_with_the_activity_unstamped(
        self, db, tmp_path, storage, monkeypatch, error
    ):
        ids = _old_activities(db, tmp_path, storage, users=1)

        def busy(*_args):
            raise error

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", busy)
        now = platform_runtime.get_active_platform().clock.now()

        with pytest.raises(DeferJob) as deferred:
            reprocess_job.handle_reprocess_requested(_event())

        assert deferred.value.retry_at > now
        assert deferred.value.__cause__ is error
        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)

    @pytest.mark.parametrize(
        "outage",
        [
            platform_providers.StorageBackendUnavailableError("storage is down"),
            OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True),
        ],
        ids=["storage", "database"],
    )
    def test_an_outage_is_left_to_the_runners_own_deferral(self, db, tmp_path, storage, monkeypatch, outage):
        _old_activities(db, tmp_path, storage, users=1)

        def down(*_args):
            raise outage

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", down)

        with pytest.raises(type(outage)):
            reprocess_job.handle_reprocess_requested(_event())

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        reprocess_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_REPROCESS_REQUESTED) == (
            reprocess_job.REPROCESS_SUBSCRIBER_ID,
        )
        assert registry.queue_for(reprocess_job.REPROCESS_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = reprocess_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (reprocess_job.REPROCESS_SUBSCRIBER_ID, None)
        assert net.exempt_reason


class TestThePoolRun:
    def test_a_pass_with_work_left_queues_the_next_one_until_the_walk_ends(
        self, committed_sessions, tmp_path, storage, pool, monkeypatch, one_activity_per_pass
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            ids = _old_activities(db, tmp_path, storage, users=1)
        budgets: list[float | None] = []
        real = reprocess_job.run_batch

        def recorded(provider, isolation, state, time_budget):
            budgets.append(time_budget)
            return real(provider, isolation, state, time_budget)

        monkeypatch.setattr(reprocess_job, "WALK", dataclasses.replace(reprocess_job.WALK, run_batch=recorded))

        reprocess_job.request_reprocess()
        pool.drain()

        assert len(pool.futures) == len(ids) + 1
        assert budgets == [core_config.durable_pass_seconds()] * len(pool.futures)
        with committed_sessions() as db:
            assert all(_reprocessed(db, activity_id) for activity_id in ids)
            assert _executed(db)

    def test_a_shutdown_during_a_pass_queues_no_next_one(self, db, storage, pool, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        passes: list[None] = []

        def pass_then_stop(*_args):
            passes.append(None)
            reprocess_job.shutdown_pool()
            return True

        monkeypatch.setattr(reprocess_job, "WALK", dataclasses.replace(reprocess_job.WALK, run_batch=pass_then_stop))

        reprocess_job.request_reprocess()
        pool.drain()

        assert len(passes) == 1
        assert pool._executor is None

    @pytest.mark.parametrize(
        "error",
        [platform_providers.StorageBackendUnavailableError("down"), *_BUSY_DATABASE],
        ids=["storage", *_BUSY_DATABASE_IDS],
    )
    def test_a_busy_dependency_ends_the_run_with_a_warning_for_the_hourly_request_to_resume(
        self, db, tmp_path, storage, pool, monkeypatch, caplog, error
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        ids = _old_activities(db, tmp_path, storage, users=1)

        def busy(*_args):
            raise error

        monkeypatch.setattr(ingestion_migration, "reprocess_activity", busy)

        reprocess_job.request_reprocess()
        pool.drain()

        assert len(pool.futures) == 1
        assert pool.futures[0].exception() is None
        assert [r.levelname for r in caplog.records if r.name == migrations_walk.logger.name] == ["WARNING"]
        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)


class TestTwoPassesNeverRunAtOnce:
    def test_a_pass_takes_the_migration_lock(self, db, storage):
        lock = _RecordingLock()
        _use_lock(lock)

        reprocess_job.handle_reprocess_requested(_event())

        assert lock.names == [reprocess_job.LOCK_NAME]

    def test_a_durable_pass_defers_its_job_while_another_pass_holds_the_lock(self, db, tmp_path, storage):
        ids = _old_activities(db, tmp_path, storage, users=1)
        _use_lock(_HeldLock())
        now = platform_runtime.get_active_platform().clock.now()

        with pytest.raises(DeferJob) as deferred:
            reprocess_job.handle_reprocess_requested(_event())

        assert deferred.value.retry_at > now
        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)
        assert not _executed(db)

    def test_a_job_that_finds_the_lock_held_keeps_the_walk_and_walks_it_once_the_lock_is_free(
        self, db, tmp_path, storage, one_activity_per_pass
    ):
        # A pass of this job abandoned at the job cap may still hold the lock when the job is delivered again.
        ids = _old_activities(db, tmp_path, storage, users=1)
        walking = _event()
        with pytest.raises(ContinueJob):
            reprocess_job.handle_reprocess_requested(walking)
        free = platform_runtime.get_active_platform().lock
        _use_lock(_HeldLock())

        with pytest.raises(DeferJob):
            reprocess_job.handle_reprocess_requested(walking)

        _use_lock(free)
        reprocess_job.handle_reprocess_requested(_event())
        assert [_reprocessed(db, activity_id) for activity_id in ids].count(True) == 1, "the walk is still held"
        for _ in range(len(ids)):
            with contextlib.suppress(ContinueJob):
                reprocess_job.handle_reprocess_requested(walking)
        assert all(_reprocessed(db, activity_id) for activity_id in ids)

    def test_a_pool_run_takes_the_same_lock_and_does_nothing_while_it_is_held(
        self, db, tmp_path, storage, pool, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        ids = _old_activities(db, tmp_path, storage, users=1)
        _use_lock(_HeldLock())

        reprocess_job.request_reprocess()
        pool.drain()

        assert len(pool.futures) == 1, "a pass that finds the lock held queues no next one"
        assert pool.futures[0].exception() is None
        assert all(_row(db, activity_id).analysis_version == 0 for activity_id in ids)
        assert not _executed(db)


class TestTheWalkStart:
    def test_a_state_out_of_reach_reports_no_start_and_logs_why_at_debug(self, caplog):
        state = MagicMock()
        error = platform_providers.StateBackendUnavailableError("state is down")
        state.get.side_effect = error

        with caplog.at_level("DEBUG", logger=migrations_walk.logger.name):
            assert migrations_walk.is_walk_start(reprocess_job.WALK, state) is False

        [record] = [r for r in caplog.records if r.name == migrations_walk.logger.name]
        assert record.levelname == "DEBUG"
        assert record.exc_info is not None and record.exc_info[1] is error


class TestShutdown:
    def test_stops_the_pool(self, monkeypatch):
        stub = MagicMock()
        monkeypatch.setattr(reprocess_job, "WALK", dataclasses.replace(reprocess_job.WALK, pool=stub))

        reprocess_job.shutdown_pool()

        stub.shutdown.assert_called_once_with()
