"""Garmin-export bulk import: the summary files, how an activity finds its entry, and the export layout."""

import contextlib
import dataclasses
import io
import json
import pathlib
import time
import tracemalloc
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from typing import Any

import jasil.audit.models as audit_models
import jasil.runtime as platform_runtime
import jasil.settings as jasil_settings
import pytest
from sqlalchemy import select

import core.config as core_config
import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.bulk_import_service as ingestion_bulk_import
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.gears.gear.integration_service as gears_integration
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.bulk_import_service as garmin_bulk
import modules.integrations.garmin.gear_service as garmin_gear_service
import modules.integrations.garmin.integration_service as garmin_integration
import modules.users.users_default_gear.integration_service as users_default_gear_integration
from tests._factories import garmin as garmin_factories
from tests._factories.activities import make_parsed_activity
from tests._factories.garmin import activity_gpx
from tests._factories.gears import gear_payload, make_gear
from tests._factories.ingestion import fit_file, set_default_gear
from tests._factories.users import make_user
from tests.activities.activity_file_import import fit_files

_API = core_config.ROOT_PATH
_START = datetime(2026, 1, 16, 3, 28, 23, tzinfo=UTC)
_SUMMARY = "DI_CONNECT/DI-Connect-Fitness/athlete@example.com_0_summarizedActivities.json"
_UPLOADED = "DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1"
_GEAR = "DI_CONNECT/DI-Connect-Fitness/athlete@example.com_gear.json"
_DAY = date(2026, 1, 16)
_DAYS = "DI_CONNECT/DI-Connect-Aggregator/UDSFile_2026-01-01_2026-04-10.json"
_NIGHTS = "DI_CONNECT/DI-Connect-Wellness/2026-01-01_2026-04-10_1_sleepData.json"
_BODY = "DI_CONNECT/DI-Connect-Wellness/1_userBioMetrics.json"
_RIDE = activity_constants.ActivityType.RIDE
_RUN = activity_constants.ActivityType.RUN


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


def _piece(number: int = 1, name: str = "Roadie", *, kind: str = "Bike", **fields: Any) -> dict[str, Any]:
    """One gear piece as a Garmin export lists it."""
    return {
        "gearPk": number,
        "uuid": f"{number:032x}",
        "gearTypeName": kind,
        "gearStatusName": "active",
        "customMakeModel": name,
        "dateBegin": "2024-05-02",
        **fields,
    }


def _gear(
    *pieces: dict[str, Any], used: dict[int, list[int]] | None = None, defaults: list[tuple[str, int]] | None = None
) -> bytes:
    """A gear file as a Garmin export writes it: the pieces, the activities of each, and the default ones."""
    return json.dumps(
        [
            {
                "gearDTOS": list(pieces),
                "gearActivityDTOs": {
                    str(number): [{"gearPk": number, "activityId": activity_id} for activity_id in activity_ids]
                    for number, activity_ids in (used or {}).items()
                },
                "gearActivityTypeDTOS": [
                    {"activityType": activity_type, "gearPk": number, "defaultFlag": 1}
                    for activity_type, number in defaults or []
                ],
            }
        ]
    ).encode()


def _empty_objects(count: int) -> bytes:
    """JSON objects that take 3 bytes each in a file and some 70 in memory, without the list around them."""
    return b",".join([b"{}"] * count)


def _nested_lists(depth: int) -> bytes:
    """A JSON list inside a list inside a list, and so on."""
    return b"[" * depth + b"]" * depth


def _source(members: dict[str, bytes]) -> garmin_bulk.GarminBulkImportSource:
    return garmin_bulk._build_source(uuid.uuid4(), lambda name, _max: members.get(name), list(members))


def _metadata(members: dict[str, bytes], start: datetime, **file: Any) -> ingestion_integration.BulkImportMetadata:
    activity = make_parsed_activity(uuid.uuid4(), start=start, **file).activity
    return _source(members).metadata_for("a.fit", activity)


_MONITORING = fit_files.fit_file(fit_files.message("file_id", type=32, manufacturer=1, time_created=_START))


def _die(*_args: Any, **_kwargs: Any) -> None:
    raise RuntimeError("the worker died")


_GEAR_COUNTS = ("gear_created", "gear_skipped", "components_created", "components_skipped")


class TestAMultisportFileInAGarminExport:
    def _group(self, *entries: dict[str, Any], legs: int = 3):
        source = _source({_SUMMARY: _summary(_entry(1, name="Race", activityType="multi_sport"), *entries)})
        parent = make_parsed_activity(uuid.uuid4(), start=_START, activity_type=48).activity
        return source.group_metadata(
            "a.fit",
            parent,
            [
                make_parsed_activity(uuid.uuid4(), start=_START + timedelta(hours=hour, milliseconds=300)).activity
                for hour in range(legs)
            ],
            "0" * 64,
        )

    def test_each_leg_takes_the_entry_that_starts_with_it_but_not_its_garmin_connect_id(self):
        group = self._group(
            _entry(2, name="Swim", parentId=1),
            _entry(4, name="Run", parentId=1, start=_START + timedelta(hours=2), activityType="running"),
            _entry(5, name="Of another race", parentId=9, start=_START + timedelta(hours=1)),
        )

        assert (group.parent.name, group.parent.garmin_activity_id) == ("Race", "1")
        assert group.parent.activity_type is None, "whether a file is a multisport one follows from its legs"
        assert group.legs == (
            ingestion_integration.BulkImportMetadata(listed=True, name="Swim"),
            ingestion_integration.BulkImportMetadata(),
            ingestion_integration.BulkImportMetadata(listed=True, name="Run", activity_type=_RUN),
        )
        assert group.unmatched == 0

    def test_a_listed_leg_the_file_does_not_have_is_counted(self):
        group = self._group(_entry(2, parentId=1), _entry(3, parentId=1, start=_START + timedelta(hours=5)))

        assert group.unmatched == 1

    def test_two_listed_legs_in_the_same_second_name_neither(self):
        group = self._group(_entry(2, name="Swim", parentId=1), _entry(3, name="Run", parentId=1))

        assert group.legs[0] == ingestion_integration.BulkImportMetadata()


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

    @pytest.fixture
    def owner(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        return user

    def _send(self, client, members: dict[str, bytes]):
        return client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "garmin"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )

    def _import(self, sign_in, committed_sessions, members: dict[str, bytes], *, user=None):
        if user is None:
            with committed_sessions() as db:
                user = make_user(db)
                db.commit()
        client = sign_in(user).client
        response = self._send(client, members)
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

    def test_the_files_are_imported_from_the_zips_of_the_export_without_the_watchs_other_files(
        self, sign_in, committed_sessions
    ):
        monitoring = fit_files.fit_file(fit_files.message("file_id", type=32, manufacturer=1, time_created=_START))
        _user, job, activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {
                _SUMMARY: _summary(_entry(), _entry(2, name="Run", start=_START + timedelta(days=1))),
                f"{_UPLOADED}.zip": _zip({"1.gpx": activity_gpx(start=_START), "2.fit": monitoring}),
                f"{_UPLOADED[:-1]}2.zip": _zip({"3.gpx": activity_gpx(start=_START + timedelta(days=1))}),
                "DI_CONNECT/DI-Connect-Device/backup.zip": _zip({"settings.bin": b"x"}),
            },
        )

        assert (job["status"], job["files_total"], job["files_done"], job["files_failed"]) == ("succeeded", 2, 2, 0)
        assert job["files_left_out"] == 1
        assert sorted(activity.name for activity in activities) == ["Auckland Cycling", "Run"]

    def test_an_activity_takes_the_type_description_and_ratings_the_athlete_gave_it(self, sign_in, committed_sessions):
        entry = _entry(activityType="gravel_cycling", description="Windy", workoutRpe=70, workoutFeel=25)
        _user, _job, [activity], _sources = self._import(
            sign_in, committed_sessions, {_SUMMARY: _summary(entry), "ride.gpx": activity_gpx(start=_START)}
        )

        assert activity.activity_type == activity_constants.ActivityType.GRAVEL_RIDE.stored
        assert activity.description == "Windy"
        assert (activity.workout_rpe, activity.workout_feeling) == (70, 25)

    def test_the_ratings_a_file_records_are_kept(self, sign_in, committed_sessions):
        entry = _entry(activityType="running", workoutRpe=70, workoutFeel=25)
        _user, _job, [activity], _sources = self._import(
            sign_in,
            committed_sessions,
            {_SUMMARY: _summary(entry), "run.fit": fit_file(start=_START, workout_rpe=30, workout_feeling=75)},
        )

        assert (activity.workout_rpe, activity.workout_feeling) == (30, 75)

    def test_the_gear_comes_first_so_the_activities_link_to_it_and_a_second_import_adds_none(
        self, sign_in, committed_sessions, owner
    ):
        members = {
            _SUMMARY: _summary(_entry(7)),
            _GEAR: _gear(
                _piece(1, "Roadie"),
                _piece(2, "Acme S1", kind="Shoes", gearStatusName="retired", displayName="Old pair"),
                used={1: [7]},
                defaults=[("cycling", 1)],
            ),
            f"{_UPLOADED}.zip": _zip({"1.gpx": activity_gpx(start=_START)}),
        }

        _user, job, [activity], _sources = self._import(sign_in, committed_sessions, members, user=owner)

        assert [job[name] for name in _GEAR_COUNTS] == [2, 0, 0, 0]
        with committed_sessions() as db:
            gears = {gear.nickname: gear for gear in gears_integration.get_gear_user(owner.id, db)}
            defaults = users_default_gear_integration.get_default_gear_for_activity_type(owner.id, _RIDE.stored, db)
            rows = db.scalars(
                select(audit_models.AuditLog).where(
                    audit_models.AuditLog.action_id == garmin_audit_actions.GEAR_IMPORT.id
                )
            ).all()
            assert [row.details for row in rows] == [{"count": 2, "skipped": 0}]
        roadie, old_pair = gears["Roadie"], gears["Old pair"]
        assert (roadie.gear_type, roadie.active, roadie.acquired_on) == ("bike", True, date(2024, 5, 2))
        assert roadie.garminconnect_gear_id == f"{1:032x}"
        assert (old_pair.gear_type, old_pair.active) == ("shoes", False)
        assert activity.gear_ids == [roadie.id]
        assert defaults == [roadie.id]

        _user, again, activities, _sources = self._import(sign_in, committed_sessions, members, user=owner)
        assert [again[name] for name in _GEAR_COUNTS] == [0, 2, 0, 0]
        assert (again["files_done"], again["files_skipped"], len(activities)) == (1, 1, 1)

    def test_the_exports_default_gear_is_not_given_to_the_activities_it_lists_without_gear(
        self, sign_in, committed_sessions, owner
    ):
        _user, _job, activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {
                _SUMMARY: _summary(_entry(7, name="With"), _entry(8, name="Without", start=_START + timedelta(days=1))),
                _GEAR: _gear(_piece(1), used={1: [7]}, defaults=[("cycling", 1)]),
                "1.gpx": activity_gpx(start=_START),
                "2.gpx": activity_gpx(start=_START + timedelta(days=1)),
            },
            user=owner,
        )

        assert {activity.name: len(activity.gear_ids) for activity in activities} == {"With": 1, "Without": 0}
        with committed_sessions() as db:
            assert users_default_gear_integration.get_default_gear_for_activity_type(owner.id, _RIDE.stored, db)

    def test_the_legs_of_a_multisport_file_take_their_own_name_and_gear(self, sign_in, committed_sessions):
        legs = [
            _entry(index, name=f"Leg {index}", parentId=1, start=_START + timedelta(hours=index - 2), activityType=None)
            for index in (2, 3)
        ]
        _user, job, activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {
                _SUMMARY: _summary(_entry(1, name="Race", activityType="multi_sport"), *legs),
                _GEAR: _gear(_piece(1, "Acme S1", kind="Shoes"), used={1: [3]}),
                f"{_UPLOADED}.zip": _zip({"1.fit": fit_file(start=_START, activities=2, multisport=True)}),
            },
        )

        assert (job["status"], job["rows_unmatched"]) == ("succeeded", 0)
        stored = {activity.name: activity for activity in activities}
        assert sorted(stored) == ["Leg 2", "Leg 3", "Race"]
        assert [len(stored[name].gear_ids) for name in ("Race", "Leg 2", "Leg 3")] == [0, 0, 1]
        assert [stored[name].garminconnect_activity_id for name in ("Race", "Leg 2", "Leg 3")] == [1, None, None]

    def test_the_health_history_comes_with_the_activities_and_a_second_import_adds_none(
        self, sign_in, committed_sessions, owner
    ):
        members = {
            _SUMMARY: _summary(_entry()),
            _DAYS: json.dumps([garmin_factories.export_summary_day(_DAY, totalSteps=9000)]).encode(),
            _NIGHTS: json.dumps([garmin_factories.export_night(_DAY)]).encode(),
            _BODY: b"{",
            f"{_UPLOADED}.zip": _zip({"1.gpx": activity_gpx(start=_START)}),
        }

        _user, job, _activities, _sources = self._import(sign_in, committed_sessions, members, user=owner)

        nothing = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "files_failed": 0}
        assert (job["status"], job["files_done"]) == ("succeeded", 1)
        assert job["health_records"] == [
            {"kind": "steps", **nothing, "created": 1},
            {"kind": "weight", **nothing, "files_failed": 1},
            {"kind": "sleep", **nothing, "created": 1},
        ]
        client = sign_in(owner).client
        items = client.get(f"{_API}/activities/bulk-import/{job['id']}/items").json()["items"]
        assert [item["kind"] for item in items] == ["activity", "steps", "sleep"]
        [night] = client.get(f"{_API}/health/sleep").json()["items"]
        assert (night["date"], night["source"], night["total_sleep_seconds"]) == (_DAY.isoformat(), "garmin", 27000)

        _user, again, _activities, _sources = self._import(sign_in, committed_sessions, members, user=owner)
        assert [(health["created"], health["unchanged"]) for health in again["health_records"]] == [
            (0, 1),
            (0, 0),
            (0, 1),
        ]

    def test_an_export_without_health_files_reports_none(self, sign_in, committed_sessions):
        _user, job, _activities, _sources = self._import(
            sign_in, committed_sessions, {_SUMMARY: _summary(_entry()), "ride.gpx": activity_gpx(start=_START)}
        )

        assert job["health_records"] == []

    def test_a_run_that_dies_after_the_activities_imports_the_health_history_when_it_runs_again(
        self, sign_in, committed_sessions, owner, monkeypatch
    ):
        client = sign_in(owner).client
        members = {
            _SUMMARY: _summary(_entry()),
            _DAYS: json.dumps([garmin_factories.export_summary_day(_DAY, totalSteps=9000)]).encode(),
            "ride.gpx": activity_gpx(start=_START),
        }
        job_id = self._send(client, members).json()["id"]

        def run():
            platform = platform_runtime.get_active_platform()
            ingestion_bulk_import.run_bulk_import_job(uuid.UUID(job_id), platform.storage, platform.isolation)

        with monkeypatch.context() as crash:
            crash.setattr(ingestion_bulk_import, "_import_health", _die)
            with pytest.raises(RuntimeError):
                run()
        run()

        job = client.get(f"{_API}/jobs/{job_id}").json()
        assert (job["status"], job["files_done"], job["files_skipped"]) == ("succeeded", 1, 0)
        assert [health["created"] for health in job["health_records"]] == [1]

    @pytest.mark.parametrize(
        "content",
        [
            pytest.param(b"{not json", id="not json"),
            pytest.param(b'{"gearDTOS": []}', id="not a list"),
            pytest.param(b'[{"gearDTOS": [{"uuid": "a"}]}]', id="a piece without a number"),
            pytest.param(b'[{"gearDTOS": [{"gearPk": 1e999}]}]', id="an infinite number"),
            pytest.param(b'[{"gearDTOS": [], "padding": [%s]}]' % _empty_objects(1_100_000), id="too many values"),
            pytest.param(b'[{"gearDTOS": %s}]' % _nested_lists(1_000_000), id="nested too deeply"),
        ],
    )
    def test_a_gear_file_that_cannot_be_read_fails_the_import_and_stores_nothing(
        self, sign_in, committed_sessions, content
    ):
        _user, job, activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {_SUMMARY: _summary(_entry()), _GEAR: content, "ride.gpx": activity_gpx(start=_START)},
        )

        assert (job["status"], job["error_code"]) == ("failed", "invalid_gear_file")
        assert activities == []

    @pytest.mark.parametrize(
        "entries",
        [
            pytest.param(b"[%s]" % _empty_objects(1_100_000), id="too many values"),
            pytest.param(_nested_lists(1_000_000), id="nested too deeply"),
        ],
    )
    def test_a_summary_that_cannot_be_held_or_parsed_fails_the_import_and_stores_nothing(
        self, sign_in, committed_sessions, entries
    ):
        summary = b'[{"summarizedActivitiesExport":%s}]' % entries

        _user, job, activities, _sources = self._import(
            sign_in, committed_sessions, {_SUMMARY: summary, "ride.gpx": activity_gpx(start=_START)}
        )

        assert (job["status"], job["error_code"]) == ("failed", "invalid_file")
        assert activities == []

    def test_an_export_without_gear_counts_none(self, sign_in, committed_sessions):
        _user, job, _activities, _sources = self._import(
            sign_in, committed_sessions, {_SUMMARY: _summary(_entry()), "ride.gpx": activity_gpx(start=_START)}
        )

        assert job["status"] == "succeeded"
        assert [job[name] for name in _GEAR_COUNTS] == [0] * 4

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

    @pytest.mark.parametrize(
        "others",
        [
            pytest.param({}, id="health files alone"),
            pytest.param({_SUMMARY: _summary()}, id="a summary that lists nothing"),
            pytest.param({f"{_UPLOADED}.zip": _zip({"1.fit": _MONITORING})}, id="the watch's monitoring files"),
            pytest.param({f"{_UPLOADED}/1.fit": _MONITORING}, id="the same, extracted"),
        ],
    )
    @pytest.mark.parametrize("from_folder", [False, True])
    def test_an_export_without_activities_brings_in_its_health_history(
        self, sign_in, committed_sessions, owner, others, from_folder
    ):
        days = [garmin_factories.export_summary_day(_DAY, totalSteps=9000)]
        members = {_DAYS: json.dumps(days).encode(), **others}
        client = sign_in(owner).client
        if from_folder:
            for name, content in members.items():
                path = pathlib.Path(garmin_bulk.drop_directory_for(owner.id), name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            accepted = client.post(f"{_API}/activities/bulk-import/folder", params={"source": "garmin"})
        else:
            accepted = self._send(client, members)
        assert accepted.status_code == 202, accepted.text

        job_id = accepted.json()["id"]
        for _ in range(200):
            platform = platform_runtime.get_active_platform()
            ingestion_bulk_import.run_bulk_import_job(uuid.UUID(job_id), platform.storage, platform.isolation)
            job = client.get(f"{_API}/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.05)

        assert (job["status"], job["error_code"]) == ("succeeded", None)
        assert (job["files_total"], job["files_done"], job["files_failed"]) == (0, 0, 0)
        assert [(health["kind"], health["created"]) for health in job["health_records"]] == [("steps", 1)]

    def test_activities_next_to_health_files_without_a_summary_keep_what_their_files_say(
        self, sign_in, committed_sessions
    ):
        days = [garmin_factories.export_summary_day(_DAY, totalSteps=9000)]
        _user, job, activities, _sources = self._import(
            sign_in,
            committed_sessions,
            {
                _DAYS: json.dumps(days).encode(),
                f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START, name="Ride Workout"),
            },
        )

        assert job["status"] == "succeeded"
        assert [activity.name for activity in activities] == ["Ride Workout"]

    def test_an_export_without_activities_or_health_files_fails(self, sign_in, committed_sessions):
        _user, job, _activities, _sources = self._import(
            sign_in, committed_sessions, {_SUMMARY: _summary(), f"{_UPLOADED}.zip": _zip({"1.fit": _MONITORING})}
        )

        assert (job["status"], job["error_code"]) == ("failed", "no_activities_found")

    def test_an_export_without_a_summary_is_refused_and_stages_nothing(self, sign_in, committed_sessions, owner):
        response = self._send(sign_in(owner).client, {f"{_UPLOADED}/ride.gpx": activity_gpx(start=_START)})

        assert response.status_code == 400
        assert response.json()["type"].endswith("missing-manifest")
        with committed_sessions() as db:
            assert db.scalars(select(ingestion_models.ActivityIngestionJob)).all() == []


class TestTheGearOfAnExport:
    def _import(self, db, user_id, *files: bytes):
        members = {_GEAR.replace("_gear", f"_{index}_gear"): content for index, content in enumerate(files)}
        counts = garmin_gear_service.import_export_gear(user_id, lambda name, _max: members[name], members, db)
        return counts, {gear.nickname: gear for gear in gears_integration.get_gear_user(user_id, db)}

    def test_gear_the_user_has_is_skipped_by_its_garmin_id_and_by_its_name(self, db):
        user = make_user(db)
        make_gear(db, user.id, nickname="ROADIE")
        gears_integration.create_multiple_gears(
            [gear_payload("Renamed since", user_id=user.id, garminconnect_gear_id=f"{2:032x}")], user.id, db
        )

        counts, gears = self._import(db, user.id, _gear(_piece(1), _piece(2, "Gravel"), _piece(3, "New")))

        assert (len(counts.gear_ids), counts.gear_skipped) == (1, 2)
        assert sorted(gears) == ["New", "ROADIE", "Renamed since"]

    def test_a_piece_listed_twice_is_stored_once(self, db):
        user = make_user(db)

        counts, gears = self._import(
            db, user.id, _gear(_piece(1)), _gear(_piece(1), _piece(2, "Copy", uuid=f"{1:032x}"))
        )

        assert (len(counts.gear_ids), counts.gear_skipped) == (1, 1)
        assert len(gears) == 1

    @pytest.mark.parametrize(
        "broken", [{"customMakeModel": ""}, {"customMakeModel": None}, {"customMakeModel": "a\x00b"}, {"uuid": 5}]
    )
    def test_a_piece_that_cannot_be_stored_is_skipped_without_the_rest(self, db, broken):
        user = make_user(db)

        counts, gears = self._import(db, user.id, _gear({**_piece(1), **broken}, _piece(2, "Good")))

        assert (len(counts.gear_ids), counts.gear_skipped) == (1, 1)
        assert sorted(gears) == ["Good"]

    def test_a_long_name_is_cut_and_a_missing_date_is_today(self, db):
        user = make_user(db)

        _counts, gears = self._import(db, user.id, _gear(_piece(1, "word " * 80, dateBegin=None)))

        [(name, gear)] = gears.items()
        assert len(name) <= 250
        assert name.endswith("word")
        assert gear.acquired_on is not None

    def test_a_default_is_set_only_where_there_is_none_and_no_two_pieces_claim_it(self, db, monkeypatch):
        user = make_user(db)
        own = make_gear(db, user.id, nickname="Own")
        set_default_gear(db, user.id, ride=[own.id])

        content = _gear(
            _piece(1, "Roadie"),
            _piece(2, "Fast", kind="Shoes"),
            _piece(3, "Slow", kind="Shoes"),
            _piece(4, "Trail", kind="Shoes"),
            defaults=[("cycling", 1), ("running", 2), ("running", 3), ("trail_running", 4), ("no_such_type", 4)],
        )
        _counts, gears = self._import(db, user.id, content)
        monkeypatch.setattr(core_database, "SessionLocal", lambda: contextlib.nullcontext(db))
        source = garmin_bulk._build_source(
            user.id, lambda name, _max: content if name == _GEAR else _summary(), [_SUMMARY, _GEAR]
        )
        source.finish(db)

        def default(activity_type: activity_constants.ActivityType) -> list[uuid.UUID]:
            return users_default_gear_integration.get_default_gear_for_activity_type(user.id, activity_type.stored, db)

        assert default(_RIDE) == [own.id]
        assert default(_RUN) == []
        assert default(activity_constants.ActivityType.TRAIL_RUN) == [gears["Trail"].id]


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


class TestTheTypeOfAnActivity:
    """Garmin Connect's type wins over the file's, unless it only says less."""

    @pytest.mark.parametrize(
        ("garmin_type", "file_type", "expected"),
        [
            pytest.param("trail_running", "RUN", "TRAIL_RUN", id="finer, same sport"),
            pytest.param("running", "RIDE", "RUN", id="generic, another sport"),
            pytest.param("Road_Biking", "RUN", "RIDE", id="any case"),
            pytest.param("running", "TRAIL_RUN", None, id="generic, same sport"),
            pytest.param("cycling", "GRAVEL_RIDE", None, id="generic cycling"),
            pytest.param("not_a_type", "RIDE", None, id="unknown"),
            pytest.param(None, "RIDE", None, id="none"),
            pytest.param(12, "RIDE", None, id="not text"),
            pytest.param("multi_sport", "RIDE", None, id="multisport in Garmin Connect only"),
            pytest.param("running", "MULTISPORT", None, id="multisport in the file only"),
        ],
    )
    def test_is_garmin_connects_when_it_says_more(self, garmin_type, file_type, expected):
        members = {_SUMMARY: _summary(_entry(activityType=garmin_type))}
        types = activity_constants.ActivityType

        metadata = _metadata(members, _START, activity_type=types[file_type].stored)

        assert metadata.activity_type == (None if expected is None else types[expected])


class TestSummary:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("workoutRpe", 0, id="exertion below its scale"),
            pytest.param("workoutRpe", 110, id="exertion above its scale"),
            pytest.param("workoutRpe", "50", id="exertion as text"),
            pytest.param("workoutRpe", 55.5, id="exertion not whole"),
            pytest.param("workoutFeel", -1, id="feeling below its scale"),
            pytest.param("workoutFeel", True, id="feeling a boolean"),
            pytest.param("description", "  ", id="blank description"),
            pytest.param("description", "a\x00b", id="description with a NUL"),
            pytest.param("description", ["a"], id="description not text"),
        ],
    )
    def test_a_value_that_cannot_be_stored_is_left_out_without_the_rest(self, field, value):
        metadata = _metadata({_SUMMARY: _summary(_entry(**{field: value}))}, _START)

        assert metadata == ingestion_integration.BulkImportMetadata(
            listed=True, name="Auckland Cycling", garmin_activity_id="21562025206"
        )

    def test_a_long_name_is_cut_at_a_word(self):
        name = _metadata({_SUMMARY: _summary(_entry(name="word " * 80))}, _START).name

        assert name is not None
        assert len(name) <= 250
        assert name.endswith("word")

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
            pytest.param(b'[{"summarizedActivitiesExport":[%s]}]' % _empty_objects(1_100_000), id="too many values"),
            pytest.param(b'[{"summarizedActivitiesExport":%s}]' % _nested_lists(1_000_000), id="nested too deeply"),
        ],
    )
    def test_a_summary_that_cannot_be_read_is_not_a_garmin_export(self, content):
        with pytest.raises(core_exceptions.InvalidInputError):
            _source({_SUMMARY: content})

    def test_a_summary_in_many_parts_takes_no_more_memory_than_its_largest_part(self):
        part = _summary(*(_entry(n, start=_START + timedelta(minutes=n), laps=[{}] * 500) for n in range(1, 101)))

        def peak(parts: int) -> int:
            members = {_SUMMARY.replace("_0_", f"_{n}_"): part for n in range(parts)}
            tracemalloc.start()
            try:
                assert len(_source(members).entries_by_second) == 100
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()

        assert peak(8) < 1.5 * peak(1)

    def test_a_summary_may_list_as_many_activities_as_an_archive_may_hold_files(self):
        def parts(count: int) -> dict[str, bytes]:
            entries = [b'{"activityId":%d,"startTimeGmt":%d}' % (n, n * 1000) for n in range(1, count + 1)]
            halves = entries[: count // 2], entries[count // 2 :]
            return {
                _SUMMARY.replace("_0_", f"_{n}_"): b'[{"summarizedActivitiesExport":[%s]}]' % b",".join(half)
                for n, half in enumerate(halves)
            }

        assert len(_source(parts(100_000)).entries_by_second) == 100_000
        with pytest.raises(core_exceptions.InvalidInputError):
            _source(parts(100_001))

    def test_a_description_is_cut_to_what_an_activity_stores(self):
        assert _metadata({_SUMMARY: _summary(_entry(description="a" * 3000))}, _START).description == "a" * 2500

    def test_an_archive_without_a_summary_is_not_a_garmin_export(self):
        with pytest.raises(core_exceptions.MissingManifestError):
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

    def test_the_export_is_its_activity_files_the_zips_of_them_its_summary_its_gear_and_its_health_only(self):
        is_export = garmin_bulk._is_export_member

        assert is_export(_SUMMARY)
        assert is_export(_SUMMARY.replace("_0_", "_1_"))
        assert is_export(f"{_UPLOADED}/ride.fit")
        assert is_export(f"{_UPLOADED}.zip")
        assert is_export(_GEAR)
        assert is_export(_DAYS)
        assert is_export(_NIGHTS)
        assert not is_export("DI_CONNECT/DI-Connect-Device/backup.zip")
        assert not is_export(f"__MACOSX/{_GEAR}")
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
