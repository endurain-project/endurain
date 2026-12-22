"""Garmin-export bulk import: the summary files, how an activity finds its entry, and the export layout."""

import dataclasses
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
from sqlalchemy import select

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.bulk_import_service as ingestion_bulk_import
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.garmin.bulk_import_service as garmin_bulk
import modules.garmin.integration_service as garmin_integration
from tests._factories.activities import make_parsed_activity
from tests._factories.garmin import activity_gpx
from tests._factories.users import make_user

_API = core_config.ROOT_PATH
_START = datetime(2026, 1, 16, 3, 28, 23, tzinfo=UTC)
_SUMMARY = "DI_CONNECT/DI-Connect-Fitness/athlete@example.com_0_summarizedActivities.json"
_UPLOADED = "DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1"


def _entry(activity_id: Any = 21562025206, *, name: Any = "Auckland Cycling", start: datetime = _START, **fields):
    """One activity as a Garmin export's summary lists it."""
    return {
        "activityId": activity_id,
        "name": name,
        "activityType": "cycling",
        "startTimeGmt": start.timestamp() * 1000,
        **fields,
    }


def _summary(*entries: dict[str, Any]) -> bytes:
    """A summary file as a Garmin export writes it."""
    return json.dumps([{"summarizedActivitiesExport": list(entries)}]).encode()


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return out.getvalue()


def _source(members: dict[str, bytes]) -> garmin_bulk.GarminBulkImportSource:
    return garmin_bulk._build_source(uuid.uuid4(), lambda name, _max: members.get(name), list(members))


def _metadata(members: dict[str, bytes], start: datetime) -> ingestion_integration.BulkImportMetadata:
    activity = make_parsed_activity(uuid.uuid4(), start=start).activity
    return _source(members).metadata_for("a.fit", activity)


class TestAMultisportFileInAGarminExport:
    def test_the_parent_takes_its_entry_and_the_legs_take_nothing(self):
        members = {_SUMMARY: _summary(_entry(21562025206, name="Race", start=_START))}
        source = _source(members)
        parent = make_parsed_activity(uuid.uuid4(), start=_START).activity
        legs = [make_parsed_activity(uuid.uuid4(), start=_START + timedelta(hours=hour)).activity for hour in range(3)]

        group = source.group_metadata("a.fit", parent, legs, "0" * 64)

        assert group.parent == source.metadata_for("a.fit", parent)
        assert group.parent.garmin_activity_id == "21562025206"
        assert group.legs == (ingestion_integration.BulkImportMetadata(),) * 3
        assert group.unmatched == 0


class TestAGarminExportImport:
    @pytest.fixture(autouse=True)
    def _registered(self, monkeypatch):
        """The durable profile, so the test runs the staged import itself, with Garmin Connect registered."""
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        settings = jasil_settings.get_settings()
        jasil_settings.configure(dataclasses.replace(settings, jobs=dataclasses.replace(settings.jobs, enabled=True)))
        provider_registry.clear()
        garmin_integration.register_activity_provider()
        yield
        provider_registry.clear()

    def _import(self, sign_in, committed_sessions, members: dict[str, bytes]):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        client = sign_in(user).client
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "garmin"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )
        assert response.status_code == 202, response.text
        ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        )
        job = client.get(f"{_API}/jobs/{response.json()['id']}").json()
        with committed_sessions() as db:
            activities = list(
                db.scalars(select(activity_models.Activity).where(activity_models.Activity.user_id == user.id))
            )
            sources = sorted(
                (source.kind, source.external_id, source.channel, source.precedence)
                for activity in activities
                for source in activity.sources
            )
        return user, job, activities, sources

    def test_an_activity_takes_its_name_and_garmin_connect_id_from_the_summary(self, sign_in, committed_sessions):
        _user, job, activities, sources = self._import(
            sign_in,
            committed_sessions,
            {_SUMMARY: _summary(_entry()), f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START, name="Ride Workout")},
        )

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        (activity,) = activities
        assert activity.name == "Auckland Cycling"
        assert activity.garminconnect_activity_id == 21562025206
        assert sources == [("file", None, "bulk_import", 1), ("garmin", "21562025206", "bulk_import", 1)]

    def test_the_job_counts_no_gear_as_the_format_imports_none(self, sign_in, committed_sessions):
        _user, job, _activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {_SUMMARY: _summary(_entry()), f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START)},
        )

        assert job["status"] == "succeeded"
        assert [job[name] for name in ("gear_created", "gear_skipped", "components_created", "components_skipped")] == [
            None
        ] * 4

    def test_a_garmin_connect_sync_then_knows_the_activity_is_stored(self, sign_in, committed_sessions):
        user, _job, _activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {_SUMMARY: _summary(_entry()), f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START)},
        )

        with committed_sessions() as db:
            assert ingestion_integration.is_provider_activity_stored(user.id, "garmin", "21562025206", db)

    def test_an_activity_no_summary_entry_lists_keeps_its_own_name_and_has_no_garmin_id(
        self, sign_in, committed_sessions
    ):
        _user, job, activities, sources = self._import(
            sign_in,
            committed_sessions,
            {
                _SUMMARY: _summary(_entry(start=_START + timedelta(days=1))),
                f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START, name="Ride Workout"),
            },
        )

        assert job["status"] == "succeeded"
        assert [activity.name for activity in activities] == ["Ride Workout"]
        assert sources == [("file", None, "bulk_import", 1)]

    def test_an_export_without_a_summary_fails_the_job_and_imports_nothing(self, sign_in, committed_sessions):
        _user, job, activities, _sources = self._import(
            sign_in, committed_sessions, {f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START)}
        )

        assert (job["status"], job["error_code"]) == ("failed", "invalid_file")
        assert activities == []


class TestMatching:
    def test_the_entry_starting_in_the_same_second_names_the_activity(self):
        members = {_SUMMARY: _summary(_entry(), _entry(7, name="Other", start=_START + timedelta(seconds=30)))}

        assert _metadata(members, _START + timedelta(milliseconds=400)) == ingestion_integration.BulkImportMetadata(
            listed=True, name="Auckland Cycling", garmin_activity_id="21562025206"
        )

    def test_the_only_entry_within_a_minute_names_the_activity(self):
        members = {_SUMMARY: _summary(_entry(start=_START + timedelta(seconds=60)))}

        assert _metadata(members, _START).garmin_activity_id == "21562025206"

    def test_two_entries_within_a_minute_name_neither_so_close_activities_cannot_swap_names(self):
        members = {
            _SUMMARY: _summary(
                _entry(1, start=_START - timedelta(seconds=20)), _entry(2, start=_START + timedelta(seconds=20))
            )
        }

        assert _metadata(members, _START) == ingestion_integration.BulkImportMetadata()

    def test_two_entries_in_the_same_second_name_neither(self):
        members = {_SUMMARY: _summary(_entry(1), _entry(2, name="Other"))}

        assert _metadata(members, _START) == ingestion_integration.BulkImportMetadata()

    def test_an_entry_more_than_a_minute_away_is_another_activity(self):
        members = {_SUMMARY: _summary(_entry(start=_START + timedelta(seconds=61)))}

        assert _metadata(members, _START) == ingestion_integration.BulkImportMetadata()

    def test_the_leg_of_a_multisport_activity_is_left_to_its_parent(self):
        members = {
            _SUMMARY: _summary(_entry(1, name="Triathlon", parentId=None), _entry(2, name="Swim leg", parentId=1))
        }

        assert _metadata(members, _START) == ingestion_integration.BulkImportMetadata(
            listed=True, name="Triathlon", garmin_activity_id="1"
        )

    def test_the_parts_of_a_summary_are_read_together_and_an_entry_listed_twice_counts_once(self):
        other_part = _SUMMARY.replace("_0_", "_1_")
        members = {
            _SUMMARY: _summary(_entry(1, name="Ride")),
            other_part: _summary(_entry(1, name="Ride"), _entry(2, name="Run", start=_START + timedelta(days=1))),
        }

        assert _metadata(members, _START).garmin_activity_id == "1"
        assert _metadata(members, _START + timedelta(days=1)).garmin_activity_id == "2"


class TestSummary:
    def test_an_entry_without_a_name_gives_only_its_id(self):
        members = {_SUMMARY: _summary(_entry(name=""))}

        assert _metadata(members, _START) == ingestion_integration.BulkImportMetadata(
            listed=True, garmin_activity_id="21562025206"
        )

    @pytest.mark.parametrize(
        "entry",
        [
            pytest.param(_entry(None), id="no id"),
            pytest.param(_entry("12a"), id="id not a number"),
            pytest.param(_entry(10**19), id="id too long"),
            pytest.param(_entry(True), id="id a boolean"),
            pytest.param({**_entry(), "startTimeGmt": None}, id="no start"),
            pytest.param({**_entry(), "startTimeGmt": "yesterday"}, id="start not a number"),
        ],
    )
    def test_an_entry_without_a_usable_id_or_start_is_skipped(self, entry):
        assert _metadata({_SUMMARY: _summary(entry)}, _START) == ingestion_integration.BulkImportMetadata()

    def test_an_id_written_as_text_is_kept(self):
        assert _metadata({_SUMMARY: _summary(_entry("21562025206"))}, _START).garmin_activity_id == "21562025206"

    @pytest.mark.parametrize(
        "content",
        [
            pytest.param(b"{not json", id="not json"),
            pytest.param(b"\xff\xfe", id="not text"),
            pytest.param(json.dumps({"activities": []}).encode(), id="another shape"),
            pytest.param(json.dumps([{"summarizedActivitiesExport": "none"}]).encode(), id="entries not a list"),
        ],
    )
    def test_a_summary_that_cannot_be_read_is_not_a_garmin_export(self, content):
        with pytest.raises(core_exceptions.InvalidInputError):
            _source({_SUMMARY: content})

    def test_an_archive_without_a_summary_is_not_a_garmin_export(self):
        with pytest.raises(core_exceptions.InvalidInputError):
            _source({f"{_UPLOADED}/ride.fit": b"x"})


class TestExportLayout:
    def test_activity_files_are_the_supported_files_in_any_folder(self):
        is_activity = garmin_bulk._is_activity_member

        assert is_activity(f"{_UPLOADED}/ride.fit")
        assert is_activity("ride.gpx")
        assert is_activity("nested/run.tcx")
        assert is_activity("swim.fit.gz")
        assert not is_activity(_SUMMARY)
        assert not is_activity(f"{_UPLOADED}/.ride.fit")
        assert not is_activity("__MACOSX/ride.fit")
        assert not is_activity("DI_CONNECT/DI-Connect-User/user_profile.json")

    def test_the_export_is_its_activity_files_and_summary_parts_only(self):
        is_export = garmin_bulk._is_export_member

        assert is_export(_SUMMARY)
        assert is_export(_SUMMARY.replace("_0_", "_1_"))
        assert is_export(f"{_UPLOADED}/ride.fit")
        assert not is_export("DI_CONNECT/DI-Connect-User/user_profile.json")
        assert not is_export(f"__MACOSX/{_SUMMARY}")
        assert not is_export("__MACOSX/DI_CONNECT/DI-Connect-Uploaded-Files/ride.fit")
        assert not is_export("DI_CONNECT/DI-Connect-Fitness/.athlete_0_summarizedActivities.json")

    def test_the_format_is_registered_under_garmin_with_a_directory_per_user(self):
        provider_registry.clear()
        try:
            garmin_integration.register_activity_provider()
            registered = provider_registry.get_bulk_format("garmin")
            user_id = uuid.uuid4()

            assert registered is not None
            assert registered.drop_directory(user_id) == f"{core_config.settings.FILES_DIR}/garmin_import/{user_id}"
        finally:
            provider_registry.clear()
