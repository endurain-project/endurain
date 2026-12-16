"""Concurrent writers of ingestion jobs, activity locations and the shared locks, against real PostgreSQL.

Each of these is a race between processes (API replicas, workers, the stale-job reaper) that needs separate
connections, real row locks and a database-enforced unique index.
"""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from jasil.backends.lock_pg import PgAdvisoryLock
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_thumbnail.constants as thumbnail_constants
import modules.activities.activity_thumbnail.service as thumbnail_service
from tests._factories.activities import make_activity, make_samples
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests._helpers.stand_ins import TileServer

_LEASE = timedelta(seconds=300)
_ROUTE = [(38.70, -9.10), (38.72, -9.14)]
_ACTIVITY_ID_1 = uuid.UUID("00000000-0000-4000-8000-0000000000c1")
_ACTIVITY_ID_2 = uuid.UUID("00000000-0000-4000-8000-0000000000c2")
_PRIVACY_FLAGS = (
    "hide_start_time",
    "hide_location",
    "hide_map",
    "hide_hr",
    "hide_power",
    "hide_cadence",
    "hide_elevation",
    "hide_speed",
    "hide_pace",
    "hide_laps",
    "hide_workout_sets_steps",
    "hide_gear",
)


@pytest.fixture
def factory(committed_sessions):
    """The application's session factory with real commits."""
    return committed_sessions


@pytest.fixture
def user(factory) -> uuid.UUID:
    """A committed user, the owner of every job."""
    with factory() as db:
        user_id = make_user(db).id
        db.commit()
    return user_id


def _add_job(
    factory, user, kind=ingestion_constants.IngestionJobKind.UPLOAD, *, idle_hours: int = 0, **extra
) -> uuid.UUID:
    job_id = uuid.uuid4()
    with factory() as db:
        ingestion_crud.create_ingestion_job(
            job_id, user, kind, db, filename="ride.gpx", staged_key=str(job_id), **extra
        )
        db.commit()
    if idle_hours:
        with factory() as db:
            db.execute(
                text(
                    "UPDATE activity_ingestion_jobs SET updated_at = now() - make_interval(hours => :h) WHERE id = :i"
                ),
                {"h": idle_hours, "i": job_id},
            )
            db.commit()
    return job_id


def _claim(factory, job_id: uuid.UUID) -> uuid.UUID:
    """Claim a job as a worker does before it runs it, and return the claim token."""
    with factory() as db:
        claim_token = ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
        db.commit()
    assert claim_token is not None
    return claim_token


def _state(factory, job_id: uuid.UUID) -> tuple[str, str | None]:
    """Read a job through a fresh session: ``(status, error_code)``."""
    with factory() as db:
        row = db.get(ingestion_models.ActivityIngestionJob, job_id)
        db.refresh(row)
        return row.status, row.error_code


class TestTerminalJobsAreFinal:
    def test_a_late_failure_does_not_overwrite_a_completed_job(self, factory, user):
        """A close by a caller that holds no claim (a dead-letter handler) after the worker completed the job."""
        job_id = _add_job(factory, user)
        claim_token = _claim(factory, job_id)
        with factory() as db:
            ingestion_crud.mark_completed(job_id, [_ACTIVITY_ID_1], db, claim_token=claim_token)
            db.commit()

        with factory() as db:
            ingestion_crud.mark_failed(job_id, ingestion_constants.IngestionJobErrorCode.NO_ACTIVITIES_FOUND, db)
            db.commit()

        assert _state(factory, job_id) == ("completed", None)

    def test_two_writers_of_one_job_serialize_on_the_row_lock(self, factory, user):
        job_id = _add_job(factory, user)
        claim_token = _claim(factory, job_id)
        first = factory()
        # Holds the row lock, uncommitted.
        ingestion_crud.mark_completed(job_id, [_ACTIVITY_ID_1], first, claim_token=claim_token)
        second_done = threading.Event()

        def second_writer() -> None:
            with factory() as db:
                ingestion_crud.mark_failed(job_id, ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED, db)
                db.commit()
            second_done.set()

        thread = threading.Thread(target=second_writer)
        thread.start()
        try:
            assert not second_done.wait(0.7), "the second writer must wait for the first"
        finally:
            first.commit()
            first.close()
            thread.join(timeout=10)

        assert second_done.is_set()
        assert _state(factory, job_id) == ("completed", None)


class TestStaleJobReaper:
    def test_it_fails_idle_jobs_and_returns_their_staged_keys(self, factory, user):
        idle = _add_job(factory, user, idle_hours=48)
        with factory() as db:
            failed = ingestion_crud.fail_jobs_idle_since(
                datetime.now(UTC) - timedelta(hours=24),
                ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
                100,
                db,
            )
            db.commit()

        assert failed == [(idle, str(idle))]
        assert _state(factory, idle) == ("failed", "processing_failed")

    def test_it_skips_a_row_a_worker_is_writing_without_blocking(self, factory, user):
        busy = _add_job(factory, user, idle_hours=48)
        idle = _add_job(factory, user, idle_hours=48)
        with factory() as db:
            # The claim refreshes ``updated_at``; it is set back so the reaper still finds the row idle.
            claim_token = ingestion_crud.mark_processing(busy, db, lease=_LEASE)
            db.execute(
                text("UPDATE activity_ingestion_jobs SET updated_at = now() - interval '48 hours' WHERE id = :i"),
                {"i": busy},
            )
            db.commit()
        assert claim_token is not None
        worker = factory()
        # The worker's uncommitted outcome.
        ingestion_crud.mark_completed(busy, [_ACTIVITY_ID_2], worker, claim_token=claim_token)
        result: dict = {}

        def reap() -> None:
            with factory() as db:
                result["failed"] = ingestion_crud.fail_jobs_idle_since(
                    datetime.now(UTC) - timedelta(hours=24),
                    ingestion_constants.IngestionJobErrorCode.PROCESSING_FAILED,
                    100,
                    db,
                )
                db.commit()

        thread = threading.Thread(target=reap)
        thread.start()
        try:
            thread.join(timeout=5)
            assert not thread.is_alive(), "the reaper must not wait on a locked row"
        finally:
            # Release the row even when the assertion fails, or the blocked reaper
            # (and the schema teardown behind it) would hang the run.
            worker.commit()
            worker.close()
            thread.join(timeout=10)

        assert {job_id for job_id, _key in result["failed"]} == {idle}
        assert _state(factory, busy) == ("completed", None)
        assert _state(factory, idle)[0] == "failed"


class TestClaiming:
    def test_exactly_one_of_many_concurrent_claimers_owns_the_job(self, factory, user):
        job_id = _add_job(factory, user)
        barrier = threading.Barrier(6)
        outcomes: list[uuid.UUID | None] = []

        def claim() -> None:
            barrier.wait()
            with factory() as db:
                outcomes.append(ingestion_crud.mark_processing(job_id, db, lease=_LEASE))
                db.commit()

        threads = [threading.Thread(target=claim) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert len([outcome for outcome in outcomes if outcome is not None]) == 1
        assert _state(factory, job_id)[0] == "processing"

    def test_a_claim_expires_against_the_database_clock_not_the_callers(self, factory, user):
        """The lease age is read from the row's own timestamps, so a replica's clock cannot revive a claim."""
        job_id = _add_job(factory, user)
        with factory() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is not None
            db.commit()
        with factory() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None

        with factory() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET updated_at = now() - interval '10 minutes' WHERE id = :id"),
                {"id": job_id},
            )
            db.commit()
        with factory() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is not None
            db.commit()
        with factory() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None

    def test_a_second_active_bulk_import_for_one_user_is_refused_by_the_database(self, factory, user):
        kind = ingestion_constants.IngestionJobKind.BULK_IMPORT
        _add_job(factory, user, kind, import_source="strava", files_total=1)

        with pytest.raises(IntegrityError):
            _add_job(factory, user, kind, import_source="strava", files_total=1)


def _add_activity_without_location(factory, user) -> uuid.UUID:
    core = activity_contracts.ActivityCore(
        user_id=user,
        name="Ride",
        distance=1000,
        activity_type=1,
        start_time="2026-07-28T09:00:00",
        end_time="2026-07-28T10:00:00",
        total_elapsed_time=3600.0,
        total_timer_time=3540.0,
        **{flag: False for flag in _PRIVACY_FLAGS},
    )
    with factory() as db:
        created = activity_crud.create_activity(core, db)
        db.commit()
        return created.id


def test_the_first_location_write_wins_and_a_later_one_does_not_overwrite_it(factory, user):
    """Two replicas geocoding the same activity, or a user editing it in between."""
    activity_id = _add_activity_without_location(factory, user)

    with factory() as first, factory() as second:
        wrote_first = activity_crud.update_activity_location(activity_id, "Lisbon", None, "Portugal", first)
        first.commit()
        wrote_second = activity_crud.update_activity_location(activity_id, "Porto", None, "Portugal", second)
        second.commit()

    with factory() as db:
        city = db.scalar(select(activity_models.Activity.city).where(activity_models.Activity.id == activity_id))
    assert (wrote_first, wrote_second, city) == (True, False, "Lisbon")


class TestRegenerationLock:
    @pytest.fixture
    def lock(self, factory):
        return PgAdvisoryLock(factory.kw["bind"])

    @staticmethod
    def _hold(lock, name: str) -> tuple[threading.Event, threading.Thread]:
        """Hold ``name`` on its own connection until the returned event is set."""
        held, release = threading.Event(), threading.Event()

        def holder() -> None:
            with lock.try_acquire(name):
                held.set()
                release.wait(20)

        thread = threading.Thread(target=holder)
        thread.start()
        assert held.wait(5)
        return release, thread

    def test_regeneration_refuses_while_another_holder_has_the_backfill_lock(
        self, factory, lock, _publish_local_platform
    ):
        platform = _publish_local_platform
        release, thread = self._hold(lock, "thumbnail_backfill")
        try:
            with factory() as db, pytest.raises(core_exceptions.ConflictError):
                thumbnail_service.delete_and_regenerate_all_activity_thumbnails(
                    platform.storage, lock, platform.clock, db
                )
        finally:
            release.set()
            thread.join(timeout=10)

    def test_regeneration_runs_once_the_lock_is_free(self, factory, lock, _publish_local_platform):
        platform = _publish_local_platform
        with factory() as db:
            thumbnail_service.delete_and_regenerate_all_activity_thumbnails(platform.storage, lock, platform.clock, db)

    @pytest.fixture
    def routed_activity(self, factory, user, monkeypatch) -> Iterator[uuid.UUID]:
        """A committed activity with a GPS track and no thumbnail, and a loopback tile server to render it from."""
        server = TileServer()
        server.start()
        monkeypatch.setattr(core_config.settings, "SSRF_ALLOWED_HOSTS", ["127.0.0.0/8"])
        with factory() as db:
            edit_server_settings(db, tileserver_url=server.url())
            activity = make_activity(db, user)
            make_samples(
                db, activity, [0, 1000], latitude=[lat for lat, _ in _ROUTE], longitude=[lon for _, lon in _ROUTE]
            )
            db.commit()
        yield activity.id
        server.stop()

    @staticmethod
    def _thumbnail_key(factory, activity_id: uuid.UUID) -> str | None:
        with factory() as db:
            return db.scalar(
                select(activity_models.Activity.map_thumbnail_path).where(activity_models.Activity.id == activity_id)
            )

    def test_the_backfill_pass_skips_quietly_while_another_holder_has_the_lock(
        self, factory, lock, _publish_local_platform, routed_activity
    ):
        platform = _publish_local_platform
        release, thread = self._hold(lock, thumbnail_service.BACKFILL_LOCK_NAME)
        try:
            with factory() as db:
                thumbnail_service.generate_missing_activity_thumbnails(platform.storage, lock, platform.clock, db)
        finally:
            release.set()
            thread.join(timeout=10)

        assert self._thumbnail_key(factory, routed_activity) is None
        assert list(platform.storage.list_keys(thumbnail_constants.THUMBNAIL_STORAGE_AREA, "")) == []

    def test_the_backfill_pass_runs_once_the_lock_is_free(
        self, factory, lock, _publish_local_platform, routed_activity
    ):
        platform = _publish_local_platform

        with factory() as db:
            thumbnail_service.generate_missing_activity_thumbnails(platform.storage, lock, platform.clock, db)

        key = self._thumbnail_key(factory, routed_activity)
        assert key == f"{routed_activity}.webp"
        assert list(platform.storage.list_keys(thumbnail_constants.THUMBNAIL_STORAGE_AREA, "")) == [key]
