"""The heatmap track backfill: the job that builds the tracks of the samples stored without one."""

import uuid

import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import migrations.activity_heatmap_tracks as heatmap_job
import migrations.models as migrations_models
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
    """Set the backfill pending, as on a database that held samples a v0.22 beta stored."""
    db.get(migrations_models.Migration, heatmap_job.MIGRATION_ID).executed = False
    db.commit()


def _stored_without_track(db: Session, user_id: uuid.UUID, latitude: float = 45.0) -> uuid.UUID:
    """Store an activity whose samples have positions and no heatmap track, as a v0.22 beta stored them.

    Returns:
        The activity id.
    """
    activity = make_activity(db, user_id)
    streams_crud.create_activity_samples(
        activity.id,
        streams_contracts.ParsedSamples(
            offsets_ms=[0, 1000, 2000], latitude=[latitude, latitude + 0.001, latitude + 0.002], longitude=[7.0] * 3
        ),
        db,
    )
    db.commit()
    return activity.id


def _activities(db: Session, count: int = 2) -> list[uuid.UUID]:
    user_id = make_user(db).id
    return sorted(_stored_without_track(db, user_id, latitude=45.0 + index) for index in range(count))


def _tracks(db: Session, activity_ids: list[uuid.UUID]) -> list[bool]:
    db.expire_all()
    track = streams_models.ActivityHeatmapTrack
    stored = set(db.scalars(sa.select(track.activity_id).where(track.activity_id.in_(activity_ids))))
    return [activity_id in stored for activity_id in activity_ids]


def _executed(db: Session) -> bool:
    db.expire_all()
    return db.get(migrations_models.Migration, heatmap_job.MIGRATION_ID).executed


class TestRunningABatch:
    def test_builds_every_missing_track_and_marks_the_migration_executed(self, db, storage, isolation, state):
        activity_ids = _activities(db)

        assert heatmap_job.run_batch(storage, isolation, state, None) is False

        assert _tracks(db, activity_ids) == [True, True]
        assert _executed(db)

    def test_walks_more_than_one_listed_batch(self, db, storage, isolation, state, monkeypatch):
        monkeypatch.setattr(heatmap_job, "_BATCH_SIZE", 1)
        activity_ids = _activities(db, 3)

        assert heatmap_job.run_batch(storage, isolation, state, None) is False

        assert _tracks(db, activity_ids) == [True, True, True]

    def test_a_pass_that_spends_its_budget_visits_one_activity_and_the_next_resumes_after_it(
        self, db, storage, isolation, state
    ):
        activity_ids = _activities(db)

        assert heatmap_job.run_batch(storage, isolation, state, 0) is True
        assert _tracks(db, activity_ids) == [True, False]
        assert not _executed(db)

        assert heatmap_job.run_batch(storage, isolation, state, 0) is True
        assert heatmap_job.run_batch(storage, isolation, state, 0) is False

        assert _tracks(db, activity_ids) == [True, True]
        assert _executed(db)
        assert list(state.iter_keys(migrations_walk.state_key(heatmap_job.WALK, ""))) == [], (
            "the position and totals are cleared once reported"
        )

    def test_samples_that_already_have_a_track_and_samples_without_positions_are_not_visited(
        self, db, storage, isolation, state, monkeypatch
    ):
        user_id = make_user(db).id
        with_track = make_activity(db, user_id)
        make_samples(db, with_track, [0, 1000], latitude=[45.0, 45.001], longitude=[7.0, 7.0])
        without_gps = make_activity(db, user_id)
        make_samples(db, without_gps, [0, 1000], heart_rate=[100.0, 101.0])
        db.commit()
        visited: list[uuid.UUID] = []
        real = streams_migration.store_missing_heatmap_track
        monkeypatch.setattr(streams_migration, "store_missing_heatmap_track", lambda a: visited.append(a) or real(a))

        assert heatmap_job.run_batch(storage, isolation, state, None) is False

        assert visited == []
        assert _tracks(db, [without_gps.id]) == [False]

    def test_an_activity_whose_track_fails_is_logged_and_counted_and_the_walk_goes_on(
        self, db, storage, isolation, state, monkeypatch, caplog
    ):
        failing, other = _activities(db)
        real = streams_migration.store_missing_heatmap_track

        def flaky(activity_id):
            if activity_id == failing:
                raise ValueError("unexpected")
            return real(activity_id)

        monkeypatch.setattr(streams_migration, "store_missing_heatmap_track", flaky)

        with caplog.at_level("INFO"):
            assert heatmap_job.run_batch(storage, isolation, state, None) is False

        assert _tracks(db, [failing, other]) == [False, True]
        [finished] = [r for r in caplog.records if r.getMessage() == "Heatmap track backfill finished"]
        assert (finished.stored, finished.failed) == (1, 1)

    def test_a_track_stored_meanwhile_by_another_writer_is_left_alone(self, db, storage, isolation, state):
        [activity_id] = _activities(db, 1)
        assert streams_migration.store_missing_heatmap_track(activity_id) is True

        assert streams_migration.store_missing_heatmap_track(activity_id) is False

    def test_samples_deleted_meanwhile_leave_nothing_to_build(self, db):
        [activity_id] = _activities(db, 1)
        db.execute(
            sa.delete(streams_models.ActivitySamples).where(streams_models.ActivitySamples.activity_id == activity_id)
        )
        db.commit()

        assert streams_migration.store_missing_heatmap_track(activity_id) is False


class TestRequesting:
    def test_the_backfill_is_due_while_it_is_not_executed(self, db):
        assert heatmap_job._is_due() is True

        db.get(migrations_models.Migration, heatmap_job.MIGRATION_ID).executed = True
        db.commit()

        assert heatmap_job._is_due() is False

    def test_what_is_left_counts_the_samples_without_a_track(self, db, state):
        _activities(db)

        assert heatmap_job.WALK.remaining(state) >= 2

    def test_the_request_is_a_startup_task(self):
        tasks = {task.name: task for task in module_registry.startup_tasks()}

        assert tasks["request_activity_heatmap_tracks"].func is heatmap_job.request_heatmap_tracks
