"""What a job row records, and what the periodic and startup passes do with the rows and blobs jobs leave behind.

The rows are read back through new sessions and the blobs from the platform's real local storage, so only what was
committed counts.
"""

import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import jasil.audit.models as audit_models
import jasil.runtime as platform_runtime
import pytest
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import select, text, update
from sqlalchemy.orm import sessionmaker

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.local_pool as core_local_pool
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.background as ingestion_background
import modules.activities.activity_ingestion.bulk_import_service as bulk
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.scheduled_jobs as scheduled_jobs
import modules.activities.activity_ingestion.service as ingestion_service
from tests._factories.garmin import activity_gpx, zip_of
from tests._factories.ingestion import (
    ConnectionProbe,
    activities_of,
    age_stored_objects,
    database_now,
    find_job,
    read_job,
    stage_blob,
    stage_job,
    staged_keys,
)
from tests._factories.profile import FaultyStorage
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests._helpers import database as test_database

_Kind = ingestion_constants.IngestionJobKind
_ErrorCode = ingestion_constants.IngestionJobErrorCode
_AREA = ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA
_NOT_A_JOB = cast(uuid.UUID, "not-a-job-id")


def _failed(name: str) -> ingestion_contracts.FailedFile:
    return ingestion_contracts.FailedFile(name, ingestion_constants.FailedFileReason.INVALID_FILE)


def _ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


@pytest.fixture
def owner(committed_sessions):
    """A committed user."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        db.commit()
    return user


class TestWhatACreatedJobRecords:
    def test_a_new_job_is_pending_and_read_as_queued_by_its_owner_only(self, db):
        user, stranger = make_user(db), make_user(db)
        job = stage_job(db, user.id, staged_key="a.gpx")

        assert job.status == core_job_status.JobState.QUEUED
        assert ingestion_crud.get_ingestion_job(job.id, user.id, db) is not None
        assert ingestion_crud.get_ingestion_job(job.id, stranger.id, db) is None

    def test_a_bulk_import_is_created_with_nothing_skipped_and_no_failed_names(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, kind=_Kind.BULK_IMPORT, staged_key="bulk-x.zip", import_source="generic")

        assert (job.files_done, job.files_failed, job.files_skipped, job.failed_files) == (0, 0, 0, [])
        state = ingestion_crud.get_bulk_import_state(job.id, db)
        assert state is not None
        assert (state.files_skipped, state.failed_files) == (0, [])

    def test_a_job_that_is_not_a_bulk_import_reads_no_skipped_count_and_no_failed_names(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, staged_key="a.gpx")

        read = ingestion_crud.get_ingestion_job(job.id, user.id, db)
        assert read is not None
        assert (read.files_skipped, read.failed_files) == (None, None)

    def test_a_failed_file_recorded_without_a_reason_is_read_without_one(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, kind=_Kind.BULK_IMPORT, staged_key="bulk-x.zip", import_source="generic")
        db.execute(
            update(ingestion_models.ActivityIngestionJob)
            .where(ingestion_models.ActivityIngestionJob.id == job.id)
            .values(failed_files=[{"name": "f.gpx", "reason": None}])
        )
        db.expire_all()

        read = ingestion_crud.get_ingestion_job(job.id, user.id, db)
        assert read is not None
        assert read.failed_files is not None
        assert [failed.model_dump() for failed in read.failed_files] == [{"name": "f.gpx", "reason": None}]
        state = ingestion_crud.get_bulk_import_state(job.id, db)
        assert state is not None
        assert state.failed_files == [ingestion_contracts.FailedFile("f.gpx", None)]

    def test_the_work_item_names_the_owner_and_key_the_row_holds(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, staged_key="a.gpx")

        assert ingestion_crud.get_job_work_item(job.id, db) == ingestion_contracts.UploadWorkItem(
            user.id, "a.gpx", activity_contracts.SourceApp()
        )

    def test_a_consumed_or_unknown_job_has_no_work_item(self, db):
        user = make_user(db)
        done = stage_job(db, user.id, status="completed")

        assert ingestion_crud.get_job_work_item(done.id, db) is None
        assert ingestion_crud.get_job_work_item(uuid.uuid4(), db) is None

    def test_a_completed_job_lists_the_activities_it_created_and_drops_its_blob_key(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, staged_key="a.gpx")
        claim_token = ingestion_crud.mark_processing(job.id, db, lease=timedelta(minutes=5))
        assert claim_token is not None
        created = [uuid.uuid4(), uuid.uuid4()]

        ingestion_crud.mark_completed(job.id, created, db, claim_token=claim_token)

        read = ingestion_crud.get_ingestion_job(job.id, user.id, db)
        assert read is not None
        assert (read.status, read.activity_ids) == (core_job_status.JobState.SUCCEEDED, created)
        assert read.finished_at is not None
        assert ingestion_crud.get_job_work_item(job.id, db) is None

    def test_a_failed_job_records_only_the_sanitized_code_and_tells_who_to_notify(self, db):
        user = make_user(db)
        job = stage_job(db, user.id, status="processing", staged_key="a.gpx")

        failed = ingestion_crud.mark_failed(job.id, _ErrorCode.INVALID_FILE, db)

        read = ingestion_crud.get_ingestion_job(job.id, user.id, db)
        assert failed == (user.id, _Kind.UPLOAD)
        assert read is not None
        assert (read.status, read.error_code) == (core_job_status.JobState.FAILED, _ErrorCode.INVALID_FILE)

    def test_nobody_is_told_about_a_job_that_is_missing_or_already_terminal(self, db):
        user = make_user(db)
        done = stage_job(db, user.id, status="completed")

        assert ingestion_crud.mark_failed(uuid.uuid4(), _ErrorCode.INVALID_FILE, db) is None
        assert ingestion_crud.mark_failed(done.id, _ErrorCode.INVALID_FILE, db) is None

    def test_a_late_writer_cannot_overwrite_a_finished_job(self, db):
        user = make_user(db)
        job = stage_job(db, user.id)
        claim_token = ingestion_crud.mark_processing(job.id, db, lease=timedelta(minutes=5))
        assert claim_token is not None
        winner = uuid.uuid4()
        ingestion_crud.mark_completed(job.id, [winner], db, claim_token=claim_token)

        assert ingestion_crud.mark_failed(job.id, _ErrorCode.PROCESSING_FAILED, db) is None
        with pytest.raises(core_exceptions.JobClaimLostError):
            ingestion_crud.mark_completed(job.id, [uuid.uuid4()], db, claim_token=claim_token)

        read = ingestion_crud.get_ingestion_job(job.id, user.id, db)
        assert read is not None
        assert (read.status, read.activity_ids) == (core_job_status.JobState.SUCCEEDED, [winner])

    def test_a_missing_job_is_not_closed_and_holds_no_claim(self, db):
        assert ingestion_crud.mark_failed(uuid.uuid4(), _ErrorCode.INVALID_FILE, db) is None
        with pytest.raises(core_exceptions.JobClaimLostError):
            ingestion_crud.mark_completed(uuid.uuid4(), [uuid.uuid4()], db, claim_token=uuid.uuid4())


class TestAskingAboutJobsThatAreNotThere:
    def test_an_unknown_job_has_no_owner_no_bulk_state_and_no_effect_on_a_batch(self, db):
        user = make_user(db)
        upload = stage_job(db, user.id)

        assert ingestion_crud.get_job_owner(upload.id, db) == user.id
        assert ingestion_crud.get_job_owner(uuid.uuid4(), db) is None
        assert ingestion_crud.get_bulk_import_state(upload.id, db) is None, "an upload is not a bulk import"
        assert ingestion_crud.get_bulk_import_state(uuid.uuid4(), db) is None
        ingestion_crud.touch_job(uuid.uuid4(), db)
        with pytest.raises(core_exceptions.JobClaimLostError):
            ingestion_crud.record_bulk_progress(uuid.uuid4(), "a.gpx", 1, 0, 0, 0, [], db, claim_token=uuid.uuid4())
        with pytest.raises(core_exceptions.JobClaimLostError):
            ingestion_crud.mark_bulk_completed(uuid.uuid4(), "a.gpx", 1, 0, 0, 0, [], db, claim_token=uuid.uuid4())

    def test_no_users_and_no_keys_ask_nothing(self, db):
        assert ingestion_crud.get_user_ids_with_open_default_refresh([], db) == set()
        assert ingestion_crud.get_referenced_staged_keys([], db) == set()

    def test_a_job_another_worker_runs_is_not_run_again_by_a_duplicate_upload_event(
        self, committed_sessions, owner, storage, isolation
    ):
        stage_blob(storage, "a.gpx", activity_gpx())
        with committed_sessions() as db:
            running = stage_job(db, owner.id, status="processing", staged_key="a.gpx")
            db.commit()

        ingestion_service.run_upload_job(running.id, storage, isolation)

        assert read_job(committed_sessions, running.id).status == "processing"
        assert activities_of(committed_sessions, owner.id) == []
        assert staged_keys(storage) == ["a.gpx"]


class TestClaimingAJob:
    def test_a_pending_job_moves_to_processing_once(self, committed_sessions, owner):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            db.commit()
        lease = timedelta(minutes=5)

        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job.id, db, lease=lease) is not None
            db.commit()
        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(job.id, db, lease=lease) is None

        assert read_job(committed_sessions, job.id).status == "processing"

    def test_an_unknown_job_is_not_runnable(self, db):
        assert ingestion_crud.mark_processing(uuid.uuid4(), db, lease=timedelta(0)) is None

    def test_a_job_that_finished_is_not_reopened(self, committed_sessions, owner):
        with committed_sessions() as db:
            done = stage_job(db, owner.id, kind=_Kind.REFRESH, status="completed")
            db.commit()

        with committed_sessions() as db:
            assert ingestion_crud.mark_processing(done.id, db, lease=timedelta(0)) is None

        assert read_job(committed_sessions, done.id).status == "completed"

    def test_a_run_on_the_in_process_pool_leaves_a_job_another_run_holds(
        self, committed_sessions, owner, storage, isolation
    ):
        with committed_sessions() as db:
            held = stage_job(db, owner.id, status="processing", staged_key="upload-x.gpx")
            db.commit()

        ingestion_service.run_upload_job(held.id, storage, isolation)

        assert read_job(committed_sessions, held.id).status == "processing"

    def test_a_released_attempt_returns_to_pending_for_the_retry(self, committed_sessions, owner):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            claim_token = ingestion_crud.mark_processing(job.id, db, lease=timedelta(minutes=5))
            db.commit()
        assert claim_token is not None

        ingestion_service.release_ingestion_job(job.id, claim_token)

        assert read_job(committed_sessions, job.id).status == "pending"


def _take_over(sessions, user_id: uuid.UUID, **job: object) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Claim a new job as one worker, then as a second worker once the first one's lease has expired.

    Returns:
        The job's id, the first worker's claim token, now stale, and the second worker's.
    """
    with sessions() as db:
        staged = stage_job(db, user_id, **job)
        stale = ingestion_crud.mark_processing(staged.id, db, lease=timedelta(minutes=5))
        db.commit()
    with sessions() as db:
        current = ingestion_crud.mark_processing(staged.id, db, lease=timedelta(minutes=-5))
        db.commit()
    assert stale is not None
    assert current is not None
    return staged.id, stale, current


def _steal(sessions, job_id: uuid.UUID) -> None:
    """Claim a running job as a second worker, as if the first one's lease had expired."""
    with sessions() as db:
        assert ingestion_crud.mark_processing(job_id, db, lease=timedelta(minutes=-5)) is not None
        db.commit()


_BULK_JOB = {"kind": _Kind.BULK_IMPORT, "staged_key": "bulk-x.zip", "import_source": "generic", "files_total": 5}

_STALE_WRITES = {
    "progress": lambda job_id, token, db: ingestion_crud.record_bulk_progress(
        job_id, "e.gpx", 9, 9, 9, 9, ["x"], db, claim_token=token
    ),
    "checkpoint": lambda job_id, token, db: ingestion_crud.record_bulk_progress(
        job_id, "e.gpx", 9, 9, 9, 9, ["x"], db, claim_token=token, release=True
    ),
    "touch": lambda job_id, token, db: ingestion_crud.touch_claimed_job(job_id, db, claim_token=token),
    "refresh-progress": lambda job_id, token, db: ingestion_crud.record_refresh_progress(
        job_id, "2026-02-01T00:00:00+00:00", db, claim_token=token
    ),
    "refresh-checkpoint": lambda job_id, token, db: ingestion_crud.record_refresh_progress(
        job_id, "2026-02-01T00:00:00+00:00", db, claim_token=token, release=True
    ),
    "release": lambda job_id, token, db: ingestion_crud.release_job(job_id, db, claim_token=token),
    "bulk-complete": lambda job_id, token, db: ingestion_crud.mark_bulk_completed(
        job_id, "e.gpx", 9, 9, 9, 9, ["x"], db, claim_token=token
    ),
    "complete": lambda job_id, token, db: ingestion_crud.mark_completed(job_id, [uuid.uuid4()], db, claim_token=token),
    "fail": lambda job_id, token, db: ingestion_crud.mark_failed(
        job_id, _ErrorCode.PROCESSING_FAILED, db, claim_token=token
    ),
    "defer": lambda job_id, token, db: ingestion_crud.mark_deferred(job_id, timedelta(hours=1), db, claim_token=token),
    "deferral-count": lambda job_id, token, db: ingestion_crud.get_deferrals_without_progress(
        job_id, db, claim_token=token
    ),
}


class TestAClaimThatWasTakenOver:
    """A worker whose lease expired and whose job another worker claimed cannot write to that job any more."""

    @pytest.mark.parametrize("write", list(_STALE_WRITES.values()), ids=list(_STALE_WRITES))
    def test_the_stale_worker_cannot_write_and_the_new_owners_state_is_untouched(
        self, committed_sessions, owner, write
    ):
        job_id, stale, current = _take_over(committed_sessions, owner.id, **_BULK_JOB)
        with committed_sessions() as db:
            ingestion_crud.record_bulk_progress(
                job_id, "b.gpx", 2, 0, 1, 3, [_failed("f.gpx")], db, claim_token=current
            )
            db.commit()

        with committed_sessions() as db, pytest.raises(core_exceptions.JobClaimLostError):
            write(job_id, stale, db)

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor, row.files_done, row.files_failed) == ("processing", "b.gpx", 2, 0)
        assert (row.files_skipped, row.rows_unmatched, row.failed_files) == (
            1,
            3,
            [{"name": "f.gpx", "reason": "invalid_file"}],
        )
        assert (row.completed_at, row.error_code, row.retry_after, row.staged_key) == (None, None, None, "bulk-x.zip")
        assert row.claim_token == current

    def test_the_new_owner_records_progress_and_completes(self, committed_sessions, owner):
        job_id, _stale, current = _take_over(committed_sessions, owner.id, **_BULK_JOB)

        with committed_sessions() as db:
            ingestion_crud.record_bulk_progress(
                job_id, "b.gpx", 2, 0, 1, 3, [_failed("f.gpx")], db, claim_token=current
            )
            db.commit()
        with committed_sessions() as db:
            ingestion_crud.mark_bulk_completed(
                job_id, "e.gpx", 4, 1, 2, 5, [_failed("f.gpx"), _failed("g.gpx")], db, claim_token=current
            )
            db.commit()

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.cursor, row.files_done, row.files_failed) == ("completed", "e.gpx", 4, 1)
        assert (row.files_skipped, row.rows_unmatched, row.failed_files) == (
            2,
            5,
            [{"name": "f.gpx", "reason": "invalid_file"}, {"name": "g.gpx", "reason": "invalid_file"}],
        )

    def test_the_new_owner_touches_the_job_and_records_a_refresh_checkpoint(self, committed_sessions, owner):
        job_id, _stale, current = _take_over(committed_sessions, owner.id, kind=_Kind.REFRESH)
        with committed_sessions() as db:
            ingestion_crud.touch_claimed_job(job_id, db, claim_token=current)
            db.commit()
        touched = read_job(committed_sessions, job_id).updated_at

        with committed_sessions() as db:
            ingestion_crud.record_refresh_progress(job_id, "2026-02-01T00:00:00+00:00", db, claim_token=current)
            db.commit()
        running = read_job(committed_sessions, job_id)
        with committed_sessions() as db:
            ingestion_crud.record_refresh_progress(
                job_id, "2026-03-01T00:00:00+00:00", db, claim_token=current, release=True
            )
            db.commit()
        released = read_job(committed_sessions, job_id)

        assert (running.status, running.cursor) == ("processing", "2026-02-01T00:00:00+00:00")
        assert running.updated_at > touched
        assert (released.status, released.cursor) == ("pending", "2026-03-01T00:00:00+00:00")

    def test_every_claim_carries_a_fresh_token(self, committed_sessions, owner):
        _job_id, stale, current = _take_over(committed_sessions, owner.id, kind=_Kind.REFRESH)

        assert stale != current

    def test_a_worker_whose_job_was_closed_meanwhile_has_lost_its_claim(self, committed_sessions, owner, storage):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            claim_token = ingestion_crud.mark_processing(job.id, db, lease=timedelta(minutes=5))
            db.commit()
        assert claim_token is not None
        ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROCESSING_FAILED, storage)

        with committed_sessions() as db, pytest.raises(core_exceptions.JobClaimLostError):
            ingestion_crud.mark_completed(job.id, [uuid.uuid4()], db, claim_token=claim_token)

        assert read_job(committed_sessions, job.id).status == "failed"


class TestAJobBodyWhoseClaimWasTakenOver:
    """A job body whose claim another worker took over stops without writing: the new owner's state stands."""

    def test_an_upload_is_not_completed_keeps_its_blob_and_says_so_once(
        self, committed_sessions, owner, storage, isolation, hints, app_log, monkeypatch
    ):
        stage_blob(storage, "a.gpx", activity_gpx())
        with committed_sessions() as db:
            job = stage_job(db, owner.id, staged_key="a.gpx")
            db.commit()
        process = ingestion_service.activity_ingestion_upload_entry_service.process_staged_upload

        def taken_over_while_importing(*args, **kwargs):
            _steal(committed_sessions, job.id)
            return process(*args, **kwargs)

        monkeypatch.setattr(
            ingestion_service.activity_ingestion_upload_entry_service,
            "process_staged_upload",
            taken_over_while_importing,
        )

        ingestion_service.run_upload_job(job.id, storage, isolation)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.activity_ids, row.staged_key) == ("processing", None, "a.gpx")
        assert staged_keys(storage) == ["a.gpx"]
        assert hints == []
        [record] = [record for record in app_log.records if record.levelno >= logging.WARNING]
        assert record.levelno == logging.WARNING
        assert "claimed by another worker" in record.getMessage()

    @pytest.mark.parametrize("durable", [True, False], ids=["release", "fail"])
    def test_an_upload_that_fails_neither_releases_nor_fails_the_new_owners_claim(
        self, committed_sessions, owner, storage, isolation, monkeypatch, durable
    ):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", durable)
        stage_blob(storage, "a.gpx", activity_gpx())
        with committed_sessions() as db:
            job = stage_job(db, owner.id, staged_key="a.gpx")
            db.commit()

        def taken_over_then_broken(*_args, **_kwargs):
            _steal(committed_sessions, job.id)
            raise RuntimeError("worker fault")

        monkeypatch.setattr(
            ingestion_service.activity_ingestion_upload_entry_service, "process_staged_upload", taken_over_then_broken
        )

        ingestion_service.run_upload_job(job.id, storage, isolation)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.error_code, row.staged_key) == ("processing", None, "a.gpx")
        assert staged_keys(storage) == ["a.gpx"]

    def test_a_refresh_is_not_completed(self, committed_sessions, owner, storage, hints, monkeypatch):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            db.commit()

        def taken_over_while_syncing(*_args, **_kwargs):
            _steal(committed_sessions, job.id)
            return []

        monkeypatch.setattr(
            ingestion_service.activity_ingestion_refresh_entry_service,
            "sync_linked_providers",
            taken_over_while_syncing,
        )

        ingestion_service.run_refresh_job(job.id, storage)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.completed_at) == ("processing", None)
        assert hints == []

    def test_a_rate_limited_refresh_is_not_deferred(self, committed_sessions, owner, storage, monkeypatch):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            db.commit()
        deferral = ingestion_service.activity_ingestion_refresh_entry_service.RefreshDeferredError(_ago(hours=-1))

        def taken_over_then_limited(*_args, **_kwargs):
            _steal(committed_sessions, job.id)
            raise deferral

        monkeypatch.setattr(
            ingestion_service.activity_ingestion_refresh_entry_service,
            "sync_linked_providers",
            taken_over_then_limited,
        )

        ingestion_service.run_refresh_job(job.id, storage)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.retry_after) == ("processing", None)


class TestFailingAJob:
    def test_records_the_failure_drops_the_blob_and_tells_the_owner(self, committed_sessions, owner, storage, hints):
        stage_blob(storage, "a.gpx", b"x")
        with committed_sessions() as db:
            job = stage_job(db, owner.id, status="processing", staged_key="a.gpx")
            db.commit()

        ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROCESSING_FAILED, storage)

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.error_code, row.staged_key) == ("failed", "processing_failed", None)
        assert staged_keys(storage) == []
        assert [hint["message"] for _key, hint in hints] == ["JOB_STATUS_CHANGED"]

    def test_a_blob_that_cannot_be_removed_does_not_undo_the_failure(self, committed_sessions, owner, storage):
        stage_blob(storage, "a.gpx", b"x")
        with committed_sessions() as db:
            job = stage_job(db, owner.id, status="processing", staged_key="a.gpx")
            db.commit()
        unreachable = FaultyStorage(storage, faults={"delete": StorageBackendUnavailableError("down")})

        ingestion_service.fail_ingestion_job(job.id, _ErrorCode.PROCESSING_FAILED, unreachable, "a.gpx")

        assert read_job(committed_sessions, job.id).status == "failed"
        assert staged_keys(storage) == ["a.gpx"], "left for the staged blob sweep"

    def test_a_job_that_is_gone_is_a_no_op(self, committed_sessions, storage, hints):
        ingestion_service.fail_ingestion_job(uuid.uuid4(), _ErrorCode.PROCESSING_FAILED, storage)

        assert hints == []


class TestABookkeepingFailureNeverMasksTheFailureBeingHandled:
    """A database error while recording an outcome is logged and left to the retry, never raised over the cause.

    The job id here is not a UUID, so the database layer refuses the statement with a real ``SQLAlchemyError``. The
    tests ask for the database (``committed_sessions``): on an unreachable one the same calls only warn, as the outage
    tests below show.
    """

    def test_failing_a_job_logs_the_error_and_keeps_the_blob(self, committed_sessions, storage, caplog):
        stage_blob(storage, "a.gpx", b"x")

        with caplog.at_level(logging.ERROR, logger=ingestion_service.logger.name):
            ingestion_service.fail_ingestion_job(
                _NOT_A_JOB,
                _ErrorCode.PROCESSING_FAILED,
                storage,
                "a.gpx",
            )

        assert any("Could not mark an upload job failed" in record.getMessage() for record in caplog.records)
        assert staged_keys(storage) == ["a.gpx"]

    def test_releasing_a_job_logs_the_error(self, committed_sessions, caplog):
        with caplog.at_level(logging.ERROR, logger=ingestion_service.logger.name):
            ingestion_service.release_ingestion_job(_NOT_A_JOB, uuid.uuid4())

        assert any("Could not release an ingestion job" in record.getMessage() for record in caplog.records)

    @pytest.fixture
    def database_down(self, monkeypatch):
        """The bookkeeping session opens on a database that refuses every connection, as during an outage."""
        engine = test_database.unreachable_engine()
        monkeypatch.setattr(core_database, "SessionLocal", sessionmaker(bind=engine))
        yield
        engine.dispose()

    def test_releasing_a_job_during_an_outage_is_a_warning(self, database_down, app_log):
        ingestion_service.release_ingestion_job(uuid.uuid4(), uuid.uuid4())

        [record] = app_log.records
        assert (record.getMessage(), record.levelno) == (
            "Could not release an ingestion job for retry",
            logging.WARNING,
        )

    def test_failing_a_job_during_an_outage_is_a_warning(self, database_down, app_log, storage):
        ingestion_service.fail_ingestion_job(uuid.uuid4(), _ErrorCode.PROCESSING_FAILED, storage, "a.gpx")

        [record] = app_log.records
        assert (record.getMessage(), record.levelno) == ("Could not mark an upload job failed", logging.WARNING)
        assert (record.exc_info, record.error) == (None, "OperationalError")


class TestErrorCodeFor:
    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (core_exceptions.UnsupportedFormatError("x"), _ErrorCode.UNSUPPORTED_FORMAT),
            (core_exceptions.InvalidInputError("x"), _ErrorCode.INVALID_FILE),
            (core_exceptions.ProcessingError(), _ErrorCode.PROCESSING_FAILED),
        ],
        ids=lambda value: type(value).__name__,
    )
    def test_maps_the_failures_the_owner_can_act_on(self, error, code):
        assert ingestion_service.error_code_for(error) == code

    def test_an_unexpected_failure_does_not_leak_its_message(self):
        code = ingestion_service.error_code_for(RuntimeError("/srv/data/activity_files/secret.fit exploded"))

        assert code == _ErrorCode.PROCESSING_FAILED


def _keep_job_history(committed_sessions, *, days: int) -> None:
    with committed_sessions() as db:
        edit_server_settings(db, jobs_retention_days=days)
        db.commit()


class TestRetention:
    def test_prunes_finished_jobs_past_the_window_and_keeps_the_rest(self, committed_sessions, owner, platform):
        _keep_job_history(committed_sessions, days=90)
        with committed_sessions() as db:
            old = stage_job(db, owner.id, status="completed", completed_at=_ago(days=400))
            recent = stage_job(db, owner.id, status="completed", completed_at=_ago(days=5))
            open_job = stage_job(db, owner.id, staged_key="a.gpx")
            db.commit()

        scheduled_jobs.prune_expired_ingestion_jobs()

        assert find_job(committed_sessions, old.id) is None
        assert find_job(committed_sessions, recent.id) is not None
        assert find_job(committed_sessions, open_job.id) is not None

    def test_keeps_everything_when_retention_is_disabled(self, committed_sessions, owner):
        _keep_job_history(committed_sessions, days=0)
        with committed_sessions() as db:
            old = stage_job(db, owner.id, status="completed", completed_at=_ago(days=4000))
            db.commit()

        scheduled_jobs.prune_expired_ingestion_jobs()

        assert find_job(committed_sessions, old.id) is not None

    def test_removes_failed_bulk_import_files_past_the_window_only(self, committed_sessions, owner, storage, tmp_path):
        _keep_job_history(committed_sessions, days=5)
        prefix = ingestion_constants.bulk_import_error_prefix(owner.id)
        storage.save(_AREA, f"{prefix}job/old.gpx", b"old")
        age_stored_objects(tmp_path, 10 * 86400)
        storage.save(_AREA, f"{prefix}job/new.gpx", b"new")

        scheduled_jobs.sweep_stale_bulk_import_errors()

        assert list(storage.list_keys(_AREA, "")) == [f"{prefix}job/new.gpx"]

    def test_keeps_failed_bulk_import_files_when_retention_is_disabled(
        self, committed_sessions, owner, storage, tmp_path
    ):
        _keep_job_history(committed_sessions, days=0)
        key = f"{ingestion_constants.bulk_import_error_prefix(owner.id)}job/old.gpx"
        storage.save(_AREA, key, b"old")
        age_stored_objects(tmp_path, 3650 * 86400)

        scheduled_jobs.sweep_stale_bulk_import_errors()

        assert list(storage.list_keys(_AREA, "")) == [key]

    def test_a_shorter_retention_saved_between_two_runs_applies_to_the_jobs_and_the_files(
        self, committed_sessions, owner, storage, tmp_path
    ):
        with committed_sessions() as db:
            old = stage_job(db, owner.id, status="completed", completed_at=_ago(days=45))
            db.commit()
        key = f"{ingestion_constants.bulk_import_error_prefix(owner.id)}job/old.gpx"
        storage.save(_AREA, key, b"old")
        age_stored_objects(tmp_path, 45 * 86400)
        scheduled_jobs.prune_expired_ingestion_jobs()
        scheduled_jobs.sweep_stale_bulk_import_errors()
        assert find_job(committed_sessions, old.id) is not None
        assert list(storage.list_keys(_AREA, "")) == [key]

        _keep_job_history(committed_sessions, days=30)
        scheduled_jobs.prune_expired_ingestion_jobs()
        scheduled_jobs.sweep_stale_bulk_import_errors()

        assert find_job(committed_sessions, old.id) is None
        assert list(storage.list_keys(_AREA, "")) == []


class TestPassesWithNothingToDo:
    def test_a_prune_a_blob_sweep_and_an_error_sweep_with_nothing_stale_remove_nothing(
        self, committed_sessions, owner, platform, storage
    ):
        _keep_job_history(committed_sessions, days=90)

        ingestion_service.prune_expired_ingestion_jobs(platform.clock)

        assert ingestion_service.sweep_stale_staged_blobs(platform.clock, storage) == 0
        assert ingestion_service.sweep_stale_bulk_import_errors(storage) == 0


class TestTheBackgroundPoolsLifecycle:
    def test_shutting_the_pool_down_waits_for_the_running_job_and_a_later_job_starts_it_again(self, pool):
        ran: list[str] = []
        running, release = threading.Event(), threading.Event()

        def before() -> None:
            running.set()
            release.wait(10)
            ran.append("before")

        pool.submit(before)
        assert running.wait(10)
        threading.Timer(0.05, release.set).start()
        ingestion_integration.shutdown_background_ingestion(wait=True)

        assert ran == ["before"]
        pool.submit(ran.append, "after")
        pool.drain()
        assert ran == ["before", "after"]


class TestRunProviderWindow:
    def test_processes_every_activity_and_raises_the_first_failure_after_the_rest(self, owner):
        seen: list[int] = []

        def process(item: int) -> int:
            seen.append(item)
            if item == 2:
                raise ValueError("bad activity")
            return item * 10

        with pytest.raises(ValueError, match="bad activity"):
            ingestion_integration.run_provider_window(
                [1, 2, 3],
                process,
                provider="stub",
                user_id=owner.id,
                describe=lambda item: {"item": item},
                touch=lambda: None,
            )

        assert seen == [1, 2, 3]


class TestStaleJobs:
    def test_an_idle_upload_is_failed_and_its_blob_dropped(self, committed_sessions, owner, storage, platform):
        stage_blob(storage, "a.gpx", b"x")
        with committed_sessions() as db:
            job = stage_job(db, owner.id, staged_key="a.gpx", updated_at=_ago(hours=25))
            db.commit()

        scheduled_jobs.fail_stale_ingestion_jobs()

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.error_code, row.staged_key) == ("failed", "processing_failed", None)
        assert staged_keys(storage) == []

    def test_an_idle_job_without_a_blob_is_failed(self, committed_sessions, owner):
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH, status="processing", updated_at=_ago(hours=25))
            db.commit()

        scheduled_jobs.fail_stale_ingestion_jobs()

        assert read_job(committed_sessions, job.id).status == "failed"

    def test_an_idle_bulk_import_is_audited_as_failed_and_an_idle_upload_is_not(self, committed_sessions, owner):
        with committed_sessions() as db:
            bulk_job = stage_job(
                db,
                owner.id,
                kind=_Kind.BULK_IMPORT,
                status="processing",
                updated_at=_ago(hours=25),
                import_source="generic",
                files_total=5,
            )
            stage_job(db, owner.id, status="processing", updated_at=_ago(hours=25))
            db.commit()

        scheduled_jobs.fail_stale_ingestion_jobs()

        with committed_sessions() as db:
            rows = list(
                db.scalars(
                    select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == "activities.import.complete")
                )
            )
        (entry,) = rows
        assert (entry.outcome, entry.target_id) == ("failure", str(bulk_job.id))

    def test_a_job_still_progressing_and_a_finished_job_are_left_alone(self, committed_sessions, owner):
        with committed_sessions() as db:
            progressing = stage_job(db, owner.id, staged_key="a.gpx", updated_at=_ago(hours=1))
            finished = stage_job(db, owner.id, status="completed", updated_at=_ago(days=3))
            db.commit()

        scheduled_jobs.fail_stale_ingestion_jobs()

        assert read_job(committed_sessions, progressing.id).status == "pending"
        assert read_job(committed_sessions, finished.id).status == "completed"

    def test_a_backlog_larger_than_one_batch_is_failed_a_batch_per_transaction(
        self, committed_sessions, owner, monkeypatch
    ):
        monkeypatch.setattr(ingestion_service, "_STALE_JOB_BATCH_SIZE", 2)
        with committed_sessions() as db:
            jobs = [stage_job(db, owner.id, updated_at=_ago(hours=30)) for _ in range(5)]
            db.commit()

        scheduled_jobs.fail_stale_ingestion_jobs()

        assert {read_job(committed_sessions, job.id).status for job in jobs} == {"failed"}


class TestStagedBlobSweep:
    def test_an_unreferenced_old_blob_is_removed_and_the_rest_stays(
        self, committed_sessions, owner, storage, tmp_path, platform
    ):
        stage_blob(storage, "orphan.gpx", b"orphan")
        stage_blob(storage, "live.gpx", b"live")
        storage.save("activity_files", "processed/42.fit", b"retained")
        age_stored_objects(tmp_path, 3 * 86400)
        stage_blob(storage, "new.gpx", b"new")
        with committed_sessions() as db:
            stage_job(db, owner.id, staged_key="live.gpx")
            db.commit()

        scheduled_jobs.sweep_stale_staged_blobs()

        assert staged_keys(storage) == ["live.gpx", "new.gpx"]
        assert storage.get("activity_files", "processed/42.fit") == b"retained"

    def test_no_session_stays_open_across_a_storage_call(self, committed_sessions, owner, storage, tmp_path, platform):
        for index in range(3):
            stage_blob(storage, f"orphan-{index}.gpx", b"orphan")
        age_stored_objects(tmp_path, 3 * 86400)
        probe = ConnectionProbe(storage, ("iter_objects", "delete"))

        ingestion_service.sweep_stale_staged_blobs(platform.clock, probe)

        assert len(probe.open_during_calls) >= 4
        assert set(probe.open_during_calls) == {0}


class TestScheduledEntryPoints:
    def test_the_hourly_fan_out_queues_the_refreshes_of_linked_users(
        self, owner, stub_provider, pool, committed_sessions
    ):
        stub_provider.link(owner.id, activity_gpx())

        scheduled_jobs.enqueue_provider_refreshes()
        pool.drain()

        assert len(activities_of(committed_sessions, owner.id)) == 1

    def test_the_redispatch_queues_the_deferred_refreshes_whose_wait_is_over(
        self, owner, stub_provider, pool, committed_sessions
    ):
        stub_provider.link(owner.id)
        with committed_sessions() as db:
            due = stage_job(
                db, owner.id, kind=_Kind.REFRESH, status="deferred", retry_after=database_now(db) - timedelta(minutes=1)
            )
            db.commit()

        scheduled_jobs.redispatch_deferred_refreshes()
        pool.drain()

        assert read_job(committed_sessions, due.id).status == "completed"

    def test_every_recurring_pass_holds_a_lock_of_its_own(self):
        locks = [job.lock_name for job in scheduled_jobs.recurring_jobs()]

        assert None not in locks
        assert len(set(locks)) == len(locks)


def _resume(storage) -> int:
    """Run the startup pass as startup does, returning how many jobs it submitted."""
    return ingestion_service.resume_orphaned_local_jobs(
        storage, platform_runtime.get_active_platform().isolation, bulk.run_bulk_import_job
    )


class TestJobsLostWithThePool:
    """A restart loses the in-process pool's uploads and bulk imports, so the local profile runs them again."""

    @pytest.fixture(autouse=True)
    def _single_process(self, monkeypatch):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 1)

    def test_pending_and_processing_uploads_and_a_staged_bulk_import_run_again(
        self, owner, pool, storage, committed_sessions
    ):
        stage_blob(storage, "one.gpx", activity_gpx(name="First"))
        stage_blob(storage, "two.gpx", activity_gpx(name="Second", start=datetime(2026, 2, 1, 8, tzinfo=UTC)))
        archive_key = f"bulk-{uuid.uuid4()}.zip"
        stage_blob(storage, archive_key, zip_of({"c.gpx": activity_gpx(start=datetime(2026, 3, 1, 8, tzinfo=UTC))}))
        with committed_sessions() as db:
            pending = stage_job(db, owner.id, staged_key="one.gpx")
            processing = stage_job(db, owner.id, status="processing", staged_key="two.gpx")
            bulk_job = stage_job(
                db,
                owner.id,
                kind=_Kind.BULK_IMPORT,
                status="processing",
                staged_key=archive_key,
                import_source="generic",
                files_total=1,
            )
            db.commit()

        count = _resume(storage)
        pool.drain()

        assert count == 3
        assert [read_job(committed_sessions, job.id).status for job in (pending, processing, bulk_job)] == [
            "completed"
        ] * 3
        assert len(activities_of(committed_sessions, owner.id)) == 3
        assert staged_keys(storage) == []

    def test_the_open_jobs_are_read_one_page_at_a_time(self, owner, pool, storage, committed_sessions, monkeypatch):
        monkeypatch.setattr(ingestion_service, "_RESUME_PAGE_SIZE", 2)
        names = ("one.gpx", "two.gpx", "three.gpx")
        for name in names:
            stage_blob(storage, name, activity_gpx(name=name))
        with committed_sessions() as db:
            for name in names:
                stage_job(db, owner.id, staged_key=name)
            db.commit()

        fetches = []
        original = ingestion_crud.list_open_resumable_jobs

        def counting(after, limit, db):
            fetches.append(after)
            return original(after, limit, db)

        monkeypatch.setattr(ingestion_crud, "list_open_resumable_jobs", counting)

        count = _resume(storage)
        pool.drain()

        assert count == 3
        assert len(fetches) == 2
        assert fetches[0] is None

    def test_a_range_refresh_runs_again_from_its_cursor(self, owner, stub_provider, pool, committed_sessions, storage):
        stub_provider.link(owner.id)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        chunk = timedelta(days=30)
        with committed_sessions() as db:
            lost = stage_job(
                db,
                owner.id,
                kind=_Kind.REFRESH,
                status="processing",
                provider="stub",
                window_start=start,
                window_end=start + 3 * chunk,
            )
            db.execute(
                update(ingestion_models.ActivityIngestionJob)
                .where(ingestion_models.ActivityIngestionJob.id == lost.id)
                .values(cursor=(start + chunk).isoformat())
            )
            db.commit()

        count = _resume(storage)
        pool.drain()

        assert count == 1
        assert [call_start for _user, call_start, _end in stub_provider.calls] == [start + chunk, start + 2 * chunk]
        assert read_job(committed_sessions, lost.id).status == "completed"

    def test_a_range_refresh_the_full_pool_turns_away_is_failed(self, owner, storage, committed_sessions, monkeypatch):
        release = threading.Event()
        full = core_local_pool.BoundedPool("full", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", full)
        full.submit(release.wait, 10)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        with committed_sessions() as db:
            lost = stage_job(
                db,
                owner.id,
                kind=_Kind.REFRESH,
                provider="stub",
                window_start=start,
                window_end=start + timedelta(days=3),
            )
            db.commit()
        try:
            count = _resume(storage)
        finally:
            release.set()
            full.shutdown(wait=True)

        row = read_job(committed_sessions, lost.id)
        assert (count, row.status, row.error_code) == (0, "failed", "processing_failed")

    def test_a_deferred_range_refresh_is_left_for_the_redispatch(self, owner, storage, pool, committed_sessions):
        start = datetime(2026, 1, 1, tzinfo=UTC)
        with committed_sessions() as db:
            waiting = stage_job(
                db,
                owner.id,
                kind=_Kind.REFRESH,
                status="deferred",
                provider="stub",
                window_start=start,
                window_end=start + timedelta(days=3),
                retry_after=datetime.now(UTC) + timedelta(hours=1),
            )
            db.commit()

        assert _resume(storage) == 0
        assert read_job(committed_sessions, waiting.id).status == "deferred"
        assert pool.futures == []

    def test_a_folder_import_that_was_still_being_packed_is_failed(self, owner, storage, pool, committed_sessions):
        with committed_sessions() as db:
            packing = stage_job(db, owner.id, kind=_Kind.BULK_IMPORT, import_source="generic")
            db.commit()

        count = _resume(storage)

        row = read_job(committed_sessions, packing.id)
        assert (count, row.status, row.error_code) == (0, "failed", "processing_failed")

    def test_finished_and_refresh_jobs_are_not_run_again(self, owner, storage, pool, committed_sessions):
        with committed_sessions() as db:
            done = stage_job(db, owner.id, status="completed")
            refresh = stage_job(db, owner.id, kind=_Kind.REFRESH)
            db.commit()

        assert _resume(storage) == 0
        assert read_job(committed_sessions, done.id).status == "completed"
        assert read_job(committed_sessions, refresh.id).status == "pending"

    def test_a_job_the_full_pool_turns_away_is_failed_without_stopping_the_others(
        self, owner, storage, committed_sessions, monkeypatch
    ):
        stage_blob(storage, "one.gpx", activity_gpx())
        stage_blob(storage, "two.gpx", activity_gpx())
        release = threading.Event()
        full = core_local_pool.BoundedPool("full", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", full)
        full.submit(release.wait, 10)
        with committed_sessions() as db:
            first = stage_job(db, owner.id, staged_key="one.gpx")
            second = stage_job(db, owner.id, staged_key="two.gpx")
            db.commit()
        try:
            count = _resume(storage)
        finally:
            release.set()
            full.shutdown(wait=True)

        assert count == 0
        assert {read_job(committed_sessions, job.id).status for job in (first, second)} == {"failed"}

    @pytest.mark.parametrize("status", ["pending", "processing"])
    def test_a_durable_worker_keeps_its_leased_jobs(self, owner, storage, committed_sessions, monkeypatch, status):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        with committed_sessions() as db:
            job = stage_job(db, owner.id, status=status, staged_key="a.gpx")
            db.commit()

        assert _resume(storage) == 0
        assert read_job(committed_sessions, job.id).status == status

    def test_a_sibling_web_workers_jobs_are_left_alone(self, owner, storage, committed_sessions, monkeypatch):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 2)
        with committed_sessions() as db:
            job = stage_job(db, owner.id, status="processing", staged_key="a.gpx")
            db.commit()

        assert _resume(storage) == 0
        assert read_job(committed_sessions, job.id).status == "processing"


class TestNoSessionAcrossAProviderCall:
    def test_the_probe_sees_a_session_that_is_inside_a_transaction(self, committed_sessions, storage):
        probe = ConnectionProbe(storage, ())

        with committed_sessions() as db:
            db.execute(text("SELECT 1"))
            assert probe.open_sessions() == 1
        assert probe.open_sessions() == 0

    def test_a_refresh_holds_no_database_session_while_the_providers_run(
        self, owner, stub_provider, committed_sessions, storage
    ):
        probe = ConnectionProbe(storage, ())
        seen: list[int] = []
        stub_provider.on_fetch = lambda: seen.append(probe.open_sessions())
        stub_provider.link(owner.id)
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH)
            db.commit()

        ingestion_service.run_refresh_job(job.id, storage)

        assert seen == [0]
        assert read_job(committed_sessions, job.id).status == "completed"


class TestTheStartupPassAsStartupRunsIt:
    def test_resumes_the_lost_uploads_on_the_pool_without_waiting_for_them(
        self, owner, pool, storage, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 1)
        stage_blob(storage, "one.gpx", activity_gpx())
        with committed_sessions() as db:
            job = stage_job(db, owner.id, staged_key="one.gpx")
            db.commit()

        scheduled_jobs.resume_orphaned_local_jobs()
        pool.drain()

        assert read_job(committed_sessions, job.id).status == "completed"

    def test_fails_the_refreshes_the_lost_pool_held(self, owner, committed_sessions, monkeypatch):
        monkeypatch.setattr(core_config.settings, "WEB_WORKERS", 1)
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=_Kind.REFRESH, status="processing")
            db.commit()

        scheduled_jobs.fail_orphaned_local_refreshes()

        assert read_job(committed_sessions, job.id).status == "failed"
