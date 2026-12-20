"""Deferred refreshes are released by ``SELECT ... FOR UPDATE SKIP LOCKED`` against real PostgreSQL.

Every replica's scheduler releases the refreshes whose rate limit has cleared. Two of them running together must not
release a job twice (or wait on each other), the due test reads the database clock, and a released job is claimed
once like any other and recovered through the lease when its claimer dies.
"""

import threading
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.service as ingestion_service
from tests._factories.ingestion import database_now
from tests._factories.users import make_user

_LEASE = timedelta(seconds=300)


def _user(factory) -> uuid.UUID:
    with factory() as db:
        user_id = make_user(db).id
        db.commit()
    return user_id


def _claimed_refresh(factory, user_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Store a refresh job and claim it, as a worker does before it runs it; return the job and the claim token."""
    job_id = uuid.uuid4()
    with factory() as db:
        ingestion_crud.create_ingestion_job(
            job_id, user_id, ingestion_constants.IngestionJobKind.REFRESH, db, provider="strava"
        )
        db.commit()
    with factory() as db:
        claim_token = ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
        db.commit()
    assert claim_token is not None
    return job_id, claim_token


def _deferred_job(factory, user_id: uuid.UUID, *, due_in: timedelta) -> uuid.UUID:
    """Store a refresh that a provider's rate limit deferred until ``due_in`` from now (negative: already due)."""
    job_id, claim_token = _claimed_refresh(factory, user_id)
    with factory() as db:
        ingestion_crud.mark_deferred(job_id, due_in, db, claim_token=claim_token)
        db.commit()
    return job_id


def _deferrals(factory, job_id: uuid.UUID) -> int:
    with factory() as db:
        return db.execute(
            text("SELECT deferrals_without_progress FROM activity_ingestion_jobs WHERE id = :i"), {"i": job_id}
        ).scalar_one()


def _retry_after(factory, job_id: uuid.UUID) -> datetime | None:
    with factory() as db:
        return db.execute(
            text("SELECT retry_after FROM activity_ingestion_jobs WHERE id = :i"), {"i": job_id}
        ).scalar_one()


class TestDeferral:
    def test_a_deferral_waits_its_duration_from_the_database_clock(self, committed_sessions):
        job_id, claim_token = _claimed_refresh(committed_sessions, _user(committed_sessions))

        with committed_sessions() as db:
            ingestion_crud.mark_deferred(job_id, timedelta(minutes=10), db, claim_token=claim_token)
            written_at = database_now(db)
            db.commit()

        assert _retry_after(committed_sessions, job_id) == written_at + timedelta(minutes=10)

    def test_an_app_clock_ahead_of_the_database_does_not_lengthen_the_wait(
        self, committed_sessions, storage, monkeypatch
    ):
        # The provider's limit clears five minutes from now by the app's clock, which runs an hour ahead of the
        # database's: the refresh is due five minutes from now by the database clock, not sixty-five.
        job_id, claim_token = _claimed_refresh(committed_sessions, _user(committed_sessions))
        skew = timedelta(hours=1)

        class _AheadClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + skew

        monkeypatch.setattr(ingestion_service, "datetime", _AheadClock)
        ingestion_service.defer_ingestion_job(job_id, _AheadClock.now(UTC) + timedelta(minutes=5), claim_token, storage)

        with committed_sessions() as db:
            remaining = _retry_after(committed_sessions, job_id) - database_now(db)
        assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)

    def test_a_limit_that_already_cleared_is_due_at_once(self, committed_sessions, storage):
        job_id, claim_token = _claimed_refresh(committed_sessions, _user(committed_sessions))

        ingestion_service.defer_ingestion_job(job_id, datetime.now(UTC) - timedelta(minutes=3), claim_token, storage)

        with committed_sessions() as db:
            assert ingestion_crud.release_due_deferred_jobs(10, db) == [(job_id, _owner(committed_sessions, job_id))]
            db.commit()

    def test_each_deferral_counts_one_more_and_a_release_keeps_the_count(self, committed_sessions):
        job_id, claim_token = _claimed_refresh(committed_sessions, _user(committed_sessions))

        with committed_sessions() as db:
            ingestion_crud.mark_deferred(job_id, timedelta(minutes=-1), db, claim_token=claim_token)
            db.commit()
        with committed_sessions() as db:
            ingestion_crud.release_due_deferred_jobs(10, db)
            db.commit()
        assert _deferrals(committed_sessions, job_id) == 1

        with committed_sessions() as db:
            new_token = ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
            db.commit()
        assert new_token is not None
        with committed_sessions() as db:
            ingestion_crud.mark_deferred(job_id, timedelta(minutes=-1), db, claim_token=new_token)
            db.commit()
        assert _deferrals(committed_sessions, job_id) == 2

    def test_a_checkpoint_restarts_the_count(self, committed_sessions):
        job_id, claim_token = _claimed_refresh(committed_sessions, _user(committed_sessions))
        with committed_sessions() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET deferrals_without_progress = 5 WHERE id = :i"), {"i": job_id}
            )
            db.commit()

        with committed_sessions() as db:
            ingestion_crud.record_refresh_progress(job_id, "2026-02-01T00:00:00+00:00", db, claim_token=claim_token)
            db.commit()

        assert _deferrals(committed_sessions, job_id) == 0


def _owner(factory, job_id: uuid.UUID) -> uuid.UUID:
    with factory() as db:
        return db.execute(text("SELECT user_id FROM activity_ingestion_jobs WHERE id = :i"), {"i": job_id}).scalar_one()


def _status(factory, job_id: uuid.UUID) -> str:
    with factory() as db:
        return db.execute(text("SELECT status FROM activity_ingestion_jobs WHERE id = :i"), {"i": job_id}).scalar_one()


class TestReleaseDueDeferredJobs:
    def test_only_the_refreshes_whose_wait_is_over_are_released_oldest_wait_first(self, committed_sessions):
        user_id = _user(committed_sessions)
        later = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))
        earlier = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-10))
        waiting = _deferred_job(committed_sessions, user_id, due_in=timedelta(hours=1))

        with committed_sessions() as db:
            released = ingestion_crud.release_due_deferred_jobs(10, db)
            db.commit()

        assert released == [(earlier, user_id), (later, user_id)]
        assert [_status(committed_sessions, job) for job in (earlier, later, waiting)] == [
            "pending",
            "pending",
            "deferred",
        ]
        with committed_sessions() as db:
            retry_after = db.execute(
                text("SELECT retry_after FROM activity_ingestion_jobs WHERE id = :i"), {"i": earlier}
            ).scalar_one()
        assert retry_after is None

    def test_a_call_releases_no_more_than_its_limit(self, committed_sessions):
        user_id = _user(committed_sessions)
        for _ in range(5):
            _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))

        with committed_sessions() as db:
            assert len(ingestion_crud.release_due_deferred_jobs(2, db)) == 2
            db.commit()

        with committed_sessions() as db:
            assert len(ingestion_crud.release_due_deferred_jobs(10, db)) == 3

    def test_a_job_another_replica_is_releasing_is_skipped_without_waiting(self, committed_sessions):
        user_id = _user(committed_sessions)
        held = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-5))
        free = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))

        with committed_sessions() as releasing, committed_sessions() as other:
            assert ingestion_crud.release_due_deferred_jobs(1, releasing) == [(held, user_id)]
            other.execute(text("SET lock_timeout = '2s'"))
            assert ingestion_crud.release_due_deferred_jobs(10, other) == [(free, user_id)]
            other.commit()
            releasing.commit()

    def test_replicas_releasing_together_release_every_job_exactly_once(self, committed_sessions):
        user_id = _user(committed_sessions)
        jobs = {_deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1)) for _ in range(12)}
        barrier = threading.Barrier(4)
        released: list[list[uuid.UUID]] = []
        errors: list[Exception] = []

        def release() -> None:
            try:
                with committed_sessions() as db:
                    barrier.wait()
                    released.append([job_id for job_id, _owner in ingestion_crud.release_due_deferred_jobs(3, db)])
                    db.commit()
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=release) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        everything = [job_id for batch in released for job_id in batch]
        assert errors == []
        assert len(everything) == len(set(everything)) == 12
        assert set(everything) == jobs

    def test_the_wait_is_judged_by_the_database_clock(self, committed_sessions):
        user_id = _user(committed_sessions)
        job_id = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=30))
        with committed_sessions() as db:
            assert ingestion_crud.release_due_deferred_jobs(10, db) == []

        with committed_sessions() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET retry_after = now() - interval '1 second' WHERE id = :i"),
                {"i": job_id},
            )
            db.commit()

        with committed_sessions() as db:
            assert ingestion_crud.release_due_deferred_jobs(10, db) == [(job_id, user_id)]


class TestClaimingAReleasedJob:
    def test_workers_racing_for_a_released_job_claim_it_once(self, committed_sessions):
        user_id = _user(committed_sessions)
        job_id = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))
        with committed_sessions() as db:
            ingestion_crud.release_due_deferred_jobs(10, db)
            db.commit()
        barrier = threading.Barrier(6)
        claims: list[uuid.UUID | None] = []

        def claim() -> None:
            with committed_sessions() as db:
                barrier.wait()
                claims.append(ingestion_crud.mark_processing(job_id, db, lease=_LEASE))
                db.commit()

        threads = [threading.Thread(target=claim) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert len([claim for claim in claims if claim is not None]) == 1
        assert _status(committed_sessions, job_id) == "processing"

    def test_a_claim_whose_worker_died_is_recovered_once_its_lease_has_run_out(self, committed_sessions):
        user_id = _user(committed_sessions)
        job_id = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))
        with committed_sessions() as db:
            ingestion_crud.release_due_deferred_jobs(10, db)
            db.commit()
        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is not None
            db.commit()
        # The worker is gone: nothing touches the row again.
        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None

        with committed_sessions() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET updated_at = now() - interval '301 seconds' WHERE id = :i"),
                {"i": job_id},
            )
            db.commit()

        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is not None
            db.commit()
        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None

    def test_a_claim_just_inside_its_lease_is_not_taken_over(self, committed_sessions):
        user_id = _user(committed_sessions)
        job_id = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))
        with committed_sessions() as db:
            ingestion_crud.release_due_deferred_jobs(10, db)
            ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
            db.commit()
        with committed_sessions() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET updated_at = now() - interval '290 seconds' WHERE id = :i"),
                {"i": job_id},
            )
            db.commit()

        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None

    def test_a_released_claim_is_claimable_at_once_and_a_finished_job_never(self, committed_sessions):
        user_id = _user(committed_sessions)
        job_id = _deferred_job(committed_sessions, user_id, due_in=timedelta(minutes=-1))
        with committed_sessions() as db:
            ingestion_crud.release_due_deferred_jobs(10, db)
            claim_token = ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
            assert claim_token is not None
            ingestion_crud.release_job(job_id, db, claim_token=claim_token)
            db.commit()
        assert _status(committed_sessions, job_id) == "pending"

        with committed_sessions() as db:
            claim_token = ingestion_crud.mark_processing(job_id, db, lease=_LEASE)
            assert claim_token is not None
            ingestion_crud.mark_completed(job_id, [uuid.uuid4()], db, claim_token=claim_token)
            db.commit()
        with committed_sessions() as db:
            db.execute(
                text("UPDATE activity_ingestion_jobs SET updated_at = now() - interval '1 day' WHERE id = :i"),
                {"i": job_id},
            )
            db.commit()

        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job_id, db, lease=_LEASE) is None
