"""The ingestion pipeline's behaviour on real files: parse, enrich, store, retain, and what a refusal leaves behind."""

import dataclasses
import gzip
import logging
import os
import sys
import tempfile
import time
import uuid
import warnings

import pytest
from jasil.backends.isolation_process import ProcessIsolation
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import select, text

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.event_publishers as activity_event_publishers
import modules.activities.activity_file_import.integration_service as file_import_integration
import modules.activities.activity_file_import.parser_registry as parser_registry
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_laps.models as lap_models
from tests._factories.garmin import EMPTY_GPX, activity_gpx, zip_of
from tests._factories.ingestion import (
    activities_of,
    file_rows,
    fit_file,
    long_gpx,
    read_job,
    release_staged_row_once,
    retained_file,
)

_API = core_config.ROOT_PATH


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """The directory the pipeline's temporary files go to, so what it leaves behind can be listed."""
    directory = tmp_path / "scratch"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


def _upload(user, name: str, content: bytes):
    return user.client.post(f"{_API}/activities/upload", files={"file": (name, content)})


class TestAFileWithSeveralActivities:
    def test_stores_each_activity_with_the_one_shared_copy_of_the_source_file(
        self, me, pool, committed_sessions, storage
    ):
        content = fit_file(activities=2)

        response = _upload(me, "double.fit", content)
        pool.drain()

        activities = activities_of(committed_sessions, me.user.id)
        state = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert len(activities) == 2
        assert sorted(state["activity_ids"]) == sorted(str(activity.id) for activity in activities)
        for activity in activities:
            assert retained_file(activity.id, storage) == (".fit", content)
        assert len({activity.file_id for activity in activities}) == 1
        assert len(file_rows(committed_sessions)) == 1
        assert len(list(storage.list_keys("activity_files", "files/"))) == 1

    def test_uploaded_again_it_adds_nothing(self, me, pool, committed_sessions):
        _upload(me, "double.fit", fit_file(activities=2))
        pool.drain()
        _upload(me, "again.fit", fit_file(activities=2))
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 2


class TestAMultisportFile:
    def test_stores_one_multisport_activity_with_its_legs_and_names_only_it_in_the_job(
        self, me, pool, committed_sessions
    ):
        response = _upload(me, "triathlon.fit", fit_file(activities=3, multisport=True))
        pool.drain()

        rows = activities_of(committed_sessions, me.user.id)
        [parent] = [row for row in rows if row.parent_activity_id is None]
        legs = [row for row in rows if row.parent_activity_id is not None]
        state = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert parent.activity_type == activity_constants.ActivityType.MULTISPORT.stored
        assert len(legs) == 3
        assert {leg.parent_activity_id for leg in legs} == {parent.id}
        assert state["activity_ids"] == [str(parent.id)]

    def test_retains_the_file_once_under_the_parent(self, me, pool, committed_sessions, storage):
        content = fit_file(activities=3, multisport=True)

        _upload(me, "triathlon.fit", content)
        pool.drain()

        rows = activities_of(committed_sessions, me.user.id)
        [parent] = [row for row in rows if row.parent_activity_id is None]
        legs = [row for row in rows if row.parent_activity_id is not None]
        assert retained_file(parent.id, storage) == (".fit", content)
        assert [leg.file_id for leg in legs] == [None, None, None]
        assert len(file_rows(committed_sessions)) == 1
        assert len(list(storage.list_keys("activity_files", "files/"))) == 1

    def test_uploaded_again_it_adds_nothing(self, me, pool, committed_sessions):
        _upload(me, "triathlon.fit", fit_file(activities=3, multisport=True))
        pool.drain()
        _upload(me, "again.fit", fit_file(activities=3, multisport=True))
        pool.drain()

        assert len(activities_of(committed_sessions, me.user.id)) == 4

    def test_a_group_whose_last_leg_fails_leaves_none_of_it_stored(self, me, pool, committed_sessions, monkeypatch):
        real = activity_event_publishers.publish_activity_created
        published = []

        def fail_on_the_last_leg(*args, **kwargs):
            published.append(args)
            if len(published) == 4:
                raise core_exceptions.ProcessingError("boom")
            real(*args, **kwargs)

        monkeypatch.setattr(activity_event_publishers, "publish_activity_created", fail_on_the_last_leg)

        response = _upload(me, "triathlon.fit", fit_file(activities=3, multisport=True))
        pool.drain()

        state = me.client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert (state["status"], state["error_code"]) == ("failed", "processing_failed")
        assert activities_of(committed_sessions, me.user.id) == []


class TestAFileWithRecordsButNoSession:
    def test_leaves_no_retained_file_and_no_temporary_file(self, me, pool, committed_sessions, storage, scratch):
        response = _upload(me, "nosession.fit", fit_file(with_session=False))
        pool.drain()

        assert read_job(committed_sessions, uuid.UUID(response.json()["id"])).error_code == "invalid_file"
        assert activities_of(committed_sessions, me.user.id) == []
        assert list(storage.list_keys("activity_files", "files/")) == []
        assert file_rows(committed_sessions) == []
        assert os.listdir(scratch) == []


class TestAFileTheParserCannotRead:
    def test_is_the_files_fault_an_invalid_file_and_no_error_of_the_servers(
        self, me, pool, committed_sessions, caplog, scratch
    ):
        broken = activity_gpx().replace(b"<time>", b"<note>").replace(b"</time>", b"</note>")

        with caplog.at_level(logging.DEBUG):
            response = _upload(me, "broken.gpx", broken)
            pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "invalid_file")
        assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
        assert os.listdir(scratch) == []


def _sleep_in_child(*_args) -> None:
    time.sleep(30)


def _spin_in_child(*_args) -> None:
    while True:
        pass


def _allocate_in_child(*_args) -> int:
    return len(bytearray(512 * 1024 * 1024))


def _exit_in_child(*_args) -> None:
    os._exit(3)


@pytest.fixture
def process_isolation(app, platform):
    """Attach the test platform with ``process://`` isolation, so a parse runs in a child process under its limits."""
    import main

    main.attach_platform(app, dataclasses.replace(platform, isolation=ProcessIsolation()))


@pytest.mark.usefixtures("process_isolation")
class TestAFileTheParserCannotFinish:
    """The parse runs in a child process: too much CPU or memory is the file's fault, a stall or crash the server's."""

    def _upload_with(self, me, pool, monkeypatch, target, **budgets):
        monkeypatch.setattr(file_import_integration, "parse_reporting_warnings", target)
        for name, value in budgets.items():
            monkeypatch.setattr(pipeline_service, name, value)
        response = _upload(me, "ride.gpx", activity_gpx())
        pool.drain()
        return response

    def test_one_that_spends_more_cpu_than_a_file_may_is_an_invalid_file(
        self, me, pool, committed_sessions, monkeypatch, caplog
    ):
        with caplog.at_level(logging.WARNING):
            response = self._upload_with(me, pool, monkeypatch, _spin_in_child, _PARSE_CPU_SECONDS=1)

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "invalid_file")
        assert activities_of(committed_sessions, me.user.id) == []
        [record] = [r for r in caplog.records if r.getMessage() == "An activity file took too long to parse"]
        assert record.levelno == logging.WARNING

    def test_one_that_waits_past_the_timeout_within_its_cpu_is_a_processing_failure(
        self, me, pool, committed_sessions, monkeypatch
    ):
        # A parse held up by a busy host says nothing of the file, so it is not refused as invalid.
        response = self._upload_with(me, pool, monkeypatch, _sleep_in_child, _PARSE_TIMEOUT_SECONDS=0.5)

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")

    @pytest.mark.skipif(sys.platform != "linux", reason="jasil applies memory limits only on Linux")
    def test_one_that_needs_more_memory_than_a_file_may_use_is_an_invalid_file(
        self, me, pool, committed_sessions, monkeypatch, caplog
    ):
        with caplog.at_level(logging.WARNING):
            response = self._upload_with(
                me, pool, monkeypatch, _allocate_in_child, _PARSE_MEMORY_LIMIT_BYTES=256 * 1024 * 1024
            )

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "invalid_file")
        [record] = [r for r in caplog.records if r.getMessage() == "An activity file needed too much memory to parse"]
        assert record.levelno == logging.WARNING

    def test_a_parser_that_crashes_is_a_processing_failure(self, me, pool, committed_sessions, monkeypatch):
        response = self._upload_with(me, pool, monkeypatch, _exit_in_child)

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.error_code) == ("failed", "processing_failed")


_get_parser = parser_registry.get_parser


def _warning_parser(file_extension: str):
    parser = _get_parser(file_extension)

    def parse(*args):
        warnings.warn("invalid field size 1 in definition message @ 556 for type uint32", stacklevel=1)
        return parser(*args)

    return parse


class TestAFileTheParserReadsPastADefect:
    def test_is_imported_and_the_parsers_warnings_are_logged_with_the_file(
        self, me, pool, committed_sessions, monkeypatch, caplog, capfd
    ):
        monkeypatch.setattr(parser_registry, "get_parser", _warning_parser)

        with caplog.at_level(logging.WARNING):
            response = _upload(me, "ride.gpx", activity_gpx())
            pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert row.status == "completed"
        [record] = [r for r in caplog.records if r.getMessage() == "An activity file breaks its format"]
        assert record.levelno == logging.WARNING
        assert record.file.endswith(".gpx")
        assert record.user_id == me.user.id
        assert record.warnings == ("invalid field size 1 in definition message @ 556 for type uint32",)
        assert record.warning_count == 1
        assert "invalid field size" not in capfd.readouterr().err


class TestTheOwnersContext:
    def test_the_owners_timezone_applies_to_a_file_with_no_position(self, make_signed_in, committed_sessions, pool):
        tokyo = make_signed_in(timezone="Asia/Tokyo")

        _upload(tokyo, "treadmill.fit", fit_file(with_gps=False))
        pool.drain()

        (activity,) = activities_of(committed_sessions, tokyo.user.id)
        assert activity.timezone == "Asia/Tokyo"

    def test_the_server_timezone_applies_when_the_owner_has_none(self, make_signed_in, committed_sessions, pool):
        plain = make_signed_in(timezone=None)

        _upload(plain, "treadmill.fit", fit_file(with_gps=False))
        pool.drain()

        (activity,) = activities_of(committed_sessions, plain.user.id)
        assert activity.timezone == core_config.settings.TZ

    @pytest.mark.parametrize(("units", "lap_metres"), [("metric", (1000, 1100)), ("imperial", (1600, 1700))])
    def test_the_owners_units_set_the_length_of_an_automatic_lap(
        self, make_signed_in, committed_sessions, pool, units, lap_metres
    ):
        owner = make_signed_in(units=units)

        _upload(owner, "long.gpx", long_gpx(kilometres=5.2))
        pool.drain()

        (activity,) = activities_of(committed_sessions, owner.user.id)
        with committed_sessions() as db:
            first = db.scalars(
                select(lap_models.ActivityLaps)
                .where(lap_models.ActivityLaps.activity_id == activity.id)
                .order_by(lap_models.ActivityLaps.start_time)
            ).first()
        assert first is not None
        assert lap_metres[0] <= first.total_distance <= lap_metres[1]


class TestAGzippedFile:
    """A ``.gz`` member of a bulk import: the archive is decompressed to a temporary copy that never outlives it."""

    def _import(self, me, members: dict[str, bytes]):
        return me.client.post(f"{_API}/activities/bulk-import", files={"file": ("export.zip", zip_of(members))})

    def test_is_decompressed_imported_and_leaves_no_temporary_copy(
        self, me, pool, committed_sessions, scratch, storage
    ):
        response = self._import(me, {"ride.gpx.gz": gzip.compress(activity_gpx())})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        (activity,) = activities_of(committed_sessions, me.user.id)
        assert (row.files_done, row.files_failed) == (1, 0)
        assert retained_file(activity.id, storage) == (".gpx", activity_gpx())
        assert os.listdir(scratch) == []

    def test_one_that_decompresses_to_an_unsupported_payload_fails_and_leaves_no_temporary_copy(
        self, me, pool, committed_sessions, scratch
    ):
        response = self._import(me, {"notes.txt.gz": gzip.compress(b"hello"), "ok.gpx": activity_gpx()})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_failed) == (1, 1)
        assert os.listdir(scratch) == []

    def test_one_whose_content_the_parser_refuses_fails_without_touching_the_rest(
        self, me, pool, committed_sessions, scratch
    ):
        response = self._import(me, {"empty.gpx.gz": gzip.compress(EMPTY_GPX), "ok.gpx": activity_gpx()})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_done, row.files_failed) == (1, 1)
        assert os.listdir(scratch) == []


class TestAProviderFile:
    def test_a_file_the_pipeline_refuses_is_skipped_and_the_session_stays_usable(
        self, me, committed_sessions, tmp_path
    ):
        refused = tmp_path / "empty.gpx"
        refused.write_bytes(EMPTY_GPX)
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())
        source = ingestion_integration.UploadSource()

        with committed_sessions() as db:
            assert ingestion_integration.ingest_activity_file(me.user.id, str(refused), db, source=source) is None
            stored = ingestion_integration.ingest_activity_file(me.user.id, str(good), db, source=source)

        assert stored is not None and len(stored) == 1

    def test_an_outage_is_raised_so_the_window_retries(self, me, committed_sessions, tmp_path, break_storage):
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())
        break_storage(save=StorageBackendUnavailableError("storage is down"))

        with committed_sessions() as db, pytest.raises(StorageBackendUnavailableError):
            ingestion_integration.ingest_activity_file(
                me.user.id, str(good), db, source=ingestion_integration.UploadSource()
            )

    @pytest.mark.usefixtures("process_isolation")
    def test_a_parser_that_crashes_is_raised_so_the_window_retries(self, me, committed_sessions, tmp_path, monkeypatch):
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())
        monkeypatch.setattr(file_import_integration, "parse_reporting_warnings", _exit_in_child)

        with committed_sessions() as db, pytest.raises(core_exceptions.ServiceUnavailableError):
            ingestion_integration.ingest_activity_file(
                me.user.id, str(good), db, source=ingestion_integration.UploadSource()
            )
        assert activities_of(committed_sessions, me.user.id) == []

    def test_a_staged_row_released_before_the_attach_is_raised_so_the_window_retries(
        self, me, committed_sessions, tmp_path, monkeypatch
    ):
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())
        release_staged_row_once(monkeypatch)

        with committed_sessions() as db, pytest.raises(core_exceptions.StagedFileReleasedError):
            ingestion_integration.ingest_activity_file(
                me.user.id, str(good), db, source=ingestion_integration.UploadSource()
            )
        assert activities_of(committed_sessions, me.user.id) == []

    def test_a_file_with_an_unsupported_extension_is_refused_and_the_session_stays_usable(
        self, me, committed_sessions, tmp_path
    ):
        refused = tmp_path / "notes.txt"
        refused.write_bytes(b"hello")

        with committed_sessions() as db:
            assert (
                ingestion_integration.ingest_activity_file(
                    me.user.id, str(refused), db, source=ingestion_integration.UploadSource()
                )
                is None
            )

    def test_an_owner_without_privacy_settings_is_refused_rather_than_imported_with_guessed_defaults(
        self, me, committed_sessions, tmp_path
    ):
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())
        with committed_sessions() as db:
            db.execute(text("DELETE FROM users_privacy_settings WHERE user_id = :id"), {"id": me.user.id})
            db.commit()

        with committed_sessions() as db:
            assert (
                ingestion_integration.ingest_activity_file(
                    me.user.id, str(good), db, source=ingestion_integration.UploadSource()
                )
                is None
            )
        assert activities_of(committed_sessions, me.user.id) == []

    def test_a_file_for_an_owner_that_does_not_exist_is_refused(self, committed_sessions, tmp_path):
        good = tmp_path / "good.gpx"
        good.write_bytes(activity_gpx())

        with committed_sessions() as db:
            assert (
                ingestion_integration.ingest_activity_file(
                    uuid.uuid4(), str(good), db, source=ingestion_integration.UploadSource()
                )
                is None
            )
