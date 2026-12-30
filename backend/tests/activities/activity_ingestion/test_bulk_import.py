"""A bulk import works through a ZIP of activity files as one job, through the real route, pool, storage and database.

A client posts a real archive (or asks for its server-side folder to be imported); the archive is staged in the
platform storage and one job row tracks it. The local profile runs the whole import on the in-process pool; the durable
profile works it in batches that a worker's handler runs, each continuing the same job.
"""

import gzip
import io
import logging
import os
import socket
import stat
import struct
import tempfile
import threading
import tracemalloc
import uuid
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import jasil.audit as jasil_audit
import jasil.audit.models as audit_models
import jasil.jobs.registry as jobs_registry
import pytest
from jasil.jobs import ContinueJob
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import select, update

import core.config as core_config
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.local_pool as core_local_pool
import modules.activities.activity_ingestion.audit_actions as ingestion_audit_actions
import modules.activities.activity_ingestion.background as ingestion_background
import modules.activities.activity_ingestion.bulk_import_service as bulk
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.pipeline_service as ingestion_pipeline_service
import modules.activities.activity_ingestion.service as ingestion_service
import modules.activities.activity_ingestion.subscribers as ingestion_subscribers
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.strava.constants as strava_constants
from tests._factories.garmin import EMPTY_GPX, activity_gpx
from tests._factories.ingestion import (
    activities_of,
    activity_tcx,
    all_jobs,
    archive_of,
    fit_file,
    queued_events,
    read_job,
    release_staged_row_once,
    stage_blob,
    stage_job,
    staged_keys,
)
from tests._factories.profile import FaultyStorage
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import limit_account
from tests.activities.activity_file_import import fit_files

_API = core_config.ROOT_PATH
_BULK = f"{_API}/activities/bulk-import"
_ERRORS = ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA
_Kind = ingestion_constants.IngestionJobKind
_START = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


def _ride(day: int, *, name: str = "Ride") -> bytes:
    """A GPX file of a ride on a given day of March 2026, distinct from every other day's."""
    return activity_gpx(start=_START + timedelta(days=day), name=name)


def _import(user, members: dict[str, bytes], *, source: str | None = None, key: str | None = None):
    params = {"source": source} if source else {}
    headers = {"Idempotency-Key": f'"{key}"'} if key else {}
    return user.client.post(_BULK, files={"file": ("export.zip", archive_of(members))}, params=params, headers=headers)


def _drop_folder(user_id: uuid.UUID, files: dict[str, bytes]) -> Path:
    folder = Path(core_config.bulk_import_dir_for(user_id))
    _put(folder, files)
    return folder


def _put(folder: Path, files: dict[str, bytes]) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def _audit_rows(
    sessions, action: jasil_audit.AuditAction = ingestion_audit_actions.IMPORT_REQUEST
) -> list[audit_models.AuditLog]:
    with sessions() as db:
        return list(db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == action.id)))


def _refusal(sessions, outcome: str, reason: str, *, source: str, fmt: str | None = "generic") -> None:
    """Assert the one row a refused request left: its outcome, its reason and no name."""
    (entry,) = _audit_rows(sessions)
    assert entry.outcome == outcome
    assert entry.details == {"source": source, "file_count": None, "format": fmt, "reason": reason}
    assert entry.target_id is None


def _handler():
    return jobs_registry.registry.get(ingestion_subscribers.BULK_IMPORT_SUBSCRIBER_ID)


class TestAnImportedArchive:
    def test_imports_every_activity_file_and_consumes_the_archive(self, me, pool, committed_sessions, storage):
        response = _import(
            me,
            {
                "rides/a.gpx": _ride(1),
                "rides/b.tcx": activity_tcx(start=_START + timedelta(days=2)),
                "c.fit": fit_file(start=_START + timedelta(days=3)),
                "readme.txt": b"not an activity",
            },
        )
        pool.drain()

        assert response.status_code == 202, response.text
        assert response.json()["files_total"] == 3
        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.import_source, row.files_done, row.files_failed) == ("completed", "generic", 3, 0)
        assert row.staged_key is None
        assert len(activities_of(committed_sessions, me.user.id)) == 3
        assert staged_keys(storage) == []
        assert not os.listdir(core_config.FILES_UPLOAD_INCOMING_DIR)

    def test_each_activity_has_a_file_source_that_arrived_by_bulk_import(self, me, pool, committed_sessions):
        _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        (activity,) = activities_of(committed_sessions, me.user.id)
        assert [(source.kind, source.channel) for source in activity.sources] == [("file", "bulk_import")]

    def test_a_bad_file_is_counted_failed_and_kept_without_stopping_the_rest(
        self, me, pool, committed_sessions, storage, caplog
    ):
        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            response = _import(me, {"a.gpx": _ride(1), "bad.gpx": EMPTY_GPX, "c.gpx": _ride(3)})
            pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_failed) == ("completed", 2, 1)
        assert len(activities_of(committed_sessions, me.user.id)) == 2
        kept = f"{ingestion_constants.bulk_import_error_prefix(me.user.id)}{row.id}/bad.gpx"
        assert storage.get(_ERRORS, kept) == EMPTY_GPX
        refusals = [record for record in caplog.records if "could not be imported" in record.getMessage()]
        assert [record.levelno for record in refusals] == [logging.WARNING], "a user's bad file is no error"
        assert refusals[0].exc_info is None

    def test_a_file_name_repeated_in_two_folders_is_imported_twice(self, me, pool, committed_sessions):
        _import(me, {"2023/ride.gpx": _ride(1), "2024/ride.gpx": _ride(2)})
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 2

    def test_the_same_content_twice_is_stored_once_but_both_files_count_as_done(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "copy/a.gpx": _ride(1)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_failed) == (2, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    def test_tells_the_owner_after_the_outcome_is_committed(self, me, pool, committed_sessions, hints):
        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        assert [hint["message"] for _key, hint in hints] == ["JOB_STATUS_CHANGED"]
        assert read_job(committed_sessions, uuid.UUID(response.json()["id"])).status == "completed"

    def test_is_audited_with_its_file_count(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "nested/b.gpx": _ride(2), "readme.txt": b"z"})
        pool.drain()

        (entry,) = _audit_rows(committed_sessions)
        assert (entry.target_type, entry.target_id, entry.target_owner_id) == (
            "activity_ingestion_job",
            response.json()["id"],
            str(me.user.id),
        )
        assert entry.details == {"source": "archive", "file_count": 2, "format": "generic", "reason": None}

    def test_a_storage_outage_fails_the_job_and_drops_the_archive_since_nothing_retries(
        self, me, pool, committed_sessions, storage, break_storage
    ):
        break_storage(open_stream=StorageBackendUnavailableError("storage is down"))

        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert activities_of(committed_sessions, me.user.id) == []

    def test_a_file_whose_staged_row_is_released_is_counted_failed_since_nothing_retries(
        self, me, pool, committed_sessions, monkeypatch
    ):
        release_staged_row_once(monkeypatch)

        response = _import(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_failed) == ("completed", 1, 1)


class TestARefusedArchive:
    def test_one_with_nothing_importable_is_refused_before_a_job_exists(self, me, pool, committed_sessions, storage):
        response = _import(me, {"notes.txt": b"x"})

        assert response.status_code == 400
        assert all_jobs(committed_sessions) == []
        assert staged_keys(storage) == []
        assert not os.listdir(core_config.FILES_UPLOAD_INCOMING_DIR)
        _refusal(committed_sessions, "failure", "no_importable_files", source="archive")

    def test_one_with_nothing_importable_says_so_in_its_problem_type(self, me, pool, committed_sessions):
        response = _import(me, {"notes.txt": b"x"})

        assert response.json()["type"] == "urn:endurain:error:no-importable-files"

    def test_a_layout_the_format_refuses_is_refused_before_a_job_exists_with_the_formats_problem_type(
        self, me, providers, pool, committed_sessions, storage
    ):
        ingestion_integration.register_bulk_import_format(_acme_format_checking(_refuse_without_manifest))

        response = _import(me, {"activities/a.gpx": _ride(1)}, source="acme")

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:missing-manifest"
        assert response.json()["detail"] == "The export has no manifest"
        assert all_jobs(committed_sessions) == []
        assert staged_keys(storage) == []
        assert not os.listdir(core_config.FILES_UPLOAD_INCOMING_DIR)

    def test_the_check_sees_every_member_name_and_an_archive_it_accepts_is_imported(
        self, me, providers, pool, committed_sessions
    ):
        seen: list[list[str]] = []

        def check(names) -> None:
            seen.append(sorted(names))

        ingestion_integration.register_bulk_import_format(_acme_format_checking(check))

        response = _import(me, {"manifest.csv": b"m", "activities/a.gpx": _ride(1)}, source="acme")
        pool.drain()

        assert response.status_code == 202
        assert seen == [["activities/a.gpx", "manifest.csv"]]

    def test_the_check_runs_before_the_nothing_importable_refusal(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(_acme_format_checking(_refuse_without_manifest))

        response = _import(me, {"notes.txt": b"x"}, source="acme")

        assert response.json()["type"] == "urn:endurain:error:missing-manifest"

    def test_a_format_without_a_check_refuses_nothing_on_layout(self, me, pool, committed_sessions):
        assert bulk.resolve_format("generic").check_layout is None

    def test_only_a_zip_is_accepted(self, me, pool, committed_sessions):
        response = me.client.post(_BULK, files={"file": ("ride.fit", fit_file())})

        assert response.status_code in (400, 415)
        assert all_jobs(committed_sessions) == []

    def test_an_unknown_source_is_refused(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1)}, source="polar")

        assert response.status_code == 400
        assert all_jobs(committed_sessions) == []

    def test_a_full_pool_refuses_it_before_anything_is_staged(self, me, committed_sessions, storage, monkeypatch):
        release = threading.Event()
        full = core_local_pool.BoundedPool("full", workers=1, max_pending=1)
        monkeypatch.setattr(ingestion_background, "_pool", full)
        full.submit(release.wait, 10)
        try:
            response = _import(me, {"a.gpx": _ride(1)})
        finally:
            release.set()
            full.shutdown(wait=True)

        assert response.status_code == 503
        assert all_jobs(committed_sessions) == []
        assert staged_keys(storage) == []


class TestASecondImport:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """The first import stays pending, so the second meets it."""

    def test_while_one_runs_is_a_conflict_that_names_the_running_job_and_is_audited_once(
        self, me, committed_sessions, storage
    ):
        first = _import(me, {"a.gpx": _ride(1)})

        second = _import(me, {"b.gpx": _ride(2)})

        assert second.status_code == 409
        assert second.headers["Content-Location"] == f"{_API}/jobs/{first.json()['id']}"
        assert second.json()["job_id"] == first.json()["id"]
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1
        assert sorted(entry.outcome for entry in _audit_rows(committed_sessions)) == ["denied", "success"]
        refusal = next(entry for entry in _audit_rows(committed_sessions) if entry.outcome == "denied")
        assert refusal.details == {
            "source": "archive",
            "file_count": None,
            "format": "generic",
            "reason": "already_running",
        }

    def test_is_allowed_once_the_first_finished(self, me, committed_sessions):
        first = _import(me, {"a.gpx": _ride(1)})
        event = queued_events(committed_sessions)[0]
        _handler()(event)

        second = _import(me, {"b.gpx": _ride(2)})

        assert (first.status_code, second.status_code) == (202, 202)

    def test_the_database_decides_when_requests_race_the_check(self, me, committed_sessions, storage):
        barrier = threading.Barrier(4)
        responses: list = []

        def send(index: int) -> None:
            barrier.wait()
            responses.append(_import(me, {f"{index}.gpx": _ride(index)}))

        threads = [threading.Thread(target=send, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        statuses = sorted(response.status_code for response in responses)
        winner = next(response for response in responses if response.status_code == 202)
        assert statuses == [202, 409, 409, 409]
        assert all(
            response.json()["job_id"] == winner.json()["id"] for response in responses if response.status_code == 409
        )
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1, "the losers' staged archives did not stay behind"


class TestAnIdempotencyKey:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Nothing runs the jobs, so a repeated request leaves a trace."""

    def test_is_stored_with_a_fingerprint_of_the_archive_and_its_source(self, me, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1)}, key="k-1")

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.idempotency_key == "k-1"
        assert len(row.request_fingerprint) == 64

    def test_without_one_nothing_is_stored(self, me, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1)})

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.idempotency_key, row.request_fingerprint) == (None, None)

    def test_a_replay_returns_the_original_job_without_staging_or_queueing_again(self, me, committed_sessions, storage):
        first = _import(me, {"a.gpx": _ride(1)}, key="k-2")
        replay = _import(me, {"a.gpx": _ride(1)}, key="k-2")

        assert replay.status_code == 202
        assert replay.json()["id"] == first.json()["id"]
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1
        assert len(queued_events(committed_sessions)) == 1

    def test_a_replay_of_a_finished_import_returns_it_in_its_current_state(self, me, committed_sessions):
        first = _import(me, {"a.gpx": _ride(1)}, key="k-3")
        _handler()(queued_events(committed_sessions)[0])

        replay = _import(me, {"a.gpx": _ride(1)}, key="k-3")

        assert replay.status_code == 202, replay.text
        assert replay.json()["id"] == first.json()["id"]
        assert replay.json()["status"] == "succeeded"

    def test_the_same_key_with_a_different_archive_is_refused(self, me, committed_sessions, storage):
        _import(me, {"a.gpx": _ride(1)}, key="k-4")

        reused = _import(me, {"a.gpx": _ride(2)}, key="k-4")

        assert reused.status_code == 422
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1

    def test_the_same_archive_read_as_another_source_is_another_request(self, me, committed_sessions, providers):
        ingestion_integration.register_bulk_import_format(
            _acme_format(lambda user_id, _read, _names: _plain_source(user_id))
        )
        _import(me, {"a.gpx": _ride(1)}, key="k-5")

        other_source = _import(me, {"a.gpx": _ride(1)}, source="acme", key="k-5")

        assert other_source.status_code == 422

    def test_a_different_key_while_an_import_runs_is_still_a_conflict(self, me, committed_sessions):
        _import(me, {"a.gpx": _ride(1)}, key="k-6")

        assert _import(me, {"a.gpx": _ride(1)}, key="k-7").status_code == 409

    def test_is_scoped_to_bulk_imports(self, me, committed_sessions):
        upload = me.client.post(
            f"{_API}/activities/upload",
            files={"file": ("ride.gpx", _ride(1))},
            headers={"Idempotency-Key": '"k-8"'},
        )

        imported = _import(me, {"a.gpx": _ride(1)}, key="k-8")

        assert imported.status_code == 202
        assert imported.json()["id"] != upload.json()["id"]

    def test_requests_racing_with_one_key_return_the_winner(self, me, committed_sessions, storage):
        barrier = threading.Barrier(3)
        responses: list = []

        def send() -> None:
            barrier.wait()
            responses.append(_import(me, {"a.gpx": _ride(1)}, key="k-9"))

        threads = [threading.Thread(target=send) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert [response.status_code for response in responses] == [202] * 3
        assert len({response.json()["id"] for response in responses}) == 1
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1

    @pytest.mark.parametrize("first_read", ["get_job_for_idempotency", "get_active_bulk_import_job_id"])
    def test_a_repeat_whose_original_commits_between_its_checks_returns_the_original(
        self, me, committed_sessions, storage, monkeypatch, first_read
    ):
        # The original request runs to completion right after the repeat's first read, whichever read comes first,
        # so its job is committed between the repeat's key lookup and its running-import check.
        originals: list = []

        def read_then_let_the_original_commit(real):
            def read(*args, **kwargs):
                result = real(*args, **kwargs)
                if not originals:
                    originals.append(None)
                    originals[0] = _import(me, {"a.gpx": _ride(1)}, key="k-10")
                return result

            return read

        monkeypatch.setattr(
            bulk.activity_ingestion_crud,
            first_read,
            read_then_let_the_original_commit(getattr(bulk.activity_ingestion_crud, first_read)),
        )

        repeat = _import(me, {"a.gpx": _ride(1)}, key="k-10")

        [original] = originals
        assert (original.status_code, repeat.status_code) == (202, 202), repeat.text
        assert repeat.json()["id"] == original.json()["id"]
        assert len(all_jobs(committed_sessions)) == 1
        assert len(staged_keys(storage)) == 1


def _plain_source(user_id):
    return ingestion_contracts.BulkImportSource(user_id=user_id)


def _acme_format(build_source) -> ingestion_contracts.BulkImportFormat:
    return ingestion_contracts.BulkImportFormat(
        name="acme",
        is_activity_member=lambda name: name.startswith("activities/") and name.endswith(".gpx"),
        is_export_member=lambda name: True,
        drop_directory=lambda user_id: f"{core_config.FILES_BULK_IMPORT_DIR}/acme/{user_id}",
        build_source=build_source,
    )


def _acme_format_checking(check_layout) -> ingestion_contracts.BulkImportFormat:
    return replace(_acme_format(lambda user_id, *_args: _plain_source(user_id)), check_layout=check_layout)


def _refuse_without_manifest(names) -> None:
    if "manifest.csv" not in names:
        raise core_exceptions.MissingManifestError("The export has no manifest")


def _refuse_in_folder(names) -> None:
    raise core_exceptions.ExportInFolderError("The export is inside a folder")


def _no_activity(name: str) -> dict:
    """The failed file a job names for a file without an activity."""
    return {"name": name, "reason": "no_activities_found"}


class TestHonestCounts:
    """A job says how many files added something, which were already stored, and which failed."""

    def _job(self, me, response) -> dict:
        return me.client.get(f"{_API}/jobs/{response.json()['id']}").json()

    def test_a_fresh_import_counts_every_file_imported_and_none_skipped(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_skipped, row.files_failed, row.failed_files) == (2, 0, 0, [])

    def test_a_format_that_imports_no_gear_counts_none(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        job = self._job(me, response)
        counts = ("gear_created", "gear_skipped", "components_created", "components_skipped")
        assert (job["status"], [job[name] for name in counts]) == ("succeeded", [None] * 4)

    def test_running_the_same_archive_again_counts_every_file_skipped(self, me, pool, committed_sessions):
        members = {"a.gpx": _ride(1), "b.gpx": _ride(2), "c.gpx": _ride(3)}
        _import(me, members)
        pool.drain()

        response = _import(me, members)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_total, row.files_done, row.files_skipped, row.files_failed) == (3, 3, 3, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 3

    def test_a_file_with_something_new_is_imported_while_the_stored_ones_are_skipped(
        self, me, pool, committed_sessions
    ):
        _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        response = _import(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_skipped) == (2, 1)

    def test_a_failed_file_is_named_by_its_base_name(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "deep/folder/bad.gpx": EMPTY_GPX, "z.gpx": EMPTY_GPX})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_failed, row.failed_files) == (
            1,
            2,
            [_no_activity("bad.gpx"), _no_activity("z.gpx")],
        )
        job = self._job(me, response)
        assert (job["files_skipped"], job["failed_files"]) == (0, [_no_activity("bad.gpx"), _no_activity("z.gpx")])

    def test_only_the_first_failures_are_named_but_all_are_counted(self, me, pool, committed_sessions, monkeypatch):
        monkeypatch.setattr(bulk, "_MAX_FAILED_FILES", 3)
        response = _import(me, {f"bad{number}.gpx": EMPTY_GPX for number in range(5)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.files_failed == 5
        assert row.failed_files == [_no_activity(f"bad{number}.gpx") for number in range(3)]

    def test_a_hundred_failures_are_named_by_default(self):
        assert bulk._MAX_FAILED_FILES == 100

    def test_a_name_is_cut_to_the_length_of_a_file_name(self, me, pool, committed_sessions, monkeypatch):
        assert bulk._MAX_FAILED_FILE_NAME_LENGTH == 255
        monkeypatch.setattr(bulk, "_MAX_FAILED_FILE_NAME_LENGTH", 8)
        response = _import(me, {"folder/a-long-name.gpx": EMPTY_GPX})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.failed_files == [_no_activity("a-long-n")]


class TestFailureReasons:
    """A job says why each file failed, in a closed set of reasons and never in the server's own words."""

    @pytest.mark.parametrize(
        ("name", "content", "reason"),
        [
            ("empty.gpx", EMPTY_GPX, "no_activities_found"),
            ("damaged.gpx", b"<?xml version='1.0'?><gpx><trk>", "invalid_file"),
            ("not_a_fit.fit", b"not a FIT file" * 9, "invalid_file"),
            ("not_a_fit.fit.gz", gzip.compress(b"not a FIT file" * 9), "invalid_file"),
            ("notes.txt.gz", gzip.compress(b"a note"), "unsupported_format"),
        ],
    )
    def test_a_file_the_import_refuses_says_why(self, me, pool, name, content, reason):
        response = _import(me, {"a.gpx": _ride(1), name: content})
        pool.drain()

        job = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert (job["status"], job["files_done"]) == ("succeeded", 1)
        assert job["failed_files"] == [{"name": name, "reason": reason}]

    def test_a_file_whose_bytes_in_the_archive_are_damaged_is_an_invalid_file(self, me, pool, monkeypatch):
        def unreadable(self, name, destination):
            raise zipfile.BadZipFile("Bad CRC-32 for file")

        monkeypatch.setattr(core_file_uploads.ZipArchive, "copy", unreadable)
        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        job = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert job["failed_files"] == [{"name": "a.gpx", "reason": "invalid_file"}]

    @pytest.mark.parametrize("error", [RuntimeError("/srv/secret"), core_exceptions.ProcessingError("/srv/secret")])
    def test_any_other_failure_is_told_apart_without_its_text(self, me, pool, monkeypatch, error):
        def failing(*args, **kwargs):
            raise error

        monkeypatch.setattr(ingestion_pipeline_service, "store_activities_from_file", failing)
        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        read = me.client.get(f"{_API}/jobs/{response.json()['id']}")
        assert read.json()["failed_files"] == [{"name": "a.gpx", "reason": "processing_failed"}]
        assert "secret" not in read.text


class TestCountsAcrossBatches:
    """The skipped count and the failed names are checkpointed and resumed with the cursor."""

    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Every test here runs on the durable profile."""

    def test_they_survive_a_checkpoint_and_the_resume(self, me, committed_sessions, monkeypatch):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 2)
        first = uuid.UUID(_import(me, {"a.gpx": _ride(1), "c.gpx": _ride(3)}).json()["id"])
        _handler()(queued_events(committed_sessions)[0])
        assert read_job(committed_sessions, first).status == "completed"

        members = {"a.gpx": _ride(1), "b.gpx": EMPTY_GPX, "c.gpx": _ride(3), "d.gpx": _ride(4), "e.gpx": EMPTY_GPX}
        job_id = uuid.UUID(_import(me, members).json()["id"])
        event = queued_events(committed_sessions)[-1]

        with pytest.raises(ContinueJob):
            _handler()(event)
        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.files_skipped, row.files_failed, row.failed_files) == (
            1,
            1,
            1,
            [_no_activity("b.gpx")],
        )

        with pytest.raises(ContinueJob):
            _handler()(event)
        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.files_skipped, row.files_failed, row.failed_files) == (
            3,
            2,
            1,
            [_no_activity("b.gpx")],
        )

        _handler()(event)
        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.files_skipped, row.files_failed, row.failed_files) == (
            "completed",
            3,
            2,
            2,
            [_no_activity("b.gpx"), _no_activity("e.gpx")],
        )


class TestInBatches:
    """On the durable profile a batch stops at its budget, records its cursor and asks for the next one."""

    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Every test here runs on the durable profile."""

    def _accept(self, me, members) -> uuid.UUID:
        return uuid.UUID(_import(me, members).json()["id"])

    def test_a_batch_stops_at_its_budget_and_asks_for_the_next_one(self, me, committed_sessions, storage, monkeypatch):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 2)
        job_id = self._accept(me, {f"{name}.gpx": _ride(day) for day, name in enumerate("abcde", 1)})
        events_before = len(queued_events(committed_sessions))

        with pytest.raises(ContinueJob):
            _handler()(queued_events(committed_sessions)[0])

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.cursor) == ("pending", 2, "b.gpx")
        assert len(queued_events(committed_sessions)) == events_before, "the same job runs the next batch"
        assert len(staged_keys(storage)) == 1

    def test_a_batch_past_the_shared_pass_deadline_stops_after_one_file_so_the_job_always_advances(
        self, me, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(core_config, "durable_pass_seconds", lambda: 0.0)
        job_id = self._accept(me, {f"{name}.gpx": _ride(day) for day, name in enumerate("ab", 1)})

        with pytest.raises(ContinueJob):
            _handler()(queued_events(committed_sessions)[0])

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.cursor) == ("pending", 1, "a.gpx")

    def test_the_batches_import_each_file_once_in_order_and_the_last_one_finishes(
        self, me, committed_sessions, storage, monkeypatch
    ):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 2)
        job_id = self._accept(me, {f"{name}.gpx": _ride(day) for day, name in enumerate("abcde", 1)})
        event = queued_events(committed_sessions)[0]

        results = []
        for _ in range(3):
            try:
                _handler()(event)
                results.append("finished")
            except ContinueJob:
                results.append("continue")

        row = read_job(committed_sessions, job_id)
        assert results == ["continue", "continue", "finished"]
        assert (row.status, row.files_done, row.files_failed) == ("completed", 5, 0)
        assert [activity.start_time for activity in activities_of(committed_sessions, me.user.id)] == sorted(
            activity.start_time for activity in activities_of(committed_sessions, me.user.id)
        )
        assert len(activities_of(committed_sessions, me.user.id)) == 5
        assert staged_keys(storage) == []

    def test_a_repeated_continuation_of_a_finished_import_does_nothing(self, me, committed_sessions):
        job_id = self._accept(me, {"a.gpx": _ride(1)})
        event = queued_events(committed_sessions)[0]
        _handler()(event)

        _handler()(event)

        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert read_job(committed_sessions, job_id).files_done == 1

    def test_a_member_stored_with_a_backslash_name_is_imported_under_its_normalised_name(self, me, committed_sessions):
        job_id = self._accept(me, {"a\\b.gpx": _ride(1), "c.gpx": _ride(2)})

        _handler()(queued_events(committed_sessions)[0])

        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.files_failed, row.cursor) == (2, 0, "c.gpx")

    def test_an_outage_is_left_for_the_retry_which_resumes_without_counting_a_file_twice(
        self, me, committed_sessions, storage, isolation
    ):
        job_id = self._accept(me, {"a.gpx": _ride(1), "b.gpx": _ride(2), "c.gpx": _ride(3)})
        down = FaultyStorage(storage, faults={"save": StorageBackendUnavailableError("storage is down")})

        with pytest.raises(StorageBackendUnavailableError):
            bulk.run_bulk_import_job(job_id, down, isolation)

        assert read_job(committed_sessions, job_id).status == "pending", "released for the retry to claim"
        assert bulk.run_bulk_import_job(job_id, storage, isolation) is False
        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.files_failed) == ("completed", 3, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 3

    def test_a_file_whose_staged_row_is_released_is_left_for_the_retry_which_imports_it(
        self, me, committed_sessions, storage, isolation, monkeypatch
    ):
        job_id = self._accept(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        release_staged_row_once(monkeypatch)

        with pytest.raises(core_exceptions.StagedFileReleasedError):
            bulk.run_bulk_import_job(job_id, storage, isolation)

        assert read_job(committed_sessions, job_id).status == "pending", "released for the retry to claim"
        assert bulk.run_bulk_import_job(job_id, storage, isolation) is False
        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.files_failed) == ("completed", 2, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 2

    def test_a_failed_file_that_cannot_be_kept_does_not_stop_the_batch(
        self, me, committed_sessions, storage, isolation, caplog
    ):
        job_id = self._accept(me, {"a.gpx": EMPTY_GPX, "b.gpx": _ride(2)})

        class _KeepingFails(FaultyStorage):
            def __getattr__(self, name):
                if name == "save_stream":

                    def refuse(area, key, handle):
                        if area == _ERRORS:
                            raise StorageBackendUnavailableError("error area is down")
                        return self.inner.save_stream(area, key, handle)

                    return refuse
                return super().__getattr__(name)

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.run_bulk_import_job(job_id, _KeepingFails(storage), isolation)

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_done, row.files_failed) == ("completed", 1, 1)
        assert any("could not keep a failed file" in record.getMessage() for record in caplog.records)

    def test_an_internal_failure_of_a_file_is_an_error_with_a_traceback_and_the_file_is_counted_failed(
        self, me, committed_sessions, storage, isolation, caplog
    ):
        job_id = self._accept(me, {"a.gpx": _ride(1)})
        broken = FaultyStorage(storage, faults={"save": OSError("disk full")})

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.run_bulk_import_job(job_id, broken, isolation)

        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.files_failed) == (0, 1)
        failure = next(record for record in caplog.records if "could not be imported" in record.getMessage())
        assert failure.levelno == logging.ERROR
        assert failure.exc_info is not None


class TestABatchWhoseClaimWasTakenOver:
    """A batch whose lease expired and whose job another worker claimed stops without writing to the job."""

    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """A worker runs these, as the handler does."""

    @staticmethod
    def _taken_over_at_the_first_file(monkeypatch, sessions, job_id: uuid.UUID, import_member=None) -> list[str]:
        """Let another worker claim the job while the batch imports its first file; return the files reached."""
        reached: list[str] = []
        imported = import_member or bulk._import_member

        def import_after_losing_the_claim(archive, member, *args, **kwargs):
            if not reached:
                with sessions() as db:
                    assert bulk.activity_ingestion_crud.mark_processing(job_id, db, lease=timedelta(minutes=-5))
                    db.commit()
            reached.append(member.name)
            return imported(archive, member, *args, **kwargs)

        monkeypatch.setattr(bulk, "_import_member", import_after_losing_the_claim)
        return reached

    @pytest.mark.parametrize(
        ("members", "budget"),
        [
            pytest.param({"a.gpx": _ride(1), "b.gpx": _ride(2)}, {"_PROGRESS_EVERY_FILES": 1}, id="progress"),
            pytest.param({"a.gpx": _ride(1), "b.gpx": _ride(2)}, {"_BATCH_MAX_FILES": 1}, id="checkpoint"),
            pytest.param({"a.gpx": _ride(1)}, {}, id="complete"),
        ],
    )
    def test_the_stale_batch_stops_and_leaves_the_new_owners_state_and_archive(
        self, me, committed_sessions, storage, isolation, hints, monkeypatch, members, budget
    ):
        job_id = uuid.UUID(_import(me, members).json()["id"])
        for name, value in budget.items():
            monkeypatch.setattr(bulk, name, value)
        reached = self._taken_over_at_the_first_file(monkeypatch, committed_sessions, job_id)

        assert bulk.run_bulk_import_job(job_id, storage, isolation) is False

        row = read_job(committed_sessions, job_id)
        assert reached == ["a.gpx"]
        assert (row.status, row.cursor, row.files_done, row.files_failed) == ("processing", None, 0, 0)
        assert len(staged_keys(storage)) == 1
        assert hints == []

    def test_a_stale_batch_that_fails_does_not_release_the_new_owners_claim(
        self, me, committed_sessions, storage, isolation, monkeypatch
    ):
        job_id = uuid.UUID(_import(me, {"a.gpx": _ride(1)}).json()["id"])

        def outage(*_args, **_kwargs):
            raise StorageBackendUnavailableError("storage is down")

        self._taken_over_at_the_first_file(monkeypatch, committed_sessions, job_id, import_member=outage)

        assert bulk.run_bulk_import_job(job_id, storage, isolation) is False

        assert read_job(committed_sessions, job_id).status == "processing"


class TestAProviderFormat:
    def _import(self, me, committed_sessions, members, build_source):
        ingestion_integration.register_bulk_import_format(_acme_format(build_source))
        return _import(me, members, source="acme")

    def test_only_the_formats_activity_members_are_imported_and_it_can_read_the_rest(
        self, me, providers, pool, committed_sessions
    ):
        read: dict[str, object] = {}

        def build_source(user_id, read_member, member_names):
            read["manifest"] = read_member("manifest.csv", 1024)
            read["missing"] = read_member("nope", 1024)
            read["names"] = sorted(member_names)
            return _plain_source(user_id)

        response = self._import(
            me,
            committed_sessions,
            {"manifest.csv": b"m", "activities/a.gpx": _ride(1), "media/p.jpg": b"2", "b.gpx": _ride(2)},
            build_source,
        )
        pool.drain()

        assert response.json()["files_total"] == 1
        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert read == {
            "manifest": b"m",
            "missing": None,
            "names": ["activities/a.gpx", "b.gpx", "manifest.csv", "media/p.jpg"],
        }

    def test_a_file_the_format_leaves_out_is_done_and_skipped(self, me, providers, pool, committed_sessions):
        class _LeavesOutB(ingestion_contracts.BulkImportSource):
            def should_import(self, activity, activity_metadata, *, activities_in_file):
                return activity.name != "Skipped"

        response = self._import(
            me,
            committed_sessions,
            {"activities/a.gpx": _ride(1), "activities/b.gpx": _ride(2, name="Skipped")},
            lambda user_id, *_args: _LeavesOutB(user_id=user_id),
        )
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_skipped, row.files_failed) == (2, 1, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    def test_an_archive_without_the_manifest_fails_the_job_as_missing_manifest(
        self, me, providers, pool, committed_sessions, storage
    ):
        def build_source(*_args):
            raise core_exceptions.MissingManifestError("The export has no manifest")

        response = self._import(me, committed_sessions, {"activities/a.gpx": _ride(1)}, build_source)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code, row.staged_key) == ("failed", "missing_manifest", None)
        assert staged_keys(storage) == []

    def test_an_archive_that_is_not_a_valid_export_fails_the_job_with_a_specific_code(
        self, me, providers, pool, committed_sessions, storage
    ):
        def build_source(*_args):
            raise core_exceptions.InvalidInputError("The export has no manifest")

        response = self._import(me, committed_sessions, {"activities/a.gpx": _ride(1)}, build_source)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code, row.staged_key) == ("failed", "invalid_file", None)
        assert activities_of(committed_sessions, me.user.id) == []
        assert staged_keys(storage) == []


class TestAFolderImport:
    def test_is_packed_staged_imported_and_only_then_consumed(self, me, pool, committed_sessions):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "sub/b.gpx": _ride(2), "notes.txt": b"n"})

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        assert response.status_code == 202, response.text
        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_total) == ("completed", 2, 2)
        assert len(activities_of(committed_sessions, me.user.id)) == 2
        assert not (folder / "a.gpx").exists()
        assert not (folder / "sub" / "b.gpx").exists()
        assert (folder / "notes.txt").exists(), "what is not part of the export is left where it was"

    def test_is_audited_without_a_count_or_a_path(self, me, pool, committed_sessions):
        _drop_folder(me.user.id, {"a.gpx": _ride(1)})

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        (entry,) = _audit_rows(committed_sessions)
        assert entry.target_id == response.json()["id"]
        assert entry.details == {"source": "server_directory", "file_count": None, "format": "generic", "reason": None}

    def test_an_empty_folder_is_refused_before_a_job_exists_and_is_audited_as_a_failure(
        self, me, pool, committed_sessions
    ):
        response = me.client.post(f"{_BULK}/folder")

        assert response.status_code == 400
        assert all_jobs(committed_sessions) == []
        _refusal(committed_sessions, "failure", "no_importable_files", source="server_directory")

    def test_another_users_folder_is_neither_imported_nor_consumed(self, me, make_signed_in, pool, committed_sessions):
        other = make_signed_in()
        mine = _drop_folder(me.user.id, {"mine.gpx": _ride(1)})
        theirs = _drop_folder(other.user.id, {"theirs.gpx": _ride(2)})

        me.client.post(f"{_BULK}/folder")
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert activities_of(committed_sessions, other.user.id) == []
        assert not (mine / "mine.gpx").exists()
        assert (theirs / "theirs.gpx").exists()

    def test_a_symlink_in_the_folder_is_not_packed(self, me, pool, committed_sessions, tmp_path):
        secret = tmp_path / "secret.gpx"
        secret.write_bytes(_ride(5))
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        os.symlink(secret, folder / "link.gpx")

        me.client.post(f"{_BULK}/folder")
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert secret.exists()

    def test_a_folder_over_the_archive_caps_fails_and_leaves_the_users_files_where_they_were(
        self, me, pool, committed_sessions, monkeypatch
    ):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        monkeypatch.setattr(bulk.core_file_uploads, "MAX_ARCHIVE_MEMBERS", 1)

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert sorted(path.name for path in folder.iterdir()) == ["a.gpx", "b.gpx"]

    def test_a_file_the_server_cannot_read_fails_and_leaves_the_users_files_where_they_were(
        self, me, pool, committed_sessions
    ):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        os.chmod(folder / "b.gpx", 0)
        try:
            response = me.client.post(f"{_BULK}/folder")
            pool.drain()
        finally:
            os.chmod(folder / "b.gpx", stat.S_IRUSR | stat.S_IWUSR)

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert (folder / "a.gpx").exists()
        assert (folder / "b.gpx").exists()

    def test_a_failure_staging_leaves_the_users_files_where_they_were(
        self, me, pool, committed_sessions, break_storage
    ):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        break_storage(save_stream=OSError("bucket down"))

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert (folder / "a.gpx").exists()

    def test_a_folder_that_is_not_a_valid_export_fails_and_leaves_the_users_files_where_they_were(
        self, me, providers, pool, committed_sessions, storage
    ):
        def build_source(*_args):
            raise core_exceptions.InvalidInputError("The export has no manifest")

        acme = _acme_format(build_source)
        ingestion_integration.register_bulk_import_format(acme)
        folder = Path(acme.drop_directory(me.user.id))
        (folder / "activities").mkdir(parents=True)
        (folder / "activities" / "a.gpx").write_bytes(_ride(1))

        response = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code, row.staged_key) == ("failed", "invalid_file", None)
        assert (folder / "activities" / "a.gpx").read_bytes() == _ride(1)
        assert activities_of(committed_sessions, me.user.id) == []
        assert staged_keys(storage) == []

    def test_a_folder_without_the_manifest_is_refused_before_a_job_exists_and_keeps_its_files(
        self, me, providers, pool, committed_sessions
    ):
        acme = _acme_format_checking(_refuse_without_manifest)
        ingestion_integration.register_bulk_import_format(acme)
        folder = Path(acme.drop_directory(me.user.id))
        (folder / "activities").mkdir(parents=True)
        (folder / "activities" / "a.gpx").write_bytes(_ride(1))

        response = me.client.post(f"{_BULK}/folder", params={"source": "acme"})

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:missing-manifest"
        assert all_jobs(committed_sessions) == []
        _refusal(committed_sessions, "failure", "missing_manifest", source="server_directory", fmt=None)
        assert (folder / "activities" / "a.gpx").exists()

    def test_a_second_import_while_one_is_running_is_a_conflict(self, me, committed_sessions):
        _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        with committed_sessions() as db:
            running = stage_job(db, me.user.id, kind=_Kind.BULK_IMPORT, status="processing", import_source="generic")
            db.commit()

        response = me.client.post(f"{_BULK}/folder")

        assert response.status_code == 409
        assert response.json()["job_id"] == str(running.id)


class _ChangesTheFolderWhileStaging:
    """A storage that lets another process change the folder after it was packed and before its files are removed.

    Staging the archive is the step between the two, so the change runs when the archive is saved.
    """

    def __init__(self, inner, change) -> None:
        self.inner = inner
        self._change = change

    def __getattr__(self, name: str):
        return getattr(self.inner, name)

    def save_stream(self, *args, **kwargs):
        self._change()
        return self.inner.save_stream(*args, **kwargs)


def _not_removed_warnings(caplog) -> list[logging.LogRecord]:
    return [record for record in caplog.records if "replaced before it could be removed" in record.getMessage()]


class TestAFolderAnotherProcessChanges:
    """The folder may be writable by a less-trusted process: packing it and consuming it never reach outside it."""

    def test_a_file_swapped_for_a_link_after_it_was_listed_is_not_followed(
        self, me, providers, pool, committed_sessions, tmp_path
    ):
        secret = tmp_path / "secret.gpx"
        secret.write_bytes(_ride(5))
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})

        def swap_then_accept(name: str) -> bool:
            # The format's filter runs between listing the folder and opening the file: the swap lands there.
            if name == "b.gpx" and not (folder / "b.gpx").is_symlink():
                (folder / "b.gpx").unlink()
                os.symlink(secret, folder / "b.gpx")
            return True

        ingestion_integration.register_bulk_import_format(
            ingestion_contracts.BulkImportFormat(
                name="acme",
                is_activity_member=bulk.is_activity_file_member,
                is_export_member=swap_then_accept,
                drop_directory=core_config.bulk_import_dir_for,
                build_source=lambda user_id, _read, _names: _plain_source(user_id),
            )
        )

        response = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 1, 1)
        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert (folder / "b.gpx").is_symlink(), "what was not packed is not consumed"
        assert secret.read_bytes() == _ride(5)

    def test_a_hard_linked_file_is_neither_packed_nor_consumed(self, me, pool, committed_sessions):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        outside = folder.parent / "outside.gpx"
        outside.write_bytes(_ride(5))
        os.link(outside, folder / "linked.gpx")

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 1, 1)
        assert len(activities_of(committed_sessions, me.user.id)) == 1
        assert (folder / "linked.gpx").exists()
        assert outside.stat().st_nlink == 2

    def test_a_named_pipe_is_skipped_without_waiting_for_a_writer(self, tmp_path):
        folder = tmp_path / "folder"
        folder.mkdir()
        (folder / "a.gpx").write_bytes(_ride(1))
        os.mkfifo(folder / "pipe.gpx")
        archive_path = tmp_path / "import.zip"
        packed: list = []
        packing = threading.Thread(
            target=bulk._pack_directory,
            args=(str(folder), str(archive_path), bulk.resolve_format("generic"), packed),
            daemon=True,
        )

        packing.start()
        packing.join(timeout=10)

        assert not packing.is_alive(), "opening the pipe waited for a writer"
        with zipfile.ZipFile(archive_path) as archive:
            assert archive.namelist() == ["a.gpx"]

    def test_a_socket_is_skipped_and_the_other_files_are_packed(self):
        # A Unix socket path is limited to about 100 bytes, so the folder is made under a short root.
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="e") as root:
            folder = Path(root) / "f"
            folder.mkdir()
            (folder / "a.gpx").write_bytes(_ride(1))
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(str(folder / "s.gpx"))
                archive_path = Path(root) / "import.zip"
                packed: list = []

                bulk._pack_directory(str(folder), str(archive_path), bulk.resolve_format("generic"), packed)

            with zipfile.ZipFile(archive_path) as archive:
                assert archive.namelist() == ["a.gpx"]

    @pytest.mark.parametrize("mtime", [0, 5_000_000_000], ids=["before-1980", "after-2107"])
    def test_a_file_dated_outside_what_a_zip_stores_is_packed_with_the_nearest_date(self, tmp_path, mtime):
        folder = tmp_path / "folder"
        folder.mkdir()
        (folder / "a.gpx").write_bytes(_ride(1))
        os.utime(folder / "a.gpx", (mtime, mtime))
        archive_path = tmp_path / "import.zip"

        bulk._pack_directory(str(folder), str(archive_path), bulk.resolve_format("generic"), [])

        with zipfile.ZipFile(archive_path) as archive:
            (entry,) = archive.infolist()
        # A zip stores seconds in steps of two, so 23:59:59 reads back as 23:59:58.
        assert entry.date_time == ((1980, 1, 1, 0, 0, 0) if mtime == 0 else (2107, 12, 31, 23, 59, 58))

    def test_a_file_on_another_device_is_not_packed(self, tmp_path, monkeypatch):
        folder = tmp_path / "folder"
        (folder / "mounted").mkdir(parents=True)
        (folder / "a.gpx").write_bytes(_ride(1))
        (folder / "mounted" / "b.gpx").write_bytes(_ride(2))
        real_fstat = os.fstat

        def fstat_of_a_mount(fd):
            # Stands in for a file system mounted inside the folder: every file but a.gpx reports another device.
            result = real_fstat(fd)
            if stat.S_ISREG(result.st_mode) and result.st_ino != (folder / "a.gpx").stat().st_ino:
                fields = list(result[:10])
                fields[2] = result.st_dev + 1
                return os.stat_result(fields)
            return result

        monkeypatch.setattr(os, "fstat", fstat_of_a_mount)
        archive_path = tmp_path / "import.zip"

        bulk._pack_directory(str(folder), str(archive_path), bulk.resolve_format("generic"), [])

        with zipfile.ZipFile(archive_path) as archive:
            assert archive.namelist() == ["a.gpx"]

    def test_a_folder_swapped_for_a_link_before_its_files_are_removed_leaves_the_files_outside(
        self, me, committed_sessions, storage, isolation, durable_jobs, tmp_path, caplog
    ):
        folder = _drop_folder(me.user.id, {"sub/a.gpx": _ride(1)})
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "a.gpx").write_bytes(b"not the user's")
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=_Kind.BULK_IMPORT, import_source="generic")
            db.commit()

        def swap_the_folder_for_a_link() -> None:
            os.rename(folder / "sub", folder / "moved")
            os.symlink(outside, folder / "sub")

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.feed_archive_from_directory(
                job.id,
                me.user.id,
                "generic",
                str(folder),
                _ChangesTheFolderWhileStaging(storage, swap_the_folder_for_a_link),
                isolation,
            )

        assert (outside / "a.gpx").read_bytes() == b"not the user's"
        assert (folder / "moved" / "a.gpx").exists()
        assert read_job(committed_sessions, job.id).staged_key is not None
        assert any("could not remove the original" in record.getMessage() for record in caplog.records)

    def test_a_file_replaced_before_it_is_removed_is_left_in_place(
        self, me, committed_sessions, storage, isolation, durable_jobs, caplog
    ):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=_Kind.BULK_IMPORT, import_source="generic")
            db.commit()

        def replace_a() -> None:
            # Written beside it first, so the replacement cannot reuse the packed file's inode.
            (folder / "a.gpx.new").write_bytes(b"replacement")
            os.replace(folder / "a.gpx.new", folder / "a.gpx")

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.feed_archive_from_directory(
                job.id, me.user.id, "generic", str(folder), _ChangesTheFolderWhileStaging(storage, replace_a), isolation
            )

        assert (folder / "a.gpx").read_bytes() == b"replacement"
        assert not (folder / "b.gpx").exists()
        (warning,) = _not_removed_warnings(caplog)
        assert warning.file == "a.gpx"

    def test_a_file_still_being_written_when_it_was_packed_is_left_in_place(
        self, me, committed_sessions, storage, isolation, durable_jobs, caplog
    ):
        whole = _ride(1)
        folder = _drop_folder(me.user.id, {"a.gpx": whole[:100], "b.gpx": _ride(2)})
        with committed_sessions() as db:
            job = stage_job(db, me.user.id, kind=_Kind.BULK_IMPORT, import_source="generic")
            db.commit()

        def finish_the_copy() -> None:
            with (folder / "a.gpx").open("ab") as copy:
                copy.write(whole[100:])

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.feed_archive_from_directory(
                job.id,
                me.user.id,
                "generic",
                str(folder),
                _ChangesTheFolderWhileStaging(storage, finish_the_copy),
                isolation,
            )

        assert (folder / "a.gpx").read_bytes() == whole
        assert not (folder / "b.gpx").exists()
        (warning,) = _not_removed_warnings(caplog)
        assert warning.file == "a.gpx"


def _beat_warnings(caplog) -> list[logging.LogRecord]:
    return [record for record in caplog.records if "Could not touch a bulk import" in record.getMessage()]


class TestALostFolderPack:
    """A folder import whose packing was lost mid-way frees the user's slot soon, not after a day."""

    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Nothing runs the jobs inline."""

    def _folder_job(
        self, me, committed_sessions, *, idle_minutes: int, status: str = "processing"
    ) -> tuple[uuid.UUID, Path]:
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        with committed_sessions() as db:
            job = stage_job(
                db,
                me.user.id,
                kind=_Kind.BULK_IMPORT,
                import_source="generic",
                status=status,
                updated_at=datetime.now(UTC) - timedelta(minutes=idle_minutes),
            )
            db.commit()
        return job.id, folder

    def _reap(self, platform, storage) -> None:
        ingestion_service.fail_stale_ingestion_jobs(platform.clock, storage)

    def test_a_pack_that_stopped_beating_is_failed_so_the_user_can_import_again(
        self, me, committed_sessions, platform, storage
    ):
        job_id, _folder = self._folder_job(me, committed_sessions, idle_minutes=60)

        self._reap(platform, storage)

        assert read_job(committed_sessions, job_id).status == "failed"
        with committed_sessions() as db:
            assert ingestion_service.activity_ingestion_crud.get_active_bulk_import_job_id(me.user.id, db) is None

    def test_a_pack_that_is_still_beating_is_left_running(self, me, committed_sessions, platform, storage):
        job_id, _folder = self._folder_job(me, committed_sessions, idle_minutes=1)

        self._reap(platform, storage)

        assert read_job(committed_sessions, job_id).status == "processing"

    @pytest.mark.parametrize(("idle_hours", "status"), [(2, "pending"), (25, "failed")])
    def test_a_folder_import_still_waiting_for_a_worker_has_a_day_to_start(
        self, me, committed_sessions, platform, storage, idle_hours, status
    ):
        job_id, _folder = self._folder_job(me, committed_sessions, idle_minutes=idle_hours * 60, status="pending")

        self._reap(platform, storage)

        assert read_job(committed_sessions, job_id).status == status

    def test_a_folder_import_runs_while_it_is_packed_and_waits_again_once_staged(
        self, me, committed_sessions, storage, isolation, monkeypatch
    ):
        job_id, folder = self._folder_job(me, committed_sessions, idle_minutes=60, status="pending")
        pack, seen = bulk._pack_directory, []

        def pack_and_look(*args, **kwargs):
            row = read_job(committed_sessions, job_id)
            seen.append((row.status, row.updated_at > datetime.now(UTC) - timedelta(minutes=15)))
            return pack(*args, **kwargs)

        monkeypatch.setattr(bulk, "_pack_directory", pack_and_look)

        bulk.feed_archive_from_directory(job_id, me.user.id, "generic", str(folder), storage, isolation)

        row = read_job(committed_sessions, job_id)
        assert seen == [("processing", True)]
        assert row.status == "pending", "the worker that imports the archive claims a waiting job"
        assert row.staged_key is not None

    def test_a_staged_import_waiting_in_the_queue_is_not_failed_early(self, me, committed_sessions, platform, storage):
        response = _import(me, {"a.gpx": _ride(1)})
        job_id = uuid.UUID(response.json()["id"])
        with committed_sessions() as db:
            db.execute(
                update(ingestion_models.ActivityIngestionJob)
                .where(ingestion_models.ActivityIngestionJob.id == job_id)
                .values(updated_at=datetime.now(UTC) - timedelta(hours=2))
            )
            db.commit()

        self._reap(platform, storage)

        assert read_job(committed_sessions, job_id).status == "pending"

    def test_packing_keeps_the_job_beating(self, me, committed_sessions, monkeypatch):
        job_id, _folder = self._folder_job(me, committed_sessions, idle_minutes=60)
        before = read_job(committed_sessions, job_id).updated_at
        monkeypatch.setattr(bulk, "_HEARTBEAT_SECONDS", 0.01)
        pause = threading.Event()
        deadline = datetime.now(UTC) + timedelta(seconds=10)

        with bulk._heartbeat(job_id):
            while read_job(committed_sessions, job_id).updated_at == before and datetime.now(UTC) < deadline:
                pause.wait(0.02)

        assert read_job(committed_sessions, job_id).updated_at != before

    def test_a_beat_the_database_refuses_is_logged_and_the_beat_goes_on(self, monkeypatch, caplog):
        monkeypatch.setattr(bulk, "_HEARTBEAT_SECONDS", 0.01)
        pause = threading.Event()
        not_a_job = cast(uuid.UUID, "not-a-job-id")

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name), bulk._heartbeat(not_a_job):
            deadline = datetime.now(UTC) + timedelta(seconds=10)
            while len(_beat_warnings(caplog)) < 2 and datetime.now(UTC) < deadline:
                pause.wait(0.02)

        assert len(_beat_warnings(caplog)) >= 2

    def test_a_pack_finishing_after_the_job_was_failed_neither_imports_nor_consumes_the_files(
        self, me, committed_sessions, platform, storage, isolation
    ):
        job_id, folder = self._folder_job(me, committed_sessions, idle_minutes=60)
        self._reap(platform, storage)

        bulk.feed_archive_from_directory(job_id, me.user.id, "generic", str(folder), storage, isolation)

        assert (folder / "a.gpx").exists()
        assert activities_of(committed_sessions, me.user.id) == []
        assert read_job(committed_sessions, job_id).status == "failed"
        assert staged_keys(storage) == []

    def test_a_folder_the_user_filled_wrongly_is_a_warning_and_a_staging_failure_an_error(
        self, me, committed_sessions, storage, isolation, caplog
    ):
        job_id, folder = self._folder_job(me, committed_sessions, idle_minutes=1)

        with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
            bulk.feed_archive_from_directory(
                job_id,
                me.user.id,
                "generic",
                str(folder),
                FaultyStorage(storage, faults={"save_stream": OSError("disk full")}),
                isolation,
            )

        failure = next(record for record in caplog.records if "Could not stage" in record.getMessage())
        assert failure.levelno == logging.ERROR
        assert read_job(committed_sessions, job_id).status == "failed"


class TestWhatTheGenericFormatImports:
    def test_operating_system_metadata_is_not_an_activity(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "__MACOSX/._a.gpx": b"meta", ".hidden.gpx": _ride(2)})
        pool.drain()

        assert response.json()["files_total"] == 1
        assert len(activities_of(committed_sessions, me.user.id)) == 1

    def test_progress_is_saved_along_the_way_and_every_file_is_counted(self, me, pool, committed_sessions):
        members = {f"{day:02d}.gpx": _ride(day) for day in range(1, 12)}

        response = _import(me, members)
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_total) == ("completed", 11, 11)
        assert len(activities_of(committed_sessions, me.user.id)) == 11


class TestASourceThatSkipsDuplicates:
    def test_an_activity_the_source_does_not_want_is_counted_done_but_not_stored(
        self, me, providers, pool, committed_sessions
    ):
        class _SkipsAll(ingestion_contracts.BulkImportSource):
            def should_import(self, activity, activity_metadata, *, activities_in_file):
                return False

        ingestion_integration.register_bulk_import_format(
            _acme_format(lambda user_id, _read, _names: _SkipsAll(user_id=user_id))
        )

        response = _import(me, {"activities/a.gpx": _ride(1)}, source="acme")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_failed) == ("completed", 1, 0)
        assert activities_of(committed_sessions, me.user.id) == []


class TestAFormatThatReadsTooMuch:
    def test_a_member_over_the_read_limit_fails_the_import_instead_of_exhausting_memory(
        self, me, providers, pool, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(bulk.core_file_uploads, "MAX_READ_MEMBER_BYTES", 10)

        def build_source(user_id, read_member, _member_names):
            read_member("manifest.csv", 1024)
            return _plain_source(user_id)

        ingestion_integration.register_bulk_import_format(_acme_format(build_source))

        response = _import(me, {"manifest.csv": b"x" * 100, "activities/a.gpx": _ride(1)}, source="acme")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert activities_of(committed_sessions, me.user.id) == []


_PARTS = ("uploads/part_*.zip",)


def _parts_format(**changes) -> ingestion_contracts.BulkImportFormat:
    """The generic format as a provider whose export holds its activity files in ZIPs inside it."""
    return replace(bulk.resolve_format("generic"), name="acme", nested_archives=_PARTS, **changes)


def _monitoring(day: int = 1) -> bytes:
    """A FIT file a watch writes of a day's monitoring: a valid one that holds no activity."""
    return fit_files.fit_file(
        fit_files.message("file_id", type=32, manufacturer=1, time_created=_START + timedelta(days=day))
    )


class TestAnExportWithZipsInsideIt:
    @pytest.fixture(autouse=True)
    def _acme(self, providers):
        ingestion_integration.register_bulk_import_format(_parts_format())

    def test_the_files_of_every_named_zip_are_imported_beside_those_of_the_archive(
        self, me, pool, committed_sessions, storage
    ):
        response = _import(
            me,
            {
                "uploads/part_1.zip": archive_of({"a.gpx": _ride(1), "same.gpx": _ride(2)}),
                "uploads/part_2.zip": archive_of({"deep/b.gpx": _ride(3), "same.gpx": _ride(4)}),
                "c.gpx": _ride(5),
            },
            source="acme",
        )
        assert response.status_code == 202, response.text
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done, row.files_failed) == ("completed", 5, 5, 0)
        assert row.files_left_out == 0
        assert len(activities_of(committed_sessions, me.user.id)) == 5
        assert staged_keys(storage) == []

    def test_a_zip_the_format_does_not_name_is_neither_opened_nor_in_the_way(self, me, pool, committed_sessions):
        response = _import(
            me,
            {
                "uploads/part_1.zip": archive_of({"a.gpx": _ride(1), "inner.zip": archive_of({"no.gpx": _ride(2)})}),
                "devices/backup.zip": archive_of({"no.gpx": _ride(3)}),
                "devices/damaged.zip": b"PK\x03\x04 damaged",
            },
            source="acme",
        )
        assert response.status_code == 202, response.text
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 1, 1)

    def test_a_format_that_names_none_opens_none(self, me, pool, committed_sessions):
        response = _import(me, {"uploads/part_1.zip": archive_of({"a.gpx": _ride(1)}), "b.gpx": _ride(2)})
        pool.drain()

        assert response.status_code == 202, response.text
        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_total, row.files_done) == (1, 1)

    def test_two_failed_files_of_one_name_are_told_apart_by_their_zip(self, me, pool, committed_sessions, storage):
        response = _import(
            me,
            {
                "uploads/part_1.zip": archive_of({"bad.gpx": EMPTY_GPX}),
                "uploads/part_2.zip": archive_of({"bad.gpx": EMPTY_GPX}),
            },
            source="acme",
        )
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.failed_files == [_no_activity("part_1.zip/bad.gpx"), _no_activity("part_2.zip/bad.gpx")]
        prefix = f"{ingestion_constants.bulk_import_error_prefix(me.user.id)}{row.id}"
        assert storage.get(_ERRORS, f"{prefix}/part_1.zip/bad.gpx") == EMPTY_GPX
        assert storage.get(_ERRORS, f"{prefix}/part_2.zip/bad.gpx") == EMPTY_GPX

    def test_a_next_batch_goes_on_in_the_zip_the_last_one_stopped_in(
        self, me, durable_jobs, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 2)
        parts = {
            "uploads/part_1.zip": archive_of({"a.gpx": _ride(1), "b.gpx": _ride(2), "c.gpx": _ride(3)}),
            "uploads/part_2.zip": archive_of({"a.gpx": _ride(4), "day.fit": _monitoring()}),
        }
        accepted = _import(me, parts, source="acme").json()
        assert accepted["files_total"] is None, "the files are counted once a worker opens the ZIPs"
        job_id = uuid.UUID(accepted["id"])
        event = queued_events(committed_sessions)[0]

        with pytest.raises(ContinueJob):
            _handler()(event)
        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.cursor) == (2, "uploads/part_1.zip/b.gpx")
        _handler()(event)

        row = read_job(committed_sessions, job_id)
        assert (row.status, row.files_total, row.files_done, row.files_failed) == ("completed", 4, 4, 0)
        assert row.files_left_out == 1
        assert len(activities_of(committed_sessions, me.user.id)) == 4

    def test_a_folder_is_imported_with_its_zips_or_with_the_files_taken_out_of_them(self, me, pool, committed_sessions):
        folder = _drop_folder(
            me.user.id,
            {
                "uploads/part_1.zip": archive_of({"a.gpx": _ride(1), "b.gpx": _ride(2)}),
                "uploads/part_2/c.gpx": _ride(3),
                "devices/backup.zip": archive_of({"no.gpx": _ride(4)}),
            },
        )
        ingestion_integration.register_bulk_import_format(
            _parts_format(
                is_export_member=lambda name: True,
                drop_directory=lambda user_id: core_config.bulk_import_dir_for(user_id),
            )
        )

        response = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        assert response.status_code == 202, response.text
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 3, 3)
        assert not (folder / "uploads" / "part_1.zip").exists()
        assert not (folder / "uploads" / "part_2" / "c.gpx").exists()
        assert (folder / "devices" / "backup.zip").exists()


class TestFilesWithoutAnActivity:
    def _job(self, me, pool, committed_sessions, members):
        response = _import(me, members)
        assert response.status_code == 202, response.text
        pool.drain()
        job = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        return job, read_job(committed_sessions, uuid.UUID(response.json()["id"]))

    def test_are_left_out_and_counted_but_neither_failed_nor_kept(self, me, pool, committed_sessions, storage):
        job, row = self._job(
            me,
            pool,
            committed_sessions,
            {"run.fit": fit_file(start=_START), "day.fit": _monitoring(), "b.gpx": _ride(1)},
        )

        assert (job["files_total"], job["files_done"], job["files_failed"], job["files_left_out"]) == (2, 2, 0, 1)
        assert row.failed_files == []
        prefix = f"{ingestion_constants.bulk_import_error_prefix(me.user.id)}{row.id}"
        assert not storage.exists(_ERRORS, f"{prefix}/day.fit")

    def test_a_damaged_file_still_fails(self, me, pool, committed_sessions):
        _job, row = self._job(
            me, pool, committed_sessions, {"run.fit": fit_file(start=_START), "bad.fit": b"not a FIT file" * 9}
        )

        assert (row.files_total, row.files_done, row.failed_files) == (
            2,
            1,
            [{"name": "bad.fit", "reason": "invalid_file"}],
        )
        assert row.files_left_out == 0

    def test_an_archive_of_nothing_else_fails_as_holding_no_activities(self, me, pool, committed_sessions, storage):
        job, row = self._job(me, pool, committed_sessions, {"a.fit": _monitoring(1), "b.fit": _monitoring(2)})

        assert (job["status"], job["error_code"]) == ("failed", "no_activities_found")
        assert row.staged_key is None
        assert staged_keys(storage) == []


class TestTheMemberReader:
    @staticmethod
    def _reader(archive_bytes: bytes):
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
        members = [
            core_file_uploads.ZipMember(info.filename, info.file_size, info.filename) for info in archive.infolist()
        ]
        return bulk._member_reader(core_file_uploads.ZipArchive(members, {None: archive}))

    def test_a_member_is_read_up_to_the_cap_the_caller_names(self):
        read = self._reader(archive_of({"a.bin": b"x" * 100}))

        assert read("a.bin", 100) == b"x" * 100
        assert read("nope", 100) is None
        with pytest.raises(core_exceptions.PayloadTooLargeError):
            read("a.bin", 99)

    def test_a_caller_cannot_ask_for_more_than_the_reader_ceiling(self, monkeypatch):
        monkeypatch.setattr(bulk.core_file_uploads, "MAX_READ_MEMBER_BYTES", 10)
        read = self._reader(archive_of({"a.bin": b"x" * 100}))

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            read("a.bin", 1000)

    def test_a_member_whose_header_lies_about_its_size_is_refused_and_never_held_whole(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.bin", b"\0" * (60 * 1024 * 1024))
        data = bytearray(buffer.getvalue())
        struct.pack_into("<I", data, data.rfind(b"PK\x01\x02") + 24, 1000)
        struct.pack_into("<I", data, data.find(b"PK\x03\x04") + 22, 1000)
        read = self._reader(bytes(data))

        tracemalloc.start()
        try:
            with pytest.raises((core_exceptions.PayloadTooLargeError, zipfile.BadZipFile)):
                read("a.bin", 1024 * 1024)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        assert peak < 8 * 1024 * 1024

    def test_an_honest_member_over_the_cap_is_refused_before_it_is_inflated(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.bin", b"\0" * (40 * 1024 * 1024))
        read = self._reader(buffer.getvalue())

        tracemalloc.start()
        try:
            with pytest.raises(core_exceptions.PayloadTooLargeError):
                read("a.bin", 1024 * 1024)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        assert peak < 8 * 1024 * 1024


class TestRunningAJobThatCannotRun:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """A worker runs these, as the handler does."""

    def test_a_folder_job_still_being_packed_is_left_for_when_its_archive_is_staged(
        self, me, committed_sessions, storage, isolation
    ):
        with committed_sessions() as db:
            packing = stage_job(db, me.user.id, kind=_Kind.BULK_IMPORT, import_source="generic")
            db.commit()

        assert bulk.run_bulk_import_job(packing.id, storage, isolation) is False
        assert read_job(committed_sessions, packing.id).status == "pending"

    def test_a_batch_another_worker_holds_is_not_run_twice_but_waits_for_its_claim(
        self, me, committed_sessions, storage, isolation
    ):
        with committed_sessions() as db:
            held = stage_job(
                db,
                me.user.id,
                kind=_Kind.BULK_IMPORT,
                status="processing",
                staged_key="bulk-x.zip",
                import_source="generic",
                files_total=1,
            )
            db.commit()

        with pytest.raises(ingestion_service.ClaimHeldError):
            bulk.run_bulk_import_job(held.id, storage, isolation)
        row = read_job(committed_sessions, held.id)
        assert (row.status, row.files_done) == ("processing", 0)

    def test_a_format_this_process_does_not_know_fails_the_job_and_drops_its_archive(
        self, me, providers, committed_sessions, storage, isolation
    ):
        key = f"bulk-{uuid.uuid4()}.zip"
        stage_blob(storage, key, archive_of({"a.gpx": _ride(1)}))
        with committed_sessions() as db:
            job = stage_job(
                db, me.user.id, kind=_Kind.BULK_IMPORT, staged_key=key, import_source="ghost", files_total=1
            )
            db.commit()

        assert bulk.run_bulk_import_job(job.id, storage, isolation) is False

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.error_code) == ("failed", "processing_failed")
        assert staged_keys(storage) == []

    def test_an_archive_that_is_gone_fails_the_job_as_an_invalid_file(self, me, committed_sessions, storage, isolation):
        with committed_sessions() as db:
            job = stage_job(
                db,
                me.user.id,
                kind=_Kind.BULK_IMPORT,
                staged_key="bulk-missing.zip",
                import_source="generic",
                files_total=1,
            )
            db.commit()

        assert bulk.run_bulk_import_job(job.id, storage, isolation) is False

        row = read_job(committed_sessions, job.id)
        assert (row.status, row.error_code) == ("failed", "invalid_file")


class TestAFolderImportOnTheDurableProfile:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """A worker imports the staged archive."""

    def test_is_packed_and_staged_on_this_node_and_the_import_is_left_to_a_worker(
        self, me, pool, committed_sessions, storage
    ):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1), "b.gpx": _ride(2)})

        response = me.client.post(f"{_BULK}/folder")
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, len(staged_keys(storage))) == ("pending", 2, 1)
        assert not (folder / "a.gpx").exists()
        (event,) = queued_events(committed_sessions)
        assert event.payload["job_id"] == response.json()["id"]
        assert activities_of(committed_sessions, me.user.id) == []

    def test_the_worker_then_imports_what_was_staged(self, me, pool, committed_sessions):
        _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        me.client.post(f"{_BULK}/folder")
        pool.drain()

        _handler()(queued_events(committed_sessions)[0])

        assert len(activities_of(committed_sessions, me.user.id)) == 1


class TestAFolderOfAProviderExport:
    def test_packs_the_exports_media_but_counts_only_its_activity_files(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(
            ingestion_contracts.BulkImportFormat(
                name="acme",
                is_activity_member=lambda name: name.startswith("activities/") and name.endswith(".gpx"),
                is_export_member=lambda name: not name.startswith("ignored/"),
                drop_directory=lambda user_id: core_config.bulk_import_dir_for(user_id),
                build_source=lambda user_id, _read, _names: _plain_source(user_id),
            )
        )
        folder = _drop_folder(
            me.user.id,
            {
                "activities/a.gpx": _ride(1),
                "media/photo.jpg": b"jpg",
                "manifest.csv": b"m",
                "ignored/other.txt": b"keep",
            },
        )

        response = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 1, 1)
        assert not (folder / "activities" / "a.gpx").exists(), "the activity file was consumed"
        assert (folder / "media" / "photo.jpg").read_bytes() == b"jpg", "the export's media stays for the next import"
        assert (folder / "manifest.csv").read_bytes() == b"m", "the manifest stays for the next import"
        assert (folder / "ignored" / "other.txt").exists()

    def test_a_second_import_with_more_activity_files_still_finds_the_manifest_and_media(
        self, me, providers, pool, committed_sessions
    ):
        seen: list[tuple[bytes | None, bytes | None]] = []

        def build_source(user_id, read_member, _names):
            seen.append((read_member("manifest.csv", 1024), read_member("media/photo.jpg", 1024)))
            return _plain_source(user_id)

        acme = _acme_format(build_source)
        ingestion_integration.register_bulk_import_format(acme)
        folder = Path(acme.drop_directory(me.user.id))
        _put(folder, {"manifest.csv": b"m", "media/photo.jpg": b"jpg", "activities/a.gpx": _ride(1)})
        first = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        pool.drain()
        _put(folder, {"activities/b.gpx": _ride(2)})

        second = me.client.post(f"{_BULK}/folder", params={"source": "acme"})
        pool.drain()

        for response in (first, second):
            assert response.status_code == 202, response.text
            row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
            assert (row.status, row.files_done) == ("completed", 1)
        assert set(seen) == {(b"m", b"jpg")}
        assert len(activities_of(committed_sessions, me.user.id)) == 2
        assert not (folder / "activities" / "b.gpx").exists()


class TestAFolderImportThatCannotConsumeItsFiles:
    def test_a_file_that_cannot_be_removed_is_a_warning_and_the_import_still_completes(
        self, me, pool, committed_sessions, caplog
    ):
        folder = _drop_folder(me.user.id, {"sub/a.gpx": _ride(1)})
        os.chmod(folder / "sub", stat.S_IRUSR | stat.S_IXUSR)
        try:
            with caplog.at_level(logging.WARNING, logger=bulk.logger.name):
                response = me.client.post(f"{_BULK}/folder")
                pool.drain()
        finally:
            os.chmod(folder / "sub", stat.S_IRWXU)

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done) == ("completed", 1)
        assert (folder / "sub" / "a.gpx").exists()
        assert any("could not remove the original" in record.getMessage() for record in caplog.records)


class TestFolderImportsRacing:
    def test_only_one_runs_and_the_others_are_told_which(self, me, pool, committed_sessions):
        _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        barrier = threading.Barrier(4)
        responses: list = []

        def send() -> None:
            barrier.wait()
            responses.append(me.client.post(f"{_BULK}/folder"))

        threads = [threading.Thread(target=send) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        pool.drain()

        accepted = [response for response in responses if response.status_code == 202]
        assert len(accepted) == 1
        assert sorted(response.status_code for response in responses) == [202, 409, 409, 409]
        assert len(all_jobs(committed_sessions)) == 1


class TestAnAccountThatMayNotImportInBulk:
    """The refusal comes before anything is received, and only for a new import."""

    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Nothing runs the jobs, so an accepted import stays as it was accepted."""

    def _assert_refused(self, response) -> None:
        assert response.status_code == 403
        assert response.json()["type"] == "urn:endurain:error:bulk-import-not-allowed"

    def test_has_its_archive_refused_and_audited_with_nothing_received_or_stored(
        self, me, committed_sessions, storage, monkeypatch
    ):
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)
        received: list = []
        monkeypatch.setattr(core_file_uploads, "save_validated_upload_sync", lambda *_a, **_k: received.append(1))

        self._assert_refused(_import(me, {"a.gpx": _ride(1)}))

        assert received == []
        assert all_jobs(committed_sessions) == []
        assert staged_keys(storage) == []
        _refusal(committed_sessions, "denied", "not_allowed", source="archive")

    def test_has_its_folder_refused_and_audited_with_the_files_left_in_place(self, me, committed_sessions):
        folder = _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)

        self._assert_refused(me.client.post(f"{_BULK}/folder"))

        assert (folder / "a.gpx").exists()
        assert all_jobs(committed_sessions) == []
        _refusal(committed_sessions, "denied", "not_allowed", source="server_directory")

    def test_follows_the_server_default_unless_it_has_its_own_value(self, me, make_signed_in, committed_sessions):
        exempt = make_signed_in()
        limit_account(committed_sessions, exempt.user.id, bulk_import_allowed=True)
        with committed_sessions() as db:
            edit_server_settings(db, bulk_import_allowed=False)
            db.commit()

        self._assert_refused(_import(me, {"a.gpx": _ride(1)}))
        assert _import(exempt, {"a.gpx": _ride(1)}).status_code == 202

    def test_still_gets_the_job_of_an_import_accepted_before(self, me, committed_sessions):
        first = _import(me, {"a.gpx": _ride(1)}, key="limited")
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)

        repeat = _import(me, {"a.gpx": _ride(1)}, key="limited")

        assert (repeat.status_code, repeat.json()["id"]) == (202, first.json()["id"])

    def test_can_undo_an_import_made_before(self, me, committed_sessions):
        first = _import(me, {"a.gpx": _ride(1)})
        _handler()(queued_events(committed_sessions)[0])
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)

        assert me.client.post(f"{_BULK}/{first.json()['id']}/undo").status_code == 202

    def test_can_upload_one_old_file(self, me, committed_sessions):
        limit_account(committed_sessions, me.user.id, bulk_import_allowed=False)
        old = activity_gpx(start=datetime(2015, 3, 1, 8, tzinfo=UTC), name="Old ride")

        response = me.client.post(f"{_API}/activities/upload", files={"file": ("old.gpx", old)})

        assert response.status_code == 202


class TestTheAuditOfAnImport:
    def test_a_refusal_for_a_running_import_is_denied_once_per_request_from_a_folder_too(
        self, me, durable_jobs, committed_sessions
    ):
        _drop_folder(me.user.id, {"a.gpx": _ride(1)})
        assert me.client.post(f"{_BULK}/folder").status_code == 202

        again = me.client.post(f"{_BULK}/folder")

        assert again.status_code == 409
        denied = [entry for entry in _audit_rows(committed_sessions) if entry.outcome == "denied"]
        assert [entry.details for entry in denied] == [
            {"source": "server_directory", "file_count": None, "format": "generic", "reason": "already_running"}
        ]

    def test_a_refused_archive_is_audited_once_for_the_user_without_any_name(self, me, committed_sessions):
        response = me.client.post(_BULK, files={"file": ("secret-name.txt", b"x")})

        assert response.status_code in (400, 415)
        (entry,) = _audit_rows(committed_sessions)
        assert (entry.outcome, entry.actor_id, entry.target_owner_id) == ("failure", str(me.user.id), str(me.user.id))
        assert entry.details == {
            "source": "archive",
            "file_count": None,
            "format": "generic",
            "reason": "invalid_archive",
        }
        assert "secret-name" not in str(entry.details)

    def test_an_archive_over_a_cap_is_audited_as_too_large(self, me, committed_sessions, monkeypatch):
        def too_big(_path, **_options):
            raise core_exceptions.PayloadTooLargeError("Archive has too many entries")

        monkeypatch.setattr(core_file_uploads, "list_zip_members", too_big)

        response = _import(me, {"a.gpx": _ride(1)})

        assert response.status_code == 413
        _refusal(committed_sessions, "failure", "too_large", source="archive")

    def test_an_export_in_a_folder_is_audited_with_its_reason(self, me, providers, committed_sessions):
        ingestion_integration.register_bulk_import_format(_acme_format_checking(_refuse_in_folder))

        response = _import(me, {"export/a.gpx": _ride(1)}, source="acme")

        assert response.status_code == 400
        _refusal(committed_sessions, "failure", "export_in_folder", source="archive", fmt=None)

    def test_a_provider_format_is_named_on_the_request_row(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(replace(bulk.resolve_format("generic"), name="strava"))

        _import(me, {"a.gpx": _ride(1)}, source="strava")
        pool.drain()

        (entry,) = _audit_rows(committed_sessions)
        assert entry.details == {"source": "archive", "file_count": 1, "format": "strava", "reason": None}

    def test_every_provider_format_is_one_an_audit_row_can_name(self):
        assert {strava_constants.BULK_IMPORT_FORMAT_NAME, garmin_constants.BULK_IMPORT_FORMAT_NAME} <= {
            name.value for name in ingestion_audit_actions.BulkImportFormatName
        }

    def test_a_completed_job_writes_one_completion_row_with_counts_only(self, me, pool, committed_sessions):
        response = _import(me, {"a.gpx": _ride(1), "copy/a.gpx": _ride(1), "bad.gpx": EMPTY_GPX, "c.gpx": _ride(3)})
        pool.drain()

        (entry,) = _audit_rows(committed_sessions, ingestion_audit_actions.IMPORT_COMPLETE)
        assert (entry.outcome, entry.actor_type, entry.target_id, entry.target_owner_id) == (
            "success",
            "system",
            response.json()["id"],
            str(me.user.id),
        )
        assert entry.details == {
            "format": "generic",
            "files_total": 4,
            "files_done": 3,
            "files_skipped": 1,
            "files_failed": 1,
        }

    def test_a_job_that_fails_as_a_whole_writes_one_failure_row(self, me, pool, committed_sessions, break_storage):
        break_storage(open_stream=StorageBackendUnavailableError("storage is down"))

        response = _import(me, {"a.gpx": _ride(1)})
        pool.drain()

        (entry,) = _audit_rows(committed_sessions, ingestion_audit_actions.IMPORT_COMPLETE)
        assert (entry.outcome, entry.target_id, entry.target_owner_id) == (
            "failure",
            response.json()["id"],
            str(me.user.id),
        )
        assert entry.details == {
            "format": "generic",
            "files_total": 1,
            "files_done": 0,
            "files_skipped": 0,
            "files_failed": 0,
        }

    def test_a_job_that_is_not_a_bulk_import_writes_no_completion_row(self, me, pool, committed_sessions):
        me.client.post(f"{_API}/activities/upload", files={"file": ("a.gpx", _ride(1))})
        pool.drain()

        assert _audit_rows(committed_sessions, ingestion_audit_actions.IMPORT_COMPLETE) == []
