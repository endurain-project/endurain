"""The workout types data migration: the walk that corrects the activities stored as a workout for want of a type."""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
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
import core.job_queues as core_job_queues
import core.local_pool as core_local_pool
import migrations.activity_workout_types as types_job
import migrations.events as migrations_events
import migrations.models as migrations_models
import migrations.walk as migrations_walk
import module_registry
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
import modules.activities.activity_calories.subscribers as calories_subscribers
import modules.activities.activity_climbs.crud as climbs_crud
import modules.activities.activity_climbs.models as climb_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.training.training_threshold_detection.subscribers as detection_subscribers
from tests._factories.activities import make_activity
from tests._factories.profile import FaultyStorage
from tests._factories.reprocess import OLD, RUN, TRIATHLON, import_fixture
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool
from tests.activities.activity_file_import import fit_files

_TYPE = activity_constants.ActivityType
_WORKOUT = _TYPE.WORKOUT.stored
_T0 = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
_ENUM, _UINT32 = 0x00, 0x86


def _fit(sport: int, sub_sport: int, *, climbs: int = 0) -> bytes:
    """A FIT session of ten minutes with a heart rate and a number of V5 climbs."""
    start = int((_T0 - fit_files._FIT_EPOCH).total_seconds())
    splits = [
        fit_files.raw_message(
            312,
            [
                (0, _ENUM, 9),
                (2, _UINT32, 30_000),
                (9, _UINT32, start + 60 * index),
                (69, _ENUM, 8),
                (70, _UINT32, 6),
                (71, _ENUM, 3),
            ],
            local_type=1,
        )
        for index in range(climbs)
    ]
    records = [
        fit_files.message("record", 2, timestamp=_T0 + timedelta(seconds=second), heart_rate=120)
        for second in range(0, 600, 10)
    ]
    session = fit_files.message(
        "session",
        3,
        timestamp=_T0 + timedelta(minutes=10),
        start_time=_T0,
        total_elapsed_time=600,
        total_timer_time=600,
        sport=sport,
        sub_sport=sub_sport,
    )
    return fit_files.fit_file(*splits, *records, session)


_BOULDERING = _fit(31, 69, climbs=2)
_MOUNTAINEERING = _fit(16, 0)
_UNKNOWN_SPORT = _fit(63, 0)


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
    """Return a function that imports a file and leaves its activities as workouts without climbs."""

    def store(db: Session, source: Path | bytes) -> uuid.UUID:
        if isinstance(source, bytes):
            path = tmp_path / f"{uuid.uuid4().hex}.fit"
            path.write_bytes(source)
        else:
            path = source
        user = make_user(db)
        db.commit()
        [activity_id] = import_fixture(db, user.id, path, tmp_path, storage)
        _set(db, activity_id, activity_type=_WORKOUT)
        db.execute(sa.delete(climb_models.ActivityClimbs).where(climb_models.ActivityClimbs.activity_id == activity_id))
        migration = db.get(migrations_models.Migration, types_job.MIGRATION_ID)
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


def _types(db: Session, *activity_ids: uuid.UUID) -> list[_TYPE]:
    return [_TYPE.from_stored(_columns(db, activity_id)["activity_type"]) for activity_id in activity_ids]


def _grades(db: Session, activity_id: uuid.UUID) -> list[str | None]:
    return [climb.grade for climb in climbs_crud.get_activity_climbs(activity_id, db)]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, types_job.MIGRATION_ID).executed


def _finished(caplog) -> tuple[int, int, int]:
    """Return the corrected, skipped and failed counts the walk reported at its end."""
    [record] = [r for r in caplog.records if r.getMessage() == "Workout type correction finished"]
    return record.corrected, record.skipped, record.failed


@pytest.fixture
def durable_jobs(monkeypatch) -> None:
    """Run the test on the durable profile: an event is staged in the outbox for a worker."""
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    settings = jasil_settings.get_settings()
    jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
    calories_subscribers.register_durable_handlers(jobs_registry.registry)
    detection_subscribers.register_durable_handlers(jobs_registry.registry)


class TestRunningABatch:
    def test_gives_each_climbing_activity_its_type_and_climbs_and_marks_the_migration_executed(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        bouldering = stored_before(db, _BOULDERING)
        mountaineering = stored_before(db, _MOUNTAINEERING)
        version = _columns(db, bouldering)["version"]

        with caplog.at_level("INFO"):
            assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, bouldering, mountaineering) == [_TYPE.BOULDERING, _TYPE.MOUNTAINEERING]
        assert (_grades(db, bouldering), _grades(db, mountaineering)) == (["V5", "V5"], [])
        after = _columns(db, bouldering)
        assert after["version"] == version + 1, "an open edit of the old type is refused"
        assert after["updated_at"] > OLD, "a syncing client reads it again"
        assert _executed(db)
        assert _finished(caplog) == (2, 0, 0)

    @pytest.mark.parametrize(
        ("sport", "sub_sport", "expected"),
        [
            (12, 0, _TYPE.NORDIC_SKI),
            (12, 42, _TYPE.NORDIC_SKI),
            (14, 0, _TYPE.SNOWBOARD),
            (21, 0, _TYPE.EBIKE_RIDE),
            (33, 0, _TYPE.ICE_SKATE),
            (44, 0, _TYPE.KITESURF),
            (64, 97, _TYPE.TABLE_TENNIS),
        ],
    )
    def test_gives_an_activity_whose_sport_had_no_name_its_type(
        self, db, storage, isolation, state, stored_before, sport, sub_sport, expected
    ):
        """Regression for #1000 and #1002."""
        activity_id = stored_before(db, _fit(sport, sub_sport))

        assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, activity_id) == [expected]

    def test_what_the_owner_wrote_stays(self, db, storage, isolation, state, stored_before):
        activity_id = stored_before(db, _BOULDERING)
        _set(db, activity_id, name="Project night", description="So close", visibility=2)

        types_job.run_batch(storage, isolation, state, None)

        after = _columns(db, activity_id)
        assert (after["name"], after["description"], after["visibility"]) == ("Project night", "So close", 2)
        assert _types(db, activity_id) == [_TYPE.BOULDERING]

    def test_a_file_of_another_sport_leaves_the_workout_and_is_read_once(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        unknown = stored_before(db, _UNKNOWN_SPORT)
        run = stored_before(db, RUN)
        before = [_columns(db, unknown), _columns(db, run)]
        parsed_files.clear()

        with caplog.at_level("INFO"):
            results = [types_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert results == [True, True, False]
        assert len(parsed_files) == 2
        assert [_columns(db, unknown), _columns(db, run)] == before
        assert _finished(caplog) == (0, 2, 0)

    def test_an_activity_of_another_type_or_without_a_file_is_not_read(
        self, db, storage, isolation, state, stored_before, parsed_files, caplog
    ):
        hike = stored_before(db, _MOUNTAINEERING)
        _set(db, hike, activity_type=_TYPE.HIKE.stored)
        without_file = make_activity(db, make_user(db).id, activity_type=_TYPE.WORKOUT).id
        db.commit()
        parsed_files.clear()

        with caplog.at_level("INFO"):
            assert types_job.run_batch(storage, isolation, state, None) is False

        assert parsed_files == []
        assert _types(db, hike, without_file) == [_TYPE.HIKE, _TYPE.WORKOUT]
        assert _finished(caplog) == (0, 0, 0)

    def test_an_activity_its_owner_retypes_while_its_file_is_parsed_keeps_that_type(
        self, db, storage, isolation, state, stored_before, monkeypatch, caplog
    ):
        activity_id = stored_before(db, _BOULDERING)
        real = pipeline_service.parse_file

        def parse_while_the_owner_edits(*args, **kwargs):
            parsed = real(*args, **kwargs)
            with core_database.SessionLocal() as other_session:
                _set(other_session, activity_id, activity_type=_TYPE.HIKE.stored)
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_while_the_owner_edits)

        with caplog.at_level("INFO"):
            assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, activity_id) == [_TYPE.HIKE]
        assert _grades(db, activity_id) == []
        assert _finished(caplog) == (0, 1, 0)

    def test_an_activity_that_takes_another_file_while_the_old_one_is_parsed_is_not_written(
        self, db, storage, isolation, state, stored_before, monkeypatch, caplog
    ):
        activity_id = stored_before(db, _BOULDERING)
        owner_id = _columns(db, activity_id)["user_id"]
        real = pipeline_service.parse_file

        def parse_while_the_file_changes(*args, **kwargs):
            parsed = real(*args, **kwargs)
            staged = file_storage.stage_file(owner_id, "9" * 64, ".fit", b"better", storage)
            with core_database.SessionLocal() as other_session:
                _set(other_session, activity_id, file_id=staged.ref.file_id)
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_while_the_file_changes)

        with caplog.at_level("INFO"):
            assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, activity_id) == [_TYPE.WORKOUT]
        assert _finished(caplog) == (0, 1, 0)

    def test_a_leg_stored_as_a_workout_is_corrected_from_the_file_of_its_multisport_activity(
        self, db, storage, isolation, state, tmp_path, monkeypatch
    ):
        user = make_user(db)
        db.commit()
        [parent] = import_fixture(db, user.id, TRIATHLON, tmp_path, storage)
        activity = activity_models.Activity
        legs = list(
            db.scalars(
                sa.select(activity.id).where(activity.parent_activity_id == parent).order_by(activity.start_time)
            )
        )
        others = _types(db, *legs[1:])
        _set(db, legs[0], activity_type=_WORKOUT)
        db.get(migrations_models.Migration, types_job.MIGRATION_ID).executed = False
        db.commit()
        real = pipeline_service.parse_file

        def parse_a_climbing_first_leg(*args, **kwargs):
            parsed = real(*args, **kwargs)
            parsed.activities[0].activity.activity_type = _TYPE.ROCK_CLIMBING
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_a_climbing_first_leg)

        assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, parent, *legs) == [_TYPE.MULTISPORT, _TYPE.ROCK_CLIMBING, *others]

    @pytest.mark.parametrize("lost", [True, False], ids=["gone from storage", "unreadable"])
    def test_a_file_that_cannot_be_read_is_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, stored_before, caplog, lost
    ):
        failing, other = sorted(stored_before(db, _BOULDERING) for _ in range(2))
        ref = file_storage.get_activity_file_ref(failing, db)
        assert ref is not None
        if lost:
            storage.delete(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, ref.storage_key)
        else:
            storage.save(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, ref.storage_key, b"not a fit file at all")

        with caplog.at_level("INFO"):
            assert types_job.run_batch(storage, isolation, state, None) is False

        assert _types(db, failing, other) == [_TYPE.WORKOUT, _TYPE.BOULDERING]
        assert _executed(db)
        assert _finished(caplog) == (1, 0, 1)

    def test_storage_out_of_reach_stops_the_pass_and_the_next_one_corrects_the_activity(
        self, db, storage, isolation, state, stored_before
    ):
        activity_id = stored_before(db, _BOULDERING)
        down = FaultyStorage(
            storage, faults={"get": platform_providers.StorageBackendUnavailableError("storage is down")}
        )

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            types_job.run_batch(down, isolation, state, None)

        assert (_types(db, activity_id), _executed(db)) == ([_TYPE.WORKOUT], False)
        assert types_job.run_batch(storage, isolation, state, None) is False
        assert _types(db, activity_id) == [_TYPE.BOULDERING]

    def test_the_operator_sees_the_walk_start_progress_and_finish_on_the_console(
        self, db, storage, isolation, state, stored_before, caplog
    ):
        for _ in range(2):
            stored_before(db, _UNKNOWN_SPORT)

        with caplog.at_level("INFO"):
            results = [types_job.run_batch(storage, isolation, state, 0) for _ in range(3)]

        assert results == [True, True, False]
        walk = [r for r in caplog.records if r.getMessage().startswith("Workout type correction")]
        [started] = [r for r in walk if r.getMessage() == "Workout type correction started"]
        progress = [r for r in walk if r.getMessage() == "Workout type correction in progress"]
        assert started.activities == 2
        assert [r.left for r in progress] == [1, 0], "one line per pass, with what is left"
        assert all(r.console is True for r in walk)
        assert list(state.iter_keys(migrations_walk.state_key(types_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_a_corrected_activity_publishes_the_events_an_edit_of_its_type_does(
        self, db, storage, isolation, state, stored_before, durable_jobs
    ):
        activity_id = stored_before(db, _BOULDERING)

        types_job.run_batch(storage, isolation, state, None)

        events = db.execute(
            sa.text(
                "SELECT event_type, source FROM jasil_event_outbox "
                "WHERE payload ->> 'activity_id' = :id AND source = 'migration:activity_workout_types'"
            ),
            {"id": str(activity_id)},
        ).all()
        assert sorted(event.event_type for event in events) == sorted(
            [activity_events.ACTIVITY_SPORT_CHANGED, activity_events.ACTIVITY_UPDATED]
        )


@pytest.fixture
def pool(monkeypatch):
    recorded = DrainedPool("test-workout-types", workers=1, max_pending=2)
    monkeypatch.setattr(types_job, "WALK", dataclasses.replace(types_job.WALK, pool=recorded))
    yield recorded
    recorded.shutdown(wait=True)


def _module() -> module_registry.RuntimeModule:
    [module] = [module for module in module_registry.MODULES if module.name == "migrations_activity_workout_types"]
    return module


class TestRequestingTheWalk:
    def test_without_durable_jobs_a_request_corrects_the_types_on_the_pool(
        self, committed_sessions, pool, stored_before, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)
        with committed_sessions() as db:
            activity_id = stored_before(db, _BOULDERING)

        types_job.request_activity_workout_types()
        pool.drain()

        with committed_sessions() as db:
            assert _types(db, activity_id) == [_TYPE.BOULDERING]
            assert _executed(db)

    def test_once_the_migration_is_executed_it_does_nothing(self, db, pool, monkeypatch):
        submitted: list[object] = []
        monkeypatch.setattr(pool, "submit", lambda *args, **kwargs: submitted.append(args))
        assert _executed(db)

        types_job.request_activity_workout_types()

        assert submitted == []

    def test_runs_at_startup_and_every_hour_under_a_lock_of_its_own(self):
        [job] = types_job.recurring_jobs()

        assert (job.func, job.minutes) == (types_job.request_activity_workout_types, 60)
        assert job.lock_name not in (None, types_job.LOCK_NAME)
        assert job in module_registry.recurring_jobs()
        tasks = {task.name: task for task in module_registry.startup_tasks()}
        task = tasks["request_activity_workout_types"]
        assert (task.func, task.lock_name) == (types_job.request_activity_workout_types, None)


class TestTheDurableHandler:
    def test_the_job_of_a_request_corrects_the_types(self, db, stored_before):
        activity_id = stored_before(db, _BOULDERING)

        types_job.handle_activity_workout_types_requested(
            new_event(migrations_events.ACTIVITY_WORKOUT_TYPES_REQUESTED, {}, source="test")
        )

        assert _types(db, activity_id) == [_TYPE.BOULDERING]
        assert _executed(db)

    def test_is_registered_on_the_enrichment_queue_with_an_exempt_net(self):
        registry = jobs_registry.JobHandlerRegistry()

        types_job.register_durable_handlers(registry)

        assert registry.subscribers_for(migrations_events.ACTIVITY_WORKOUT_TYPES_REQUESTED) == (
            types_job.TYPES_SUBSCRIBER_ID,
        )
        assert registry.queue_for(types_job.TYPES_SUBSCRIBER_ID) == core_job_queues.ENRICHMENT
        [net] = types_job.DURABLE_SUBSCRIBER_NETS
        assert (net.subscriber_id, net.backfill) == (types_job.TYPES_SUBSCRIBER_ID, None)
        assert net.exempt_reason
        assert (_module().register_durable, _module().nets) == (
            types_job.register_durable_handlers,
            types_job.DURABLE_SUBSCRIBER_NETS,
        )

    def test_shutdown_stops_the_walks_pool(self, monkeypatch):
        pool = core_local_pool.BoundedPool("test-workout-types", workers=1, max_pending=2)
        monkeypatch.setattr(types_job, "WALK", dataclasses.replace(types_job.WALK, pool=pool))

        _module().shutdown()

        assert pool.submit_if_running(lambda: None) is None
