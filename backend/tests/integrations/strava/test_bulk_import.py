"""Strava-export bulk import: the manifest, the gear and photos it names, and the pieces of the export layout."""

import csv
import gzip
import hashlib
import io
import logging
import os
import tempfile
import uuid
import zipfile
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jasil.audit.models as audit_models
import jasil.runtime as platform_runtime
import pytest
from jasil.providers import StorageBackendUnavailableError
from PIL import Image
from sqlalchemy import select

import core.config as core_config
import core.exceptions as core_exceptions
import core.file_uploads as file_uploads
import core.text_imports as core_text_imports
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.bulk_import_service as ingestion_bulk_import
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.activities.activity_media.models as activity_media_models
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.bulk_import_service as strava_bulk
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.gear_service as strava_gear_service
import modules.integrations.strava.integration_service as strava_integration
from tests._factories.activities import make_activity
from tests._factories.gears import gear_payload, make_gear
from tests._factories.ingestion import fit_file, set_default_gear, stage_job
from tests._factories.strava import french_manifest
from tests._factories.users import make_user

_API = core_config.ROOT_PATH
_HEADER = (
    "Activity ID,Activity Date,Activity Name,Activity Type,Activity Description,Elapsed Time,Filename,"
    "Activity Gear,Activity Private Note,Media\n"
)
_DATE = "Oct 21, 2023, 7:41:47 AM"
_LATER = "Oct 22, 2023, 7:41:47 AM"
_LATEST = "Oct 23, 2023, 7:41:47 AM"
_LATEST_2 = "Oct 24, 2023, 7:41:47 AM"


def _row(**fields: str) -> dict[str, str]:
    return {
        "Activity ID": "1",
        "Activity Date": _DATE,
        "Activity Name": "Run",
        "Activity Type": "Run",
        "Activity Description": "",
        "Filename": "activities/1.gpx",
        "Activity Gear": "",
        "Activity Private Note": "",
        "Media": "",
        **fields,
    }


def _csv(*rows: dict[str, str]) -> bytes:
    columns = _HEADER.strip().split(",")
    body = "".join(",".join(f'"{row.get(column, "")}"' for column in columns) + "\n" for row in rows)
    return (_HEADER + body).encode()


def _manifest(*rows: dict[str, str]) -> strava_bulk.StravaActivitiesManifest:
    """Parse rows through the manifest reader, as an import does."""
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "activities.csv")
        with open(path, "wb") as handle:
            handle.write(_csv(*rows))
        manifest = strava_bulk.parse_activities_manifest(path)
    assert manifest is not None
    return manifest


def _metadata(file_name: str = "1.gpx", names=None, **fields: str) -> activity_ingestion_contracts.BulkImportMetadata:
    """The metadata of the one manifest row built from ``fields``, listed under ``file_name``."""
    manifest = _manifest(_row(Filename=f"activities/{file_name}", **fields))
    return strava_bulk.build_metadata(file_name, manifest, names)


_WIDE_HEADER = [
    "Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description", "Elapsed Time",
    "Distance", "Max Heart Rate", "Activity Private Note", "Activity Gear", "Filename", "Elapsed Time",
    "Moving Time", "Distance", "Max Speed", "Average Speed", "Elevation Gain", "Elevation Loss",
    "Max Heart Rate", "Average Heart Rate", "Perceived Exertion", "Media",
]  # fmt: skip
_WIDE_DEFAULTS = {
    "Activity ID": "5", "Activity Date": _DATE, "Activity Name": "Run", "Activity Type": "Run",
    "Activity Description": "", "Elapsed Time": "1:00:00", "Distance": "1,800", "Max Heart Rate": "170",
    "Activity Private Note": "", "Activity Gear": "", "Filename": "activities/w.fit", "Elapsed Time#2": "3600.5",
    "Moving Time": "3500", "Distance#2": "1800.5", "Max Speed": "4.5", "Average Speed": "3.5",
    "Elevation Gain": "120.4", "Elevation Loss": "80", "Max Heart Rate#2": "172", "Average Heart Rate": "150",
    "Perceived Exertion": "8.0", "Media": "",
}  # fmt: skip


def _wide_csv(*rows: dict[str, str]) -> bytes:
    """A manifest with the duplicated headers of a real export; ``Name#2`` overrides a header's second column."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(_WIDE_HEADER)
    for row in rows:
        values = {**_WIDE_DEFAULTS, **row}
        seen: dict[str, int] = {}
        cells = []
        for name in _WIDE_HEADER:
            seen[name] = seen.get(name, 0) + 1
            cells.append(values[name if seen[name] == 1 else f"{name}#{seen[name]}"])
        writer.writerow(cells)
    return out.getvalue().encode()


def _jpeg(colour: str | tuple[int, int, int] = "red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (20, 10), colour).save(out, "JPEG")
    return out.getvalue()


def _gpx(start: datetime) -> bytes:
    def moment(i: int) -> str:
        return (start + timedelta(seconds=10 * i)).strftime("%Y-%m-%dT%H:%M:%SZ")

    points = "".join(
        f'<trkpt lat="38.7{i}" lon="-9.1{i}"><ele>{10 + i}</ele><time>{moment(i)}</time></trkpt>' for i in range(6)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="test" '
        'xmlns="http://www.topografix.com/GPX/1/1"><trk><name>From the file</name><type>running</type>'
        f"<trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return out.getvalue()


def _reader(members: dict[str, bytes], reads: list[str] | None = None):
    """A member reader over a dict, recording each read, as the ingestion's reader answers it."""

    def read(name: str, max_bytes: int) -> bytes | None:
        if reads is not None:
            reads.append(name)
        return members.get(name)

    return read


class TestAStravaExportImport:
    @pytest.fixture(autouse=True)
    def _registered(self, durable_jobs, tmp_path):
        provider_registry.clear()
        strava_integration.register_activity_provider()
        yield
        provider_registry.clear()

    def test_the_activities_take_their_name_gear_and_photos_from_the_manifest(self, sign_in, committed_sessions):
        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)
        with committed_sessions() as db:
            user = make_user(db)
            gears_integration.create_multiple_gears(
                [gear_payload("Pegasus", user_id=user.id, gear_type="shoes")], user.id, db
            )
            db.commit()
        archive = _zip(
            {
                "activities.csv": _csv(
                    _row(
                        **{
                            "Activity Name": "Morning run",
                            "Activity Description": "From Strava",
                            "Activity Gear": "Pegasus",
                            "Activity ID": "987",
                            "Media": "media/photo.jpg",
                        }
                    )
                ),
                "activities/1.gpx": _gpx(start),
                "media/photo.jpg": _jpeg(),
            }
        )
        client = sign_in(user).client

        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", archive, "application/zip")},
        )
        assert response.status_code == 202, response.text
        ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        )

        job = client.get(f"{_API}/jobs/{response.json()['id']}").json()
        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        with committed_sessions() as db:
            (activity,) = db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
            )
            gear = gears_integration.get_gear_user(user.id, db)[0]
            media = db.scalars(
                select(activity_media_models.ActivityMedia).where(
                    activity_media_models.ActivityMedia.activity_id == activity.id
                )
            ).all()
        assert (activity.name, activity.description, activity.gear_ids) == ("Morning run", "From Strava", [gear.id])
        assert activity.strava_activity_id == 987
        assert sorted(
            (source.kind, source.external_id, source.channel, source.precedence) for source in activity.sources
        ) == [
            ("file", None, "bulk_import", 1),
            ("strava", "987", "bulk_import", 0),
        ]
        assert len(media) == 1

    def _import_one_gpx(self, sign_in, committed_sessions, *, user=None, **fields: str):
        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)
        if user is None:
            with committed_sessions() as db:
                user = make_user(db)
                db.commit()
        archive = _zip({"activities.csv": _csv(_row(**fields)), "activities/1.gpx": _gpx(start)})
        client = sign_in(user).client
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", archive, "application/zip")},
        )
        assert response.status_code == 202, response.text
        ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        )
        job = client.get(f"{_API}/jobs/{response.json()['id']}").json()
        with committed_sessions() as db:
            activities = db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
            ).all()
        return job, activities

    @pytest.mark.parametrize(
        ("csv_type", "csv_gear", "stored_type", "gear_kind"),
        [
            ("Ride", "Roadie", activity_constants.ActivityType.RIDE, "bike"),
            ("Crossfit", "", activity_constants.ActivityType.CROSSFIT, None),
        ],
        ids=["a bike for a ride", "no gear for crossfit"],
    )
    def test_the_gear_is_resolved_for_the_type_the_row_gives_not_the_files(
        self, sign_in, committed_sessions, csv_type, csv_gear, stored_type, gear_kind
    ):
        with committed_sessions() as db:
            user = make_user(db)
            shoes = make_gear(db, user.id, nickname="Pegasus", gear_type="shoes")
            bike = make_gear(db, user.id, nickname="Roadie", gear_type="bike")
            set_default_gear(db, user.id, run=[shoes.id])
            db.commit()

        _job, (activity,) = self._import_one_gpx(
            sign_in, committed_sessions, user=user, **{"Activity Type": csv_type, "Activity Gear": csv_gear}
        )

        assert activity.activity_type == stored_type.stored
        assert activity.gear_ids == ([bike.id] if gear_kind else [])

    def _post_archive(self, sign_in, committed_sessions, members: dict[str, bytes]):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        client = sign_in(user).client
        return client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )

    def test_an_export_zipped_inside_its_folder_is_refused_at_the_request(self, sign_in, committed_sessions):
        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)

        response = self._post_archive(
            sign_in,
            committed_sessions,
            {"export_1/activities.csv": _csv(_row()), "export_1/activities/1.gpx": _gpx(start)},
        )

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:export-in-folder"
        assert "contents" in response.json()["detail"]

    def test_an_archive_without_activities_csv_is_refused_at_the_request(self, sign_in, committed_sessions):
        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)

        response = self._post_archive(sign_in, committed_sessions, {"activities/1.gpx": _gpx(start)})

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:missing-manifest"

    def test_operating_system_metadata_is_neither_counted_nor_imported(self, sign_in, committed_sessions):
        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)

        response = self._post_archive(
            sign_in,
            committed_sessions,
            {
                "activities.csv": _csv(_row()),
                "activities/1.gpx": _gpx(start),
                "__MACOSX/activities/._1.gpx": b"apple double",
                "__MACOSX/activities/1.gpx": _gpx(start),
            },
        )

        assert response.status_code == 202, response.text
        assert response.json()["files_total"] == 1

    @pytest.mark.parametrize("name", ["Run\x00one", "Run\u202eone", "   "], ids=["nul", "bidi-control", "blank"])
    def test_a_manifest_name_the_display_name_rule_refuses_leaves_the_files_own_name(
        self, sign_in, committed_sessions, name
    ):
        job, [activity] = self._import_one_gpx(sign_in, committed_sessions, **{"Activity Name": name})

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        assert activity.name == "From the file"

    def test_a_manifest_description_with_a_nul_imports_with_the_nul_dropped(self, sign_in, committed_sessions):
        job, [activity] = self._import_one_gpx(sign_in, committed_sessions, **{"Activity Description": "tempo\x00 run"})

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        assert activity.description == "tempo run"

    def test_an_imported_note_is_stored_and_a_non_owner_never_reads_it(self, sign_in, committed_sessions):
        with committed_sessions() as db:
            owner, stranger = make_user(db), make_user(db)
            db.commit()
        job, [activity] = self._import_one_gpx(
            sign_in, committed_sessions, user=owner, **{"Activity Private Note": "left knee hurts"}
        )
        assert (job["status"], activity.private_notes) == ("succeeded", "left knee hurts")
        with committed_sessions() as db:
            db.get(
                activity_models.Activity, activity.id
            ).visibility = activity_constants.ActivityVisibility.PUBLIC.stored
            db.commit()
        url = f"{_API}/activities/{activity.id}"

        seen_by_owner = sign_in(owner).client.get(url)
        seen_by_stranger = sign_in(stranger).client.get(url)

        assert seen_by_owner.json()["private_notes"] == "left knee hurts"
        assert seen_by_stranger.status_code == 200
        assert seen_by_stranger.json()["private_notes"] is None
        assert "left knee" not in seen_by_stranger.text

    def _post_export(self, client, archive: bytes):
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", archive, "application/zip")},
        )
        assert response.status_code == 202, response.text
        ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        )
        return client.get(f"{_API}/jobs/{response.json()['id']}").json()

    def test_a_name_over_250_characters_imports_cut_at_a_word_boundary(self, sign_in, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        name = " ".join(f"word{index:03d}" for index in range(40))
        archive = _zip(
            {
                "activities.csv": _csv(_row(**{"Activity Name": name})),
                "activities/1.gpx": _gpx(datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)),
            }
        )

        job = self._post_export(sign_in(user).client, archive)

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        with committed_sessions() as db:
            (activity,) = db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
            )
        assert len(activity.name) <= 250
        assert activity.name == name[: name.rindex(" ", 0, 251)]

    def test_a_corrupt_photo_leaves_the_activity_imported_the_file_done_and_a_rerun_clean(
        self, sign_in, committed_sessions, monkeypatch
    ):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        client = sign_in(user).client
        archive = _zip(
            {
                "activities.csv": _csv(_row(Media="media/bad.jpg|media/good.jpg")),
                "activities/1.gpx": _gpx(datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)),
                "media/bad.jpg": _jpeg("blue"),
                "media/good.jpg": _jpeg(),
            }
        )
        # The upload check refuses a damaged member, so the damage is met only when the staged blob differs from
        # what was validated: the read of that member fails as a damaged one does.
        read_member = ingestion_bulk_import.core_file_uploads.read_zip_member

        def read_zip_member(zip_ref, member_name, *, max_bytes):
            if member_name == "media/bad.jpg":
                raise zipfile.BadZipFile("Bad CRC-32 for file 'media/bad.jpg'")
            return read_member(zip_ref, member_name, max_bytes=max_bytes)

        monkeypatch.setattr(ingestion_bulk_import.core_file_uploads, "read_zip_member", read_zip_member)
        data = archive

        first = self._post_export(client, data)
        second = self._post_export(client, data)

        assert [(job["status"], job["files_done"], job["files_failed"]) for job in (first, second)] == [
            ("succeeded", 1, 0)
        ] * 2
        with committed_sessions() as db:
            activities = db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
            ).all()
            media = db.scalars(select(activity_media_models.ActivityMedia)).all()
        assert len(activities) == 1
        assert [medium.activity_id for medium in media] == [activities[0].id]


_GEAR_MEMBERS = {
    "bikes.csv": b"Bike Name,Bike Brand,Bike Model\nRoadie,Acme,R1\n",
    "shoes.csv": b"Shoe Name,Shoe Brand,Shoe Model\n,Acme,S1\n",
    "components.csv": b"Bike Name,Component Type,Component Brand,Component Model\nRoadie,Chain,Acme,C1\n",
}
_GEAR_COUNTS = ("gear_created", "gear_skipped", "components_created", "components_skipped")


class TestAStravaExportsGear:
    @pytest.fixture(autouse=True)
    def _registered(self, durable_jobs):
        provider_registry.clear()
        strava_integration.register_activity_provider()
        yield
        provider_registry.clear()

    @pytest.fixture
    def owner(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        return user

    def _export(self, *, rides: int = 1, **members: bytes) -> dict[str, bytes]:
        """An export of ``rides`` rides on the bike "Roadie", with the files of ``members`` at its top level."""
        rows = []
        files = {}
        for index in range(1, rides + 1):
            rows.append(
                _row(
                    **{
                        "Activity ID": str(index),
                        "Activity Date": f"Oct {20 + index}, 2023, 7:41:47 AM",
                        "Activity Type": "Ride",
                        "Activity Gear": "Roadie",
                        "Filename": f"activities/{index}.gpx",
                    }
                )
            )
            files[f"activities/{index}.gpx"] = _gpx(datetime(2023, 10, 20 + index, 7, 41, 47, tzinfo=UTC))
        return {"activities.csv": _csv(*rows), **files, **members}

    def _accept(self, client, members: dict[str, bytes]) -> uuid.UUID:
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )
        assert response.status_code == 202, response.text
        return uuid.UUID(response.json()["id"])

    def _batch(self, job_id: uuid.UUID) -> bool:
        platform = platform_runtime.get_active_platform()
        return ingestion_bulk_import.run_bulk_import_job(job_id, platform.storage, platform.isolation)

    def _import(self, client, members: dict[str, bytes]) -> dict:
        job_id = self._accept(client, members)
        self._batch(job_id)
        return client.get(f"{_API}/jobs/{job_id}").json()

    def _stored(self, committed_sessions, user):
        """The user's gear by nickname, their components and their activities."""
        with committed_sessions() as db:
            gears = {gear.nickname: gear for gear in gears_integration.get_gear_user(user.id, db)}
            components = gear_components_integration.get_gear_components_user(user.id, db)
            activities = db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
            ).all()
            return gears, components, [(activity.name, activity.gear_ids) for activity in activities]

    def test_the_gear_is_imported_first_so_the_activities_link_to_it(self, sign_in, committed_sessions, owner):
        job = self._import(sign_in(owner).client, self._export(**_GEAR_MEMBERS))

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        assert tuple(job[name] for name in _GEAR_COUNTS) == (2, 0, 1, 0)
        gears, components, activities = self._stored(committed_sessions, owner)
        assert sorted(gears) == ["Acme S1", "Roadie"]
        assert [(c.gear_id, c.type) for c in components] == [(gears["Roadie"].id, "chain")]
        assert [gear_ids for _name, gear_ids in activities] == [[gears["Roadie"].id]]
        with committed_sessions() as db:
            audited = db.scalars(
                select(audit_models.AuditLog.action_id).where(audit_models.AuditLog.action_id.like("strava.%"))
            ).all()
        assert sorted(audited) == sorted(
            [strava_audit_actions.GEAR_IMPORT.id] * 2 + [strava_audit_actions.COMPONENTS_IMPORT.id]
        )

    def test_the_gear_and_components_created_are_recorded_on_the_job(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client
        with committed_sessions() as db:
            make_gear(db, owner.id, nickname="Roadie")
            db.commit()

        job = self._import(client, self._export(**_GEAR_MEMBERS))

        gears, [component], _activities = self._stored(committed_sessions, owner)
        items = ingestion_models.ActivityIngestionJobItem
        with committed_sessions() as db:
            rows = db.scalars(select(items).where(items.activity_id.is_(None)).order_by(items.id)).all()
        assert [(str(row.job_id), row.outcome) for row in rows] == [(job["id"], "created")] * 2
        assert [(row.gear_id, row.component_id) for row in rows] == [(gears["Acme S1"].id, None), (None, component.id)]

    def test_an_export_in_french_imports_its_gear_and_its_activities_with_and_without_a_file(
        self, sign_in, committed_sessions, owner
    ):
        cells = {1: "21 oct. 2023, 07:41:47", 2: "Sortie", 3: "Vélo", 11: "Roadie", 15: "1800.0", 17: "9000.0"}
        with_file = {**cells, 0: "1", 12: "activities/1.gpx"}
        without_file = {**cells, 0: "2", 1: "22 oct. 2023, 07:41:47", 2: "Sans fichier"}
        no_such_file = {
            **without_file,
            0: "3",
            1: "23 oct. 2023, 07:41:47",
            2: "Yoga du soir",
            3: "Sport inconnu",
            11: "",
        }
        members = {
            "activities.csv": french_manifest(with_file, without_file, no_such_file),
            "activities/1.gpx": _gpx(datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)).replace(b"running", b"cycling"),
            "bikes.csv": "Nom,Marque,Modèle,Sports par défaut\nRoadie,Acme,R1,Vélo\n".encode(),
        }

        job = self._import(sign_in(owner).client, members)

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 3, 0)
        with committed_sessions() as db:
            stored = db.scalars(
                select(activity_models.Activity)
                .where(activity_models.Activity.user_id == owner.id)
                .order_by(activity_models.Activity.start_time)
            ).all()
            [bike] = gears_integration.get_gear_user(owner.id, db)
            # The files of the export say what "Vélo" is; no file says what the last sport is.
            ride, workout = activity_constants.ActivityType.RIDE.stored, activity_constants.ActivityType.WORKOUT.stored
            assert [(a.name, a.activity_type, a.start_time, a.strava_activity_id, a.gear_ids) for a in stored] == [
                ("Sortie", ride, datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC), 1, [bike.id]),
                ("Sans fichier", ride, datetime(2023, 10, 22, 7, 41, 47, tzinfo=UTC), 2, [bike.id]),
                ("Yoga du soir", workout, datetime(2023, 10, 23, 7, 41, 47, tzinfo=UTC), 3, []),
            ]

    def test_importing_the_export_again_creates_no_gear(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client
        export = self._export(**_GEAR_MEMBERS)
        self._import(client, export)

        job = self._import(client, export)

        assert job["status"] == "succeeded"
        assert tuple(job[name] for name in _GEAR_COUNTS) == (0, 2, 0, 1)
        gears, components, _activities = self._stored(committed_sessions, owner)
        assert (len(gears), len(components)) == (2, 1)

    def test_an_import_over_several_batches_imports_the_gear_once(
        self, sign_in, committed_sessions, owner, monkeypatch
    ):
        monkeypatch.setattr(ingestion_bulk_import, "_BATCH_MAX_FILES", 1)
        client = sign_in(owner).client
        job_id = self._accept(client, self._export(rides=3, **_GEAR_MEMBERS))

        batches = 1
        while self._batch(job_id):
            batches += 1

        job = client.get(f"{_API}/jobs/{job_id}").json()
        assert (batches, job["status"], job["files_done"]) == (3, "succeeded", 3)
        assert tuple(job[name] for name in _GEAR_COUNTS) == (2, 0, 1, 0)

    def test_an_export_without_gear_files_records_zero_counts(self, sign_in, committed_sessions, owner):
        job = self._import(sign_in(owner).client, self._export())

        assert (job["status"], job["files_done"]) == ("succeeded", 1)
        assert tuple(job[name] for name in _GEAR_COUNTS) == (0, 0, 0, 0)

    @pytest.mark.parametrize(
        "members",
        [
            {"bikes.csv": b"Bike Name,Bike Brand\nRoadie,Acme\n"},
            {**_GEAR_MEMBERS, "components.csv": b"Bike Name,Component Type\nRoadie,Chain\n"},
            {**_GEAR_MEMBERS, "shoes.csv": b"Shoe Name,Shoe Brand,Shoe Model\nRacer\n"},
            {**_GEAR_MEMBERS, "shoes.csv": b"Shoe Name,Shoe Brand,Shoe Model\nRacer," + b"a" * 251 + b",S1\n"},
        ],
        ids=["bikes-missing-a-column", "components-missing-columns", "shoes-short-row", "brand-too-long-to-store"],
    )
    def test_a_gear_file_that_cannot_be_read_fails_the_import_and_stores_nothing(
        self, sign_in, committed_sessions, owner, members
    ):
        job = self._import(sign_in(owner).client, self._export(**members))

        assert (job["status"], job["error_code"]) == ("failed", "invalid_gear_file")
        assert (job["files_total"], job["files_done"], job["files_failed"]) == (1, 0, 0)
        assert [job[name] for name in _GEAR_COUNTS] == [None] * 4
        assert self._stored(committed_sessions, owner) == ({}, [], [])

    def test_a_folder_import_packs_the_gear_files_and_leaves_them_in_the_folder(
        self, committed_sessions, owner, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(core_config.settings, "FILES_DIR", str(tmp_path / "activity_files"))
        platform = platform_runtime.get_active_platform()
        folder = Path(strava_bulk.drop_directory_for(owner.id))
        (folder / "activities").mkdir(parents=True)
        for name, content in self._export(**_GEAR_MEMBERS).items():
            (folder / name).write_bytes(content)
        with committed_sessions() as db:
            job = stage_job(db, owner.id, kind=ingestion_constants.IngestionJobKind.BULK_IMPORT, import_source="strava")
            db.commit()

        ingestion_bulk_import.feed_archive_from_directory(
            job.id, owner.id, "strava", str(folder), platform.storage, platform.isolation
        )
        self._batch(job.id)

        gears, components, activities = self._stored(committed_sessions, owner)
        assert (sorted(gears), len(components), len(activities)) == (["Acme S1", "Roadie"], 1, 1)
        assert sorted(path.name for path in folder.rglob("*") if path.is_file()) == sorted(
            ["activities.csv", *_GEAR_MEMBERS]
        )


_TRIATHLON_START = datetime(2026, 1, 15, 8, 0, tzinfo=UTC)
_LEG_DATES = ("Jan 15, 2026, 8:00:00 AM", "Jan 15, 2026, 9:00:00 AM", "Jan 15, 2026, 10:00:00 AM")
_LEG_SHOES = ("Pegasus", "Vaporfly", "Zoom")


def _leg_row(index: int, **fields: str) -> dict[str, str]:
    """The manifest row of one leg of the triathlon: its own date, name, type, shoes, id, photo and file copy."""
    return _row(
        **{
            "Activity ID": str(100 + index),
            "Activity Date": _LEG_DATES[index],
            "Activity Name": f"Leg {index}",
            "Activity Type": "Walk" if index == 1 else "Run",
            "Activity Description": f"About leg {index}",
            "Activity Private Note": f"Note {index}",
            "Activity Gear": _LEG_SHOES[index],
            "Filename": f"activities/copy{index}.fit",
            "Media": f"media/photo{index}.jpg",
            **fields,
        }
    )


def _triathlon() -> bytes:
    return fit_file(start=_TRIATHLON_START, activities=3, multisport=True)


class TestAMultisportExport:
    """Strava lists each leg of a multisport file as an activity of its own, with a copy of the file per row."""

    @pytest.fixture(autouse=True)
    def _registered(self, durable_jobs, tmp_path):
        provider_registry.clear()
        strava_integration.register_activity_provider()
        yield
        provider_registry.clear()

    @pytest.fixture
    def owner(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            gears_integration.create_multiple_gears(
                [gear_payload(name, user_id=user.id, gear_type="shoes") for name in _LEG_SHOES], user.id, db
            )
            db.commit()
        return user

    def _import(self, sign_in, user, members: dict[str, bytes]) -> dict:
        client = sign_in(user).client
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )
        assert response.status_code == 202, response.text
        while ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        ):
            pass
        return client.get(f"{_API}/jobs/{response.json()['id']}").json()

    def _export(self, rows: list[dict[str, str]], **members: bytes) -> dict[str, bytes]:
        """An export of the triathlon: a copy under each row's file name, and a photo per leg."""
        files = {row["Filename"]: _triathlon() for row in rows}
        photos = {f"media/photo{index}.jpg": _jpeg((index * 40, 10, 10)) for index in range(3)}
        return {"activities.csv": _csv(*rows), **files, **photos, **members}

    def _stored(self, committed_sessions, user):
        with committed_sessions() as db:
            rows = list(
                db.scalars(
                    select(activity_models.Activity)
                    .where(activity_models.Activity.user_id == user.id)
                    .order_by(
                        activity_models.Activity.start_time, activity_models.Activity.parent_activity_id.nulls_first()
                    )
                )
            )
            media = db.scalars(select(activity_media_models.ActivityMedia)).all()
            shoes = {gear.nickname: gear.id for gear in gears_integration.get_gear_user(user.id, db)}
            for row in rows:
                row.sources  # noqa: B018 - loaded before the session closes
        [parent] = [row for row in rows if row.parent_activity_id is None]
        legs = [row for row in rows if row.parent_activity_id is not None]
        return parent, legs, media, shoes

    def test_every_leg_takes_its_own_row_and_the_parent_every_id_and_photo_whichever_copy_comes_first(
        self, sign_in, committed_sessions, owner
    ):
        # The last leg's copy sorts first, so the group is stored from a copy that is not the first leg's.
        rows = [
            _leg_row(2, Filename="activities/a.fit"),
            _leg_row(1, Filename="activities/b.fit"),
            _leg_row(0, Filename="activities/c.fit"),
        ]

        job = self._import(sign_in, owner, self._export(rows))

        assert (job["status"], job["files_total"], job["files_done"], job["files_skipped"], job["files_failed"]) == (
            "succeeded",
            3,
            3,
            2,
            0,
        )
        assert job["rows_unmatched"] == 0
        parent, legs, media, shoes = self._stored(committed_sessions, owner)
        assert (parent.name, parent.description, parent.gear_ids) == ("Leg 0", "About leg 0", [])
        assert len(legs) == 3
        assert [leg.name for leg in legs] == ["Leg 0", "Leg 1", "Leg 2"]
        assert [leg.description for leg in legs] == ["About leg 0", "About leg 1", "About leg 2"]
        assert [leg.private_notes for leg in legs] == ["Note 0", "Note 1", "Note 2"]
        assert [leg.activity_type for leg in legs] == [
            activity_constants.ActivityType.RUN.stored,
            activity_constants.ActivityType.WALK.stored,
            activity_constants.ActivityType.RUN.stored,
        ]
        assert [leg.gear_ids for leg in legs] == [[shoes[name]] for name in _LEG_SHOES]
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]
        assert not [source for leg in legs for source in leg.sources if source.kind == "strava"]
        assert len(media) == 3
        assert {medium.activity_id for medium in media} == {parent.id}

    @pytest.mark.parametrize(
        ("csv_type", "csv_gear", "stored_type", "bike_gear"),
        [
            ("Ride", "Roadie", activity_constants.ActivityType.RIDE, True),
            ("Crossfit", "", activity_constants.ActivityType.CROSSFIT, False),
        ],
        ids=["a bike for a ride", "no gear for crossfit"],
    )
    def test_a_legs_gear_is_resolved_for_the_type_its_row_gives_not_the_files(
        self, sign_in, committed_sessions, csv_type, csv_gear, stored_type, bike_gear
    ):
        with committed_sessions() as db:
            user = make_user(db)
            shoes = make_gear(db, user.id, nickname="Pegasus", gear_type="shoes")
            bike = make_gear(db, user.id, nickname="Roadie", gear_type="bike")
            set_default_gear(db, user.id, run=[shoes.id])
            db.commit()
        rows = [
            _leg_row(0, **{"Activity Gear": ""}),
            _leg_row(1, **{"Activity Type": csv_type, "Activity Gear": csv_gear}),
            _leg_row(2, **{"Activity Gear": ""}),
        ]

        self._import(sign_in, user, self._export(rows))

        _parent, legs, _media, _shoes = self._stored(committed_sessions, user)
        assert [leg.gear_ids for leg in legs] == [[shoes.id], [bike.id] if bike_gear else [], [shoes.id]]
        assert legs[1].activity_type == stored_type.stored

    def test_a_rerun_of_the_export_changes_nothing_and_counts_every_copy_skipped(
        self, sign_in, committed_sessions, owner
    ):
        rows = [_leg_row(index) for index in range(3)]
        export = self._export(rows)
        self._import(sign_in, owner, export)
        before = self._stored(committed_sessions, owner)

        job = self._import(sign_in, owner, export)

        assert (job["files_done"], job["files_skipped"], job["rows_unmatched"]) == (3, 3, 0)
        after = self._stored(committed_sessions, owner)
        assert [row.id for row in (before[0], *before[1])] == [row.id for row in (after[0], *after[1])]
        assert len(after[2]) == 3

    def test_a_row_one_second_off_its_leg_start_gives_that_leg_no_row_data_and_is_counted(
        self, sign_in, committed_sessions, owner
    ):
        rows = [_leg_row(0), _leg_row(1, **{"Activity Date": "Jan 15, 2026, 9:00:01 AM"}), _leg_row(2)]

        job = self._import(sign_in, owner, self._export(rows))

        assert (job["status"], job["files_done"], job["files_skipped"], job["rows_unmatched"]) == ("succeeded", 3, 2, 1)
        parent, legs, _media, shoes = self._stored(committed_sessions, owner)
        assert len(legs) == 3
        assert [leg.name for leg in legs] == ["Leg 0", legs[1].name, "Leg 2"]
        assert legs[1].name != "Leg 1"
        assert legs[1].gear_ids == []
        assert legs[2].gear_ids == [shoes["Zoom"]]
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]

    def test_the_parent_links_to_its_first_legs_strava_activity_not_the_id_of_a_row_that_no_leg_took(
        self, sign_in, committed_sessions, owner
    ):
        # Leg 1's row is dated off its leg and its copy sorts first: the group is stored with that row's id as its own.
        rows = [
            _leg_row(1, Filename="activities/a.fit", **{"Activity Date": "Jan 15, 2026, 9:00:01 AM"}),
            _leg_row(0, Filename="activities/b.fit"),
            _leg_row(2, Filename="activities/c.fit"),
        ]

        self._import(sign_in, owner, self._export(rows))

        parent, _legs, _media, _shoes = self._stored(committed_sessions, owner)
        assert [source.external_id for source in parent.sources if source.kind == "strava"] == ["100", "102", "101"]
        assert parent.strava_activity_id == 100

    def test_a_date_written_in_another_language_names_the_parent_from_the_storing_copy_and_keeps_every_id(
        self, sign_in, committed_sessions, owner
    ):
        rows = [_leg_row(index, **{"Activity Date": f"15 janv. 2026 à 0{8 + index}:00:00"}) for index in range(3)]

        job = self._import(sign_in, owner, self._export(rows))

        assert (job["status"], job["files_done"], job["files_skipped"], job["rows_unmatched"]) == ("succeeded", 3, 2, 3)
        parent, legs, media, _shoes = self._stored(committed_sessions, owner)
        assert len(legs) == 3
        assert parent.name == "Leg 0"
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]
        assert len(media) == 3

    def test_copies_split_across_batches_store_the_group_once_with_every_id(
        self, sign_in, committed_sessions, owner, monkeypatch
    ):
        monkeypatch.setattr(ingestion_bulk_import, "_BATCH_MAX_FILES", 1)
        rows = [_leg_row(2, Filename="activities/a.fit"), _leg_row(1), _leg_row(0, Filename="activities/z.fit")]

        job = self._import(sign_in, owner, self._export(rows))

        assert (job["status"], job["files_done"], job["files_skipped"], job["rows_unmatched"]) == ("succeeded", 3, 2, 0)
        parent, legs, media, _shoes = self._stored(committed_sessions, owner)
        assert [leg.name for leg in legs] == ["Leg 0", "Leg 1", "Leg 2"]
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]
        assert {medium.activity_id for medium in media} == {parent.id}
        assert len(media) == 3

    def test_a_gzipped_multisport_export_gives_every_leg_its_row(self, sign_in, committed_sessions, owner):
        rows = [_leg_row(index, Filename=f"activities/copy{index}.fit.gz") for index in range(3)]
        members = self._export(rows)
        for row in rows:
            members[row["Filename"]] = gzip.compress(_triathlon())

        job = self._import(sign_in, owner, members)

        assert (job["status"], job["files_done"], job["files_skipped"], job["rows_unmatched"]) == ("succeeded", 3, 2, 0)
        parent, legs, _media, shoes = self._stored(committed_sessions, owner)
        assert [leg.name for leg in legs] == ["Leg 0", "Leg 1", "Leg 2"]
        assert [leg.gear_ids for leg in legs] == [[shoes[name]] for name in _LEG_SHOES]
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]

    def test_a_copy_missing_from_the_archive_gives_its_leg_no_row_data_but_the_group_is_imported(
        self, sign_in, committed_sessions, owner
    ):
        rows = [_leg_row(0), _leg_row(1), _leg_row(2)]
        members = self._export(rows)
        del members["activities/copy1.fit"]

        job = self._import(sign_in, owner, members)

        assert (job["status"], job["files_done"], job["rows_unmatched"]) == ("succeeded", 2, 0)
        parent, legs, _media, _shoes = self._stored(committed_sessions, owner)
        assert len(legs) == 3
        assert legs[1].name != "Leg 1"
        assert (legs[0].name, legs[2].name) == ("Leg 0", "Leg 2")
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == ["100", "102"]

    def test_a_group_imported_before_gains_the_missing_ids_and_photos_but_its_legs_are_left_as_they_are(
        self, sign_in, committed_sessions, owner
    ):
        rows = [_leg_row(index) for index in range(3)]
        # What the importer left before every row counted: only the first leg's copy stored the group, with its
        # row's name, id and photos, and the legs kept the file's names.
        self._import(sign_in, owner, self._export([rows[0]]))
        before_parent, before_legs, before_media, _shoes = self._stored(committed_sessions, owner)
        assert len(before_media) == 1
        assert [source.external_id for source in before_parent.sources if source.kind == "strava"] == ["100"]
        with committed_sessions() as db:
            for leg in before_legs:
                db.get(activity_models.Activity, leg.id).name = f"Edited {leg.name}"
            db.commit()

        job = self._import(sign_in, owner, self._export(rows))

        assert (job["files_done"], job["files_skipped"]) == (3, 3)
        parent, legs, media, _shoes = self._stored(committed_sessions, owner)
        assert parent.id == before_parent.id
        assert sorted(source.external_id for source in parent.sources if source.kind == "strava") == [
            "100",
            "101",
            "102",
        ]
        assert len(media) == 3
        assert {medium.activity_id for medium in media} == {parent.id}
        assert [leg.name for leg in legs] == [f"Edited {leg.name}" for leg in before_legs]
        assert [leg.gear_ids for leg in legs] == [leg.gear_ids for leg in before_legs]


_STARTS = ("2023-10-21T07:41:47", "2023-10-21T08:41:47", "2023-10-21T09:41:47")
_DATES = ("Oct 21, 2023, 7:41:47 AM", "Oct 21, 2023, 8:41:47 AM", "Oct 21, 2023, 9:41:47 AM")
_FILE = b"the multisport file"
_HASH = hashlib.sha256(_FILE).hexdigest()


class TestGroupMetadata:
    """The rows of a multisport file are those dated at a leg's start whose member is the file."""

    def _rows(self, *files: str, **fields: str) -> list[dict[str, str]]:
        return [
            _row(
                **{
                    "Activity ID": str(10 + index),
                    "Activity Date": _DATES[index],
                    "Activity Name": f"Leg {index}",
                    "Filename": f"activities/{name}",
                    **fields,
                }
            )
            for index, name in enumerate(files)
        ]

    def _source(self, rows, members=None, reads=None, **fields):
        return strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(*rows), read_member=_reader(members or {}, reads), **fields
        )

    def _group(self, source, file_name="a.fit", content_hash=_HASH):
        legs = [_activity(start) for start in _STARTS]
        return source.group_metadata(file_name, _activity(_STARTS[0]), legs, content_hash)

    def test_a_source_without_a_manifest_gives_the_defaults(self):
        group = strava_bulk.StravaBulkImportSource().group_metadata(
            "a.fit", _activity(), [_activity(), _activity()], _HASH
        )

        assert group == activity_ingestion_contracts.GroupMetadata(
            parent=activity_ingestion_contracts.BulkImportMetadata(),
            legs=(activity_ingestion_contracts.BulkImportMetadata(),) * 2,
        )

    def test_the_generic_source_gives_the_parents_metadata_and_nothing_for_the_legs(self):
        group = activity_ingestion_contracts.BulkImportSource().group_metadata(
            "a.fit", _activity(), [_activity(), _activity()], _HASH
        )

        assert group == activity_ingestion_contracts.GroupMetadata(
            parent=activity_ingestion_contracts.BulkImportMetadata(),
            legs=(activity_ingestion_contracts.BulkImportMetadata(),) * 2,
        )

    def test_each_leg_takes_the_row_at_its_start_whose_member_is_the_file_and_the_parent_the_first_legs_name(self):
        members = {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")}
        source = self._source(self._rows("a.fit", "b.fit", "c.fit", **{"Activity Description": "d"}), members)

        group = self._group(source)

        assert [leg.name for leg in group.legs] == ["Leg 0", "Leg 1", "Leg 2"]
        assert [leg.strava_activity_id for leg in group.legs] == ["10", "11", "12"]
        assert (group.parent.name, group.parent.description, group.unmatched) == ("Leg 0", "d", 0)
        assert (group.parent.private_notes, group.parent.activity_type, group.parent.gear_ids) == (None, None, ())

    def test_the_answer_is_the_same_whichever_copy_is_asked(self):
        members = {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")}
        source = self._source(self._rows("a.fit", "b.fit", "c.fit"), members)

        assert self._group(source, "a.fit") == self._group(source, "b.fit") == self._group(source, "c.fit")

    def test_a_row_at_a_legs_start_whose_member_has_other_content_is_not_taken(self):
        members = {"activities/b.fit": b"another file", "activities/c.fit": _FILE}
        source = self._source(self._rows("a.fit", "b.fit", "c.fit"), members)

        group = self._group(source)

        assert [leg.name for leg in group.legs] == ["Leg 0", None, "Leg 2"]
        assert group.unmatched == 0

    def test_a_copy_that_is_gzipped_is_compared_by_its_decompressed_content(self):
        members = {"activities/b.fit.gz": gzip.compress(_FILE), "activities/c.fit.gz": gzip.compress(b"other")}
        source = self._source(self._rows("a.fit", "b.fit.gz", "c.fit.gz"), members)

        group = self._group(source)

        assert [leg.name for leg in group.legs] == ["Leg 0", "Leg 1", None]

    def test_a_copy_missing_from_the_archive_or_that_cannot_be_read_gives_its_leg_nothing(self, caplog):
        def read(name: str, max_bytes: int):
            if name == "activities/c.fit":
                raise core_exceptions.PayloadTooLargeError("too large")
            return None

        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(*self._rows("a.fit", "b.fit", "c.fit")), read_member=read
        )

        with caplog.at_level(logging.WARNING):
            group = self._group(source)

        assert [leg.name for leg in group.legs] == ["Leg 0", None, None]
        assert group.unmatched == 0
        assert any("cannot be read" in record.getMessage() for record in caplog.records)

    def test_a_member_is_read_once_per_batch_with_the_cap(self):
        reads: list[str] = []
        caps: list[int] = []
        members = {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")}

        def read(name: str, max_bytes: int):
            caps.append(max_bytes)
            return _reader(members, reads)(name, max_bytes)

        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(*self._rows("a.fit", "b.fit", "c.fit")), read_member=read
        )

        self._group(source, "a.fit")
        self._group(source, "a.fit")
        self._group(source, "b.fit")

        assert sorted(reads) == ["activities/a.fit", "activities/b.fit", "activities/c.fit"]
        assert set(caps) == {file_uploads.MAX_READ_MEMBER_BYTES}

    def test_two_rows_at_one_start_give_every_copy_the_same_names_whichever_is_asked(self):
        rows = [*self._rows("a.fit", "b.fit", "c.fit"), *self._rows("d.fit")]
        rows[3]["Activity Name"] = "Somebody else"
        rows[3]["Activity ID"] = "99"
        source = self._source(rows, {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit", "d.fit")})

        groups = [self._group(source, name) for name in ("d.fit", "c.fit", "b.fit", "a.fit")]

        assert [leg.name for leg in groups[0].legs] == ["Leg 0", "Leg 1", "Leg 2"]
        assert {(group.legs, group.parent.name) for group in groups} == {(groups[0].legs, "Leg 0")}
        # The row no leg took is not unmatched, and its Strava activity is still the file's.
        assert [(group.unmatched, group.parent.strava_activity_id) for group in groups] == [(0, "99"), *[(0, None)] * 3]

    def test_a_row_serves_one_leg_when_two_legs_start_in_the_same_second(self):
        rows = [*self._rows("a.fit"), *self._rows("b.fit")]
        rows[1]["Activity Name"] = "Second"
        source = self._source(rows, {"activities/a.fit": _FILE, "activities/b.fit": _FILE})
        legs = [_activity(_STARTS[0]), _activity(_STARTS[0])]

        groups = [source.group_metadata(name, _activity(_STARTS[0]), legs, _HASH) for name in ("b.fit", "a.fit")]

        assert [[leg.name for leg in group.legs] for group in groups] == [["Leg 0", "Second"]] * 2
        assert [group.unmatched for group in groups] == [0, 0]

    def test_a_row_dated_at_none_of_the_legs_starts_is_logged_with_the_file_and_counted(self, caplog):
        rows = self._rows("a.fit", "b.fit", "c.fit")
        rows[1]["Activity Date"] = "Oct 21, 2023, 8:41:48 AM"
        source = self._source(rows, {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")})

        with caplog.at_level(logging.WARNING):
            group = self._group(source, "b.fit")

        assert group.unmatched == 1
        assert [leg.name for leg in group.legs] == ["Leg 0", None, "Leg 2"]
        assert group.parent.strava_activity_id == "11"
        assert any("b.fit" in str(record.__dict__) for record in caplog.records)

    def test_a_copy_the_manifest_does_not_list_finds_the_other_rows_by_content_and_counts_nothing(self):
        source = self._source(
            self._rows("a.fit", "b.fit", "c.fit")[1:], {"activities/b.fit": _FILE, "activities/c.fit": _FILE}
        )

        group = self._group(source, "z.fit")

        assert [leg.name for leg in group.legs] == [None, "Leg 1", "Leg 2"]
        assert (group.parent, group.unmatched) == (activity_ingestion_contracts.BulkImportMetadata(), 0)

    def test_a_date_written_in_another_language_gives_the_parent_the_copys_row_the_legs_nothing_and_is_counted(self):
        rows = self._rows("a.fit", "b.fit", "c.fit", **{"Activity Date": "21 oct. 2023 à 08:13:28"})
        source = self._source(rows, {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")})

        group = self._group(source, "b.fit")

        assert (group.parent.name, group.parent.strava_activity_id) == ("Leg 1", "11")
        assert group.legs == (activity_ingestion_contracts.BulkImportMetadata(),) * 3
        assert group.unmatched == 1

    def test_a_leg_takes_its_rows_gear_from_the_users_gear(self):
        gear = uuid.uuid4()
        rows = self._rows("a.fit", "b.fit", "c.fit")
        rows[1]["Activity Gear"] = "Pegasus"
        members = {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")}
        source = self._source(rows, members, gear_nickname_to_id={"pegasus": [gear]})

        group = self._group(source)

        assert [leg.gear_ids for leg in group.legs] == [(), (gear,), ()]


class TestManifest:
    def _write(self, tmp_path, content: bytes) -> str:
        path = tmp_path / "activities.csv"
        path.write_bytes(content)
        return str(path)

    def test_rows_are_keyed_by_the_files_base_name(self, tmp_path):
        path = self._write(tmp_path, _csv(_row(Filename="activities/123.fit.gz", **{"Activity Name": "Ride"})))

        parsed = strava_bulk.parse_activities_manifest(path)

        assert list(parsed.by_filename) == ["123.fit.gz"]
        [row] = parsed.by_filename["123.fit.gz"]
        assert (row.name, row.filename, row.strava_activity_id) == ("Ride", "123.fit.gz", 1)

    @pytest.mark.parametrize(
        "content",
        [
            _HEADER.encode() + b"1,Oct 21 2023,Ride\n",
            b"\xff\xfe\x00\x81 not utf-8\n",
        ],
        ids=["truncated-row", "not-text"],
    )
    def test_a_manifest_that_cannot_be_used_is_refused_not_raised(self, tmp_path, content):
        assert strava_bulk.parse_activities_manifest(self._write(tmp_path, content)) is None

    def test_a_manifest_without_the_columns_of_a_strava_export_is_refused(self, tmp_path):
        with pytest.raises(core_exceptions.UnknownExportLayoutError):
            strava_bulk.parse_activities_manifest(self._write(tmp_path, b"Activity ID,Filename\n1,activities/1.fit\n"))

    def test_a_manifest_with_a_row_longer_than_its_header_or_a_wider_header_is_refused_not_raised(self, tmp_path):
        long_row = _HEADER.encode() + b"1,Oct 21 2023,Ride," + b"x," * 400 + b"\n"
        wide = ",".join(f"c{n}" for n in range(20_000)).encode() + b"\n" + b"x\n" * 100

        assert strava_bulk.parse_activities_manifest(self._write(tmp_path, long_row)) is None
        assert strava_bulk.parse_activities_manifest(self._write(tmp_path, wide)) is None

    def test_a_manifest_over_the_size_cap_is_refused_not_raised(self, tmp_path):
        oversized = _csv(_row()) + b"x" * (10 * 1024 * 1024 + 1)

        assert strava_bulk.parse_activities_manifest(self._write(tmp_path, oversized)) is None

    def test_the_invalid_activity_ids_of_a_manifest_are_one_warning_with_their_count(self, tmp_path, caplog):
        rows = [
            _row(Filename=f"activities/{n}.fit", **{"Activity ID": value}) for n, value in enumerate(("x", "-5", "7"))
        ]
        path = self._write(tmp_path, _csv(*rows))

        with caplog.at_level("DEBUG", logger=strava_bulk.logger.name):
            strava_bulk.parse_activities_manifest(path)

        warnings = [record for record in caplog.records if record.levelname == "WARNING"]
        assert len(warnings) == 1
        assert warnings[0].ignored == 2

    def _media_of(self, tmp_path, *media: str) -> list[list[str]]:
        rows = [_row(Filename=f"activities/{n}.fit", Media=value) for n, value in enumerate(media)]
        path = self._write(tmp_path, _csv(*rows))
        parsed = strava_bulk.parse_activities_manifest(path)
        return [list(parsed.by_filename[f"{n}.fit"][0].media) for n in range(len(media))]

    def test_a_photo_listed_many_times_in_a_row_or_with_a_path_is_kept_once_by_its_file_name(self, tmp_path):
        value = "|".join(["media/a.jpg"] * 1000 + ["media/b.jpg", "", "other/a.jpg", "../activities/secret.fit"])

        assert self._media_of(tmp_path, value) == [["a.jpg", "b.jpg", "secret.fit"]]

    def test_a_photo_two_rows_list_belongs_to_the_first_row_and_is_logged_once_with_the_count(self, tmp_path, caplog):
        path = self._write(
            tmp_path,
            _csv(
                _row(Filename="activities/0.fit", Media="media/a.jpg|media/b.jpg"),
                _row(Filename="activities/1.fit", Media="media/b.jpg|media/c.jpg"),
                _row(Filename="activities/2.fit", Media="media/a.jpg"),
            ),
        )

        with caplog.at_level(logging.WARNING):
            parsed = strava_bulk.parse_activities_manifest(path)

        assert [parsed.by_filename[f"{n}.fit"][0].media for n in range(3)] == [("a.jpg", "b.jpg"), ("c.jpg",), ()]
        [record] = [r for r in caplog.records if "left out" in r.getMessage()]
        assert (record.shared, record.skipped, record.file_name) == (2, 0, "activities.csv")

    def test_photos_beyond_the_cap_are_left_out_and_logged_with_how_many(self, tmp_path, caplog):
        cap = strava_constants.BULK_IMPORT_MAX_PHOTOS_PER_ACTIVITY
        names = [f"p{index}.jpg" for index in range(cap + 10)]
        path = self._write(tmp_path, _csv(_row(Media="|".join(f"media/{name}" for name in names))))

        with caplog.at_level(logging.WARNING):
            parsed = strava_bulk.parse_activities_manifest(path)

        assert parsed.by_filename["1.gpx"][0].media == tuple(names[:cap])
        [record] = [r for r in caplog.records if "left out" in r.getMessage()]
        assert (record.shared, record.skipped) == (0, 10)

    def test_a_photo_two_rows_list_is_read_once(self, db, tmp_path):
        user = make_user(db)
        first = make_activity(db, user.id)
        second = make_activity(db, user.id, start_time=first.start_time.replace(hour=12))
        path = self._write(
            tmp_path,
            _csv(
                _row(Filename="activities/a.fit", Media="media/a.jpg"),
                _row(Filename="activities/b.fit", Media="media/a.jpg"),
            ),
        )
        manifest = strava_bulk.parse_activities_manifest(path)
        reads: list[str] = []
        reader = _reader({"media/a.jpg": _jpeg()}, reads)

        strava_bulk.import_media_from_strava_bulk_export(manifest, first, "a.fit", reader, db)
        strava_bulk.import_media_from_strava_bulk_export(manifest, second, "b.fit", reader, db)

        assert (reads, _media_count(db, first.id), _media_count(db, second.id)) == (["media/a.jpg"], 1, 0)

    def test_a_duplicated_header_is_read_at_the_copy_the_import_means_not_the_display_one(self, tmp_path):
        path = self._write(tmp_path, _wide_csv({}))

        [row] = strava_bulk.parse_activities_manifest(path).by_filename["w.fit"]

        assert (row.elapsed_time, row.moving_time, row.distance) == (3600.5, 3500.0, 1800.5)
        assert (row.max_hr, row.average_hr, row.max_speed, row.average_speed) == (172.0, 150.0, 4.5, 3.5)
        assert (row.elevation_gain, row.elevation_loss, row.perceived_exertion) == (120.4, 80.0, 8.0)

    def test_the_max_heart_rate_falls_back_to_the_display_copy_when_the_second_is_empty(self, tmp_path):
        path = self._write(tmp_path, _wide_csv({"Max Heart Rate#2": ""}))

        [row] = strava_bulk.parse_activities_manifest(path).by_filename["w.fit"]

        assert row.max_hr == 170.0

    def test_a_display_formatted_value_never_reaches_a_numeric_field(self, tmp_path):
        # The first Distance and Elapsed Time are display copies ("1,800", "1:00:00"); only the SI copy is read.
        path = self._write(tmp_path, _wide_csv({"Distance#2": "", "Elapsed Time#2": ""}))

        [row] = strava_bulk.parse_activities_manifest(path).by_filename["w.fit"]

        assert (row.distance, row.elapsed_time) == (None, None)

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999", "-5", "-0.5", "1,800", "fast"])
    def test_a_number_that_is_not_a_plain_non_negative_decimal_is_refused_and_counted_in_one_warning(
        self, tmp_path, caplog, value
    ):
        path = self._write(tmp_path, _wide_csv({"Distance#2": value}, {"Filename": "activities/x.fit"}))

        with caplog.at_level(logging.WARNING):
            parsed = strava_bulk.parse_activities_manifest(path)

        assert parsed.by_filename["w.fit"][0].distance is None
        assert parsed.by_filename["x.fit"][0].distance == 1800.5
        [record] = [r for r in caplog.records if "numbers" in r.getMessage()]
        assert record.refused == 1

    def test_an_empty_number_is_none_and_not_counted(self, tmp_path, caplog):
        path = self._write(tmp_path, _wide_csv({"Distance#2": "", "Perceived Exertion": ""}))

        with caplog.at_level(logging.WARNING):
            [row] = strava_bulk.parse_activities_manifest(path).by_filename["w.fit"]

        assert (row.distance, row.perceived_exertion) == (None, None)
        assert not [r for r in caplog.records if "numbers" in r.getMessage()]

    def test_an_older_export_without_the_optional_columns_still_parses_with_no_numbers(self, tmp_path):
        path = self._write(tmp_path, _csv(_row(Filename="activities/o.fit")))

        [row] = strava_bulk.parse_activities_manifest(path).by_filename["o.fit"]

        assert (row.elapsed_time, row.moving_time, row.distance, row.max_hr, row.average_hr) == (None,) * 5
        assert (row.average_speed, row.max_speed, row.elevation_gain, row.elevation_loss) == (None,) * 4
        assert row.perceived_exertion is None

    def test_rows_without_a_file_are_listed_apart_and_their_count_is_logged(self, tmp_path, caplog):
        path = self._write(
            tmp_path,
            _csv(_row(Filename="activities/a.fit"), _row(Filename="", **{"Activity ID": "2"}), _row(Filename="")),
        )

        with caplog.at_level(logging.INFO):
            parsed = strava_bulk.parse_activities_manifest(path)

        assert list(parsed.by_filename) == ["a.fit"]
        assert [row.strava_activity_id for row in parsed.without_file] == [2, 1]
        assert [row.filename for row in parsed.without_file] == ["", ""]
        [record] = [r for r in caplog.records if "activities.csv parsed" in r.getMessage()]
        assert (record.row_count, record.without_file) == (3, 2)

    def test_the_rows_with_a_file_are_also_listed_by_their_parsed_utc_start(self, tmp_path):
        path = self._write(
            tmp_path,
            _csv(
                _row(Filename="activities/a.fit"),
                _row(Filename="activities/b.fit"),
                _row(Filename="activities/c.fit", **{"Activity Date": "21 oct. 2023 à 08:13:28"}),
                _row(Filename="", **{"Activity Date": "Oct 22, 2023, 7:00:00 AM"}),
            ),
        )

        parsed = strava_bulk.parse_activities_manifest(path)

        start = datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)
        assert list(parsed.by_date) == [start]
        assert [row.filename for row in parsed.by_date[start]] == ["a.fit", "b.fit"]
        assert parsed.by_filename["c.fit"][0].start is None
        assert parsed.by_filename["c.fit"][0].activity_date == "21 oct. 2023 à 08:13:28"

    def test_a_file_listed_twice_keeps_both_rows_and_is_logged_once_with_the_count(self, tmp_path, caplog):
        path = self._write(
            tmp_path,
            _csv(
                _row(Filename="activities/a.fit", **{"Activity Name": "First"}),
                _row(Filename="activities/a.fit", **{"Activity Name": "Second"}),
            ),
        )

        with caplog.at_level(logging.WARNING):
            parsed = strava_bulk.parse_activities_manifest(path)

        assert [row.name for row in parsed.by_filename["a.fit"]] == ["First", "Second"]
        [record] = [r for r in caplog.records if "more than once" in r.getMessage()]
        assert record.repeated == 1
        assert "First" not in str(record.__dict__)

    def test_a_manifest_that_cannot_be_opened_is_refused_not_raised(self, tmp_path):
        assert strava_bulk.parse_activities_manifest(str(tmp_path / "missing.csv")) is None


class TestGearNames:
    def test_the_users_gear_is_found_by_nickname_and_by_the_name_strava_exports_for_shoes(self, db):
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [
                gear_payload("Fast Shoes", user_id=user.id, brand="Nike ", model=" Pegasus", gear_type="shoes"),
                gear_payload("Unbranded", user_id=user.id),
            ],
            user.id,
            db,
        )

        names = strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db)

        by_nickname = {g.nickname: g.id for g in gears_integration.get_gear_user(user.id, db)}
        assert names == {
            "fast shoes": [by_nickname["Fast Shoes"]],
            "nike pegasus fast shoes": [by_nickname["Fast Shoes"]],
            "unbranded": [by_nickname["Unbranded"]],
        }

    @pytest.mark.parametrize("written", ["nike pegasus fast shoes", "NIKE PEGASUS FAST SHOES", "FAST shoes"])
    def test_gear_is_found_whatever_the_case_the_manifest_writes_it_in(self, db, written):
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [gear_payload("Fast Shoes", user_id=user.id, brand="Nike", model="Pegasus", gear_type="shoes")],
            user.id,
            db,
        )
        (shoe,) = gears_integration.get_gear_user(user.id, db)
        names = strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db)

        assert _metadata(names=names, **{"Activity Gear": written}).gear_ids == (shoe.id,)

    @pytest.mark.parametrize("written", ["Nike   Pegasus Fast\u00a0Shoes", "  Nike Pegasus  Fast Shoes "])
    def test_gear_is_found_whatever_the_spacing_the_manifest_writes_it_with(self, db, written):
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [gear_payload("Fast Shoes", user_id=user.id, brand="Nike", model="Pegasus", gear_type="shoes")],
            user.id,
            db,
        )
        (shoe,) = gears_integration.get_gear_user(user.id, db)
        names = strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db)

        assert _metadata(names=names, **{"Activity Gear": written}).gear_ids == (shoe.id,)

    def test_a_name_two_gear_items_both_answer_to_is_given_to_neither_and_logged_once_with_the_count(self, db, caplog):
        # "Pegasus Fast" is one bike's nickname and, as brand plus name, the Strava name of the other.
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [
                gear_payload("Pegasus Fast", user_id=user.id),
                gear_payload("Fast", user_id=user.id, brand="Pegasus", gear_type="shoes"),
            ],
            user.id,
            db,
        )
        by_nickname = {g.nickname: g.id for g in gears_integration.get_gear_user(user.id, db)}

        with caplog.at_level(logging.WARNING):
            names = strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db)

        assert names == {"fast": [by_nickname["Fast"]]}
        assert _metadata(names=names, **{"Activity Gear": "Pegasus Fast"}).gear_ids == ()
        [record] = [r for r in caplog.records if "ambiguous" in r.getMessage()]
        assert record.ambiguous == 1
        assert "Pegasus" not in str(record.__dict__)

    def test_one_gear_item_that_gives_a_key_twice_is_not_ambiguous(self, db):
        # The nickname and "{brand} {model} {name}" of a gear without brand and model are the same name.
        user = make_user(db)
        gears_integration.create_multiple_gears([gear_payload("Bike", user_id=user.id)], user.id, db)
        (bike,) = gears_integration.get_gear_user(user.id, db)

        assert strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db) == {"bike": [bike.id]}

    def test_a_user_with_no_gear_gets_an_empty_map_not_an_aborted_import(self, db):
        assert strava_bulk.create_gear_dictionary_for_bulk_import(make_user(db).id, db) == {}

    def test_a_shoe_whose_name_has_a_plus_resolves_by_the_name_strava_exports(self, db):
        # Strava writes the activities.csv gear as "{brand} {model} {name}", each as bikes.csv and shoes.csv have it.
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [
                gear_payload(
                    "ASICS Metaspeed Sky+",
                    user_id=user.id,
                    brand="ASICS",
                    model="Metaspeed Sky+",
                    gear_type="shoes",
                )
            ],
            user.id,
            db,
        )
        (shoe,) = gears_integration.get_gear_user(user.id, db)

        metadata = _metadata(
            names=strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db),
            **{"Activity Gear": "ASICS Metaspeed Sky+ ASICS Metaspeed Sky+"},
        )

        assert metadata.gear_ids == (shoe.id,)

    def test_a_nameless_shoe_resolves_by_the_brand_and_model_strava_exports(self, db):
        # Strava writes a nameless shoe's activities.csv gear as "{brand} {model}", with no name after them.
        user = make_user(db)
        rows = [
            {"Shoe Name": "", "Shoe Brand": "ASICS", "Shoe Model": "Metaspeed Sky+"},
            {"Shoe Name": "Racer", "Shoe Brand": "ASICS", "Shoe Model": "Metaspeed Sky+"},
        ]
        gears_integration.create_multiple_gears(
            strava_gear_service.transform_csv_shoe_gear_to_schema_gear(rows, user.id), user.id, db
        )
        by_nickname = {g.nickname: g.id for g in gears_integration.get_gear_user(user.id, db)}
        names = strava_bulk.create_gear_dictionary_for_bulk_import(user.id, db)

        nameless, named = (
            _metadata(names=names, **{"Activity Gear": gear}).gear_ids
            for gear in ("ASICS Metaspeed Sky+", "ASICS Metaspeed Sky+ Racer")
        )

        assert nameless == (by_nickname["ASICS Metaspeed Sky+"],)
        assert named == (by_nickname["Racer"],)

    @pytest.mark.parametrize(
        ("named", "known"),
        [("Unknown", {"nike": [uuid.uuid4()]}), ("Nike", None), ("", {"nike": [uuid.uuid4()]})],
        ids=["not-the-users", "user-without-gear", "no-gear"],
    )
    def test_gear_the_user_does_not_have_leaves_the_activity_without_gear(self, named, known):
        assert _metadata(names=known, **{"Activity Gear": named}).gear_ids == ()


class TestMetadata:
    def test_a_file_without_a_manifest_row_gets_empty_metadata(self):
        metadata = strava_bulk.build_metadata("b.gpx", _manifest(_row()))

        assert metadata == activity_ingestion_contracts.BulkImportMetadata()
        assert metadata.listed is False

    def test_a_listed_file_gets_what_its_row_says(self):
        metadata = _metadata(
            **{
                "Activity Name": "Morning",
                "Activity Description": "About it",
                "Activity Private Note": "Knee",
                "Activity Type": "Crossfit",
                "Activity ID": "42",
            }
        )

        assert metadata == activity_ingestion_contracts.BulkImportMetadata(
            listed=True,
            name="Morning",
            description="About it",
            private_notes="Knee",
            activity_type=activity_constants.ActivityType.CROSSFIT,
            strava_activity_id="42",
            match_start=datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC),
        )

    def test_an_empty_name_description_and_note_are_not_metadata(self):
        metadata = _metadata(**{"Activity Name": "", "Activity Description": "", "Activity Private Note": ""})

        assert (metadata.name, metadata.description, metadata.private_notes) == (None, None, None)

    def test_a_sport_name_endurain_has_no_type_for_is_no_type(self):
        assert _metadata(**{"Activity Type": "Zumba"}).activity_type is None

    def test_the_strava_activity_id_is_metadata_as_text_and_a_bad_one_is_ignored(self):
        good = _metadata(**{"Activity ID": "42"})
        padded = _metadata(**{"Activity ID": " 007 "})
        bad = [_metadata(**{"Activity ID": value}) for value in ("forty-two", "-5", "4.2", "٤٢")]
        empty = _metadata(**{"Activity ID": ""})

        assert good.strava_activity_id == "42"
        assert padded.strava_activity_id == "7"
        assert all(metadata.strava_activity_id is None for metadata in [*bad, empty])

    def test_an_activity_id_the_archive_could_not_carry_is_ignored(self):
        widest = "9" * 19
        too_wide = "1" + "0" * 19

        assert _metadata(**{"Activity ID": widest}).strava_activity_id == widest
        assert _metadata(**{"Activity ID": too_wide}).strava_activity_id is None

    def test_the_source_builds_the_metadata_from_its_manifest_and_applies_it_to_the_activity(self):
        gear = uuid.uuid4()
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(
                _row(Filename="activities/f.fit", **{"Activity Name": "Morning Ride", "Activity Gear": "Bike"})
            ),
            gear_nickname_to_id={"bike": [gear]},
        )
        activity = _activity()

        metadata = source.metadata_for("f.fit", activity)
        source.apply_metadata(activity, metadata)

        assert activity.name == "Morning Ride"
        assert activity_ingestion_contracts.bulk_import_gear_ids(metadata) == (gear,)

    def test_a_source_without_a_manifest_has_no_metadata(self):
        source = strava_bulk.StravaBulkImportSource()

        assert source.metadata_for("f.gpx", _activity()) == activity_ingestion_contracts.BulkImportMetadata()


def _activity(start: str = "2023-10-21T07:41:47", activity_type: int = 1):
    return activity_contracts.ActivityCore(
        user_id=uuid.uuid4(),
        name="Workout",
        distance=1000,
        activity_type=activity_type,
        start_time=start,
        end_time="2023-10-21T09:00:00",
    )


class TestActivityType:
    """The type Strava lists replaces the file's only when it says something the file cannot (rule D1)."""

    @pytest.mark.parametrize(
        ("csv_type", "parsed", "expected"),
        [
            ("Crossfit", "WORKOUT", "CROSSFIT"),
            ("Walk", "RUN", "WALK"),
            ("Virtual Ride", "INDOOR_RIDE", "INDOOR_RIDE"),
            ("Run", "TRAIL_RUN", "TRAIL_RUN"),
            ("Ride", "MTB_RIDE", "MTB_RIDE"),
            ("Swim", "OPEN_WATER_SWIMMING", "OPEN_WATER_SWIMMING"),
            ("Workout", "RUN", "RUN"),
            ("Workout", "STRENGTH_TRAINING", "STRENGTH_TRAINING"),
            ("Weight Training", "STRENGTH_TRAINING", "STRENGTH_TRAINING"),
            ("Yoga", "YOGA", "YOGA"),
            ("Hike", "HIKE", "HIKE"),
            ("Zumba", "RUN", "RUN"),
            ("", "RUN", "RUN"),
        ],
    )
    def test_the_csv_type_is_applied_only_when_it_adds_information(self, csv_type, parsed, expected):
        types = activity_constants.ActivityType
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(_row(Filename="activities/f.fit", **{"Activity Type": csv_type}))
        )
        activity = _activity(activity_type=types[parsed].stored)

        source.apply_metadata(activity, source.metadata_for("f.fit", activity))

        assert activity.activity_type is types[expected]

    def test_a_multisport_parent_keeps_its_type(self):
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(_row(Filename="activities/f.fit", **{"Activity Type": "Run"}))
        )
        parent = _activity(activity_type=activity_constants.ActivityType.MULTISPORT.stored)

        source.apply_metadata(parent, source.metadata_for("f.fit", parent))

        assert parent.activity_type is activity_constants.ActivityType.MULTISPORT

    def test_the_applied_type_is_an_activity_type_not_an_integer(self):
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(_row(Filename="activities/f.fit", **{"Activity Type": "Walk"}))
        )
        activity = _activity()

        source.apply_metadata(activity, source.metadata_for("f.fit", activity))

        assert isinstance(activity.activity_type, activity_constants.ActivityType)

    def test_a_listed_name_and_description_are_still_applied_with_the_type(self):
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(
                _row(Filename="activities/f.fit", **{"Activity Type": "Walk", "Activity Name": "Stroll"})
            )
        )
        activity = _activity()

        source.apply_metadata(activity, source.metadata_for("f.fit", activity))

        assert (activity.name, activity.activity_type) == ("Stroll", activity_constants.ActivityType.WALK)


class TestPrivateNote:
    def test_the_note_is_applied_to_the_activity_when_there_is_one(self):
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(
                _row(Filename="activities/f.fit", **{"Activity Private Note": "left knee"}),
                _row(Filename="activities/g.fit"),
            )
        )
        noted, plain = _activity(), _activity()
        plain.private_notes = "kept"

        source.apply_metadata(noted, source.metadata_for("f.fit", noted))
        source.apply_metadata(plain, source.metadata_for("g.fit", plain))

        assert (noted.private_notes, plain.private_notes) == ("left knee", "kept")


class TestMultiActivityFiles:
    """Strava lists a multi-activity .fit once per activity it contains, so the listing picks its own."""

    def _activity(self, start: str = "2023-10-21T07:41:47"):
        return _activity(start)

    def _source(self, **fields):
        return strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(_row(Filename="activities/a.fit", **fields))
        )

    def _metadata(self, source):
        return source.metadata_for("a.fit", self._activity())

    def test_the_activity_whose_start_matches_the_listing_is_imported_and_the_others_skipped(self):
        source = self._source()
        metadata = self._metadata(source)

        assert source.should_import(self._activity("2023-10-21T07:41:47"), metadata, activities_in_file=5) is True
        assert source.should_import(self._activity("2023-10-21T08:13:28"), metadata, activities_in_file=5) is False

    def test_a_single_activity_file_or_a_file_without_a_listing_is_always_imported(self):
        source = self._source()

        assert (
            source.should_import(self._activity("2024-01-01T00:00:00"), self._metadata(source), activities_in_file=1)
            is True
        )
        assert (
            source.should_import(
                self._activity(), activity_ingestion_contracts.BulkImportMetadata(), activities_in_file=5
            )
            is True
        )

    def test_a_listing_date_written_in_another_language_imports_the_activity_rather_than_dropping_it(self):
        source = self._source(**{"Activity Date": "21 oct. 2023 à 08:13:28"})

        assert source.should_import(self._activity(), self._metadata(source), activities_in_file=5) is True

    def test_matching_start_times_are_recognised_whatever_the_time_zone_of_the_parser(self):
        source = self._source()

        assert (
            source.should_import(
                self._activity("2023-10-21T09:41:47+02:00"), self._metadata(source), activities_in_file=5
            )
            is True
        )


class TestPhotos:
    def test_each_listed_photo_is_read_from_the_exports_media_folder_and_attached(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)
        archive = {"media/a.jpg": _jpeg("red"), "media/b.jpg": _jpeg("blue")}
        rows = _manifest(_row(Filename="activities/ride.fit", Media="a.jpg|b.jpg"))

        strava_bulk.import_media_from_strava_bulk_export(rows, activity, "ride.fit", _reader(archive), db)

        assert _media_count(db, activity.id) == 2

    def test_a_photo_missing_from_the_export_is_skipped_not_fatal(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)
        rows = _manifest(_row(Filename="activities/ride.fit", Media="a.jpg|b.jpg"))

        strava_bulk.import_media_from_strava_bulk_export(
            rows, activity, "ride.fit", _reader({"media/b.jpg": _jpeg()}), db
        )

        assert _media_count(db, activity.id) == 1

    def test_a_row_without_media_reads_nothing(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)
        read: list[str] = []

        def read_member(name, max_bytes):
            read.append(name)

        strava_bulk.import_media_from_strava_bulk_export(
            _manifest(_row(Filename="activities/ride.fit", Media="  ")), activity, "ride.fit", read_member, db
        )

        assert (read, _media_count(db, activity.id)) == ([], 0)

    def test_a_photo_that_is_not_an_image_is_rejected_and_the_activity_keeps_its_other_photos(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)

        strava_bulk.create_activity_media_from_strava_bulk_import(activity.id, "photo.jpg", b"not an image", db)
        strava_bulk.create_activity_media_from_strava_bulk_import(activity.id, "photo.jpg", _jpeg(), db)

        assert _media_count(db, activity.id) == 1

    def test_a_photo_for_an_activity_the_media_module_does_not_know_is_skipped(self, db):
        strava_bulk.create_activity_media_from_strava_bulk_import(uuid.uuid4(), "photo.jpg", _jpeg(), db)

    def test_nothing_is_attached_without_created_activities_or_a_way_to_read_the_archive(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)
        archive = {"media/a.jpg": _jpeg()}
        manifest = _manifest(_row(Filename="activities/a.fit", Media="a.jpg"))

        strava_bulk.StravaBulkImportSource(
            strava_activities=manifest, read_member=_reader(archive)
        ).import_side_artifacts([], "a.fit", db)
        strava_bulk.StravaBulkImportSource(strava_activities=manifest).import_side_artifacts([activity], "a.fit", db)

        assert _media_count(db, activity.id) == 0

    def test_the_photos_go_to_the_last_activity_created_from_the_file(self, db):
        user = make_user(db)
        first = make_activity(db, user.id)
        last = make_activity(db, user.id, start_time=first.start_time.replace(hour=12))
        archive = {"media/a.jpg": _jpeg()}
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_manifest(_row(Filename="activities/a.fit", Media="a.jpg")), read_member=_reader(archive)
        )

        source.import_side_artifacts([first, last], "a.fit", db)

        assert (_media_count(db, first.id), _media_count(db, last.id)) == (0, 1)


class TestPhotoReads:
    def test_each_read_names_the_most_the_export_may_give_for_that_kind_of_member(self, db):
        user = make_user(db)
        activity = make_activity(db, user.id)
        caps: list[int] = []

        def read_member(name, max_bytes):
            caps.append(max_bytes)

        strava_bulk.import_media_from_strava_bulk_export(
            _manifest(_row(Filename="activities/ride.fit", Media="a.jpg")), activity, "ride.fit", read_member, db
        )
        members = {"activities.csv": _csv(_row(Filename="activities/1.fit"))}
        strava_bulk._build_source(
            user.id, lambda name, max_bytes: caps.append(max_bytes) or members[name], list(members)
        )

        assert caps == [file_uploads.MAX_IMAGE_BYTES, core_text_imports.DEFAULT_MAX_BYTES]

    @pytest.mark.parametrize(
        "error",
        [
            core_exceptions.PayloadTooLargeError("too big"),
            zipfile.BadZipFile("Bad CRC-32"),
            zlib.error("invalid stored block lengths"),
            RuntimeError("File is encrypted, password required for extraction"),
            NotImplementedError("compression type 99"),
        ],
        ids=lambda error: type(error).__name__,
    )
    def test_a_photo_that_cannot_be_read_is_logged_and_skipped_like_a_missing_one(self, db, caplog, error):
        user = make_user(db)
        activity = make_activity(db, user.id)

        def read_member(name, max_bytes):
            if name == "media/bad.jpg":
                raise error
            return _jpeg("red" if name.endswith("a.jpg") else "blue")

        rows = _manifest(_row(Filename="activities/ride.fit", Media="a.jpg|bad.jpg|c.jpg"))
        with caplog.at_level(logging.WARNING):
            strava_bulk.import_media_from_strava_bulk_export(rows, activity, "ride.fit", read_member, db)

        assert _media_count(db, activity.id) == 2
        [record] = [r for r in caplog.records if "cannot be read" in r.getMessage()]
        assert (record.file_name, record.error_type) == ("bad.jpg", type(error).__name__)

    def test_a_photo_past_the_accounts_quota_is_skipped_and_the_activity_kept(self, db):
        user = make_user(db, media_quota_bytes=1)
        activity = make_activity(db, user.id)

        strava_bulk.import_media_from_strava_bulk_export(
            _manifest(_row(Filename="activities/ride.fit", Media="a.jpg|b.jpg")),
            activity,
            "ride.fit",
            _reader({"media/a.jpg": _jpeg("red"), "media/b.jpg": _jpeg("blue")}),
            db,
        )

        assert _media_count(db, activity.id) == 1

    def test_a_storage_outage_while_attaching_a_photo_is_not_swallowed(self, db, monkeypatch):
        user = make_user(db)
        activity = make_activity(db, user.id)

        def attach(*_args, **_kwargs):
            raise StorageBackendUnavailableError("down")

        monkeypatch.setattr(strava_bulk.activity_media_integration, "attach_media_bytes", attach)

        with pytest.raises(StorageBackendUnavailableError):
            strava_bulk.import_media_from_strava_bulk_export(
                _manifest(_row(Filename="activities/ride.fit", Media="a.jpg")),
                activity,
                "ride.fit",
                _reader({"media/a.jpg": _jpeg()}),
                db,
            )


class TestNames:
    def test_a_name_that_fits_is_kept_as_it_is(self):
        assert _metadata(**{"Activity Name": "a" * 250}).name == "a" * 250

    def test_a_long_name_is_cut_at_a_word_boundary_within_250_and_the_cut_is_logged_without_the_name(self, caplog):
        name = " ".join(["secretword"] * 40)

        with caplog.at_level(logging.WARNING):
            cut = _metadata(**{"Activity Name": name}).name

        assert cut == " ".join(["secretword"] * 22)
        assert len(cut) <= 250
        [record] = [r for r in caplog.records if "truncating" in r.getMessage()]
        assert (record.listed_for, record.length) == ("1.gpx", len(name))
        assert "secretword" not in str(record.__dict__)

    @pytest.mark.parametrize(
        ("name", "reason"),
        [("Run\x00one", "nul_character"), ("Run\u202eone", "value_error"), ("   ", "value_error")],
        ids=["nul", "bidi-control", "blank"],
    )
    def test_a_name_the_display_name_rule_refuses_is_not_applied_and_is_logged_without_its_value(
        self, caplog, name, reason
    ):
        with caplog.at_level(logging.WARNING):
            metadata = _metadata(**{"Activity Name": name})

        assert not metadata.name
        [record] = [r for r in caplog.records if "name" in r.getMessage() and "refused" in r.getMessage()]
        assert (record.listed_for, record.reason) == ("1.gpx", reason)
        assert "Run" not in str(record.__dict__)

    def test_a_name_that_ends_a_word_exactly_at_the_limit_keeps_that_word(self):
        assert _metadata(**{"Activity Name": "x" * 249 + " tail"}).name == "x" * 249

    def test_a_name_without_a_space_is_cut_hard(self):
        assert _metadata(**{"Activity Name": "y" * 400}).name == "y" * 250


def _media_count(db, activity_id) -> int:
    return len(
        db.scalars(
            select(activity_media_models.ActivityMedia).where(
                activity_media_models.ActivityMedia.activity_id == activity_id
            )
        ).all()
    )


class TestExportLayout:
    def test_activity_files_are_those_directly_in_the_activities_folder(self):
        is_activity = strava_bulk._is_activity_member

        assert is_activity("activities/123.fit.gz")
        assert is_activity("activities/45.gpx")
        assert not is_activity("activities.csv")
        assert not is_activity("media/photo.jpg")
        assert not is_activity("activities/readme.txt")
        assert not is_activity("activities/.DS_Store")

    @pytest.mark.parametrize(
        "name",
        [
            "export/activities/1.fit",
            "__MACOSX/activities/1.fit",
            "__MACOSX/activities/._1.fit",
            "activities/sub/1.fit",
            "activities/._1.fit",
            "routes/activities/1.gpx",
        ],
    )
    def test_an_activity_is_accepted_only_directly_in_the_root_activities_folder(self, name):
        assert not strava_bulk._is_activity_member(name)
        assert not strava_bulk._is_export_member(name)

    @pytest.mark.parametrize(
        "name", ["export/activities.csv", "__MACOSX/activities.csv", "__MACOSX/media/._p.jpg", "export/media/p.jpg"]
    )
    def test_the_manifest_and_photos_are_accepted_only_at_the_archive_root(self, name):
        assert not strava_bulk._is_export_member(name)

    def test_the_export_is_its_manifest_activities_and_photos_only(self):
        is_export = strava_bulk._is_export_member

        assert is_export("activities.csv")
        assert is_export("activities/1.fit")
        assert is_export("media/p.jpg")
        assert not is_export("notes.txt")
        assert not is_export("profile.csv")

    def test_the_gear_files_belong_to_the_export_at_the_archive_root_only(self):
        is_export = strava_bulk._is_export_member

        for name in ("bikes.csv", "shoes.csv", "components.csv"):
            assert is_export(name)
            assert not is_export(f"export/{name}")
            assert not strava_bulk._is_activity_member(name)

    def test_the_format_is_registered_under_strava_with_a_directory_per_user(self):
        provider_registry.clear()
        try:
            strava_bulk.register_bulk_import_format()
            registered = provider_registry.get_bulk_format("strava")
            user_id = uuid.uuid4()

            assert registered is not None
            assert registered.drop_directory(user_id) == f"{core_config.settings.FILES_DIR}/strava_import/{user_id}"
        finally:
            provider_registry.clear()


class TestCheckLayout:
    def test_a_root_manifest_is_a_strava_export(self):
        strava_bulk._check_layout(["activities.csv", "activities/1.fit", "media/p.jpg"])

    def test_an_archive_without_a_manifest_is_refused_with_its_own_problem_type(self):
        with pytest.raises(core_exceptions.MissingManifestError):
            strava_bulk._check_layout(["activities/1.fit", "__MACOSX/._activities.csv"])

    @pytest.mark.parametrize(
        "names",
        [["export/activities.csv", "export/activities/1.fit"], ["export/activities/1.fit"], ["x/activities.csv"]],
    )
    def test_an_export_zipped_inside_a_folder_is_refused_with_its_own_problem_type(self, names):
        with pytest.raises(core_exceptions.ExportInFolderError, match="contents"):
            strava_bulk._check_layout(names)

    def test_operating_system_metadata_does_not_make_a_wrapper_folder(self):
        with pytest.raises(core_exceptions.MissingManifestError):
            strava_bulk._check_layout(["__MACOSX/export/activities.csv"])

    def test_the_format_registers_the_check(self):
        provider_registry.clear()
        try:
            strava_bulk.register_bulk_import_format()
            registered = provider_registry.get_bulk_format("strava")

            assert registered is not None
            assert registered.check_layout is strava_bulk._check_layout
        finally:
            provider_registry.clear()


class TestBuildSource:
    def test_it_parses_the_manifest_and_reads_the_users_gear(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            gears_integration.create_multiple_gears([gear_payload("Bike", user_id=user.id)], user.id, db)
            db.commit()
        members = {"activities.csv": _csv(_row(Filename="activities/1.fit"))}

        source = strava_bulk._build_source(user.id, _reader(members), list(members))

        assert list(source.strava_activities.by_filename) == ["1.fit"]
        assert list(source.gear_nickname_to_id) == ["bike"]
        assert source.user_id == user.id

    def test_an_archive_without_a_manifest_is_not_a_strava_export(self):
        with pytest.raises(core_exceptions.MissingManifestError):
            strava_bulk._build_source(uuid.uuid4(), _reader({}), [])

    def test_an_unreadable_manifest_is_refused(self):
        with pytest.raises(core_exceptions.InvalidInputError):
            members = {"activities.csv": b"Activity ID,Filename\n1,activities/1.fit\n"}
            strava_bulk._build_source(uuid.uuid4(), _reader(members), list(members))


def _wide_manifest(*rows: dict[str, str]) -> strava_bulk.StravaActivitiesManifest:
    """Parse rows written with the duplicated headers of a real export, as an import does."""
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "activities.csv")
        with open(path, "wb") as handle:
            handle.write(_wide_csv(*rows))
        manifest = strava_bulk.parse_activities_manifest(path)
    assert manifest is not None
    return manifest


class TestPerceivedExertion:
    """Perceived exertion (1 to 10) is stored on Endurain's 10 to 100 scale, only where the file has none."""

    @pytest.mark.parametrize(("written", "stored"), [("1.0", 10), ("7.0", 70), ("7", 70), ("7.5", 75), ("10.0", 100)])
    def test_the_row_gives_the_exertion_times_ten(self, written, stored):
        manifest = _wide_manifest({"Perceived Exertion": written})

        assert strava_bulk.build_metadata("w.fit", manifest).workout_rpe == stored

    def test_a_row_without_exertion_gives_none(self):
        manifest = _wide_manifest({"Perceived Exertion": ""})

        assert strava_bulk.build_metadata("w.fit", manifest).workout_rpe is None

    @pytest.mark.parametrize("written", ["0", "0.0", "0.5", "10.5", "11", "100"])
    def test_a_value_outside_one_to_ten_is_ignored_and_the_manifest_counts_them_in_one_warning(self, caplog, written):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "activities.csv")
            with open(path, "wb") as handle:
                handle.write(
                    _wide_csv(
                        {"Perceived Exertion": written}, {"Filename": "activities/x.fit", "Perceived Exertion": written}
                    )
                )
            with caplog.at_level(logging.WARNING):
                manifest = strava_bulk.parse_activities_manifest(path)

        assert manifest is not None
        assert strava_bulk.build_metadata("w.fit", manifest).workout_rpe is None
        assert strava_bulk.build_metadata("x.fit", manifest).workout_rpe is None
        [record] = [r for r in caplog.records if "perceived exertion" in r.getMessage()]
        assert record.ignored == 2

    def test_an_activity_without_exertion_takes_the_rows(self):
        source = strava_bulk.StravaBulkImportSource(strava_activities=_wide_manifest({}))
        activity = _activity()

        source.apply_metadata(activity, source.metadata_for("w.fit", activity))

        assert activity.workout_rpe == 80

    def test_an_activity_whose_file_records_exertion_keeps_it(self):
        source = strava_bulk.StravaBulkImportSource(strava_activities=_wide_manifest({"Perceived Exertion": "7.0"}))
        activity = _activity()
        activity.workout_rpe = 40

        source.apply_metadata(activity, source.metadata_for("w.fit", activity))

        assert activity.workout_rpe == 40

    def test_each_leg_takes_its_own_rows_exertion_and_the_parent_none(self):
        rows = [
            {"Activity ID": str(10 + index), "Activity Date": _DATES[index], "Filename": f"activities/{name}",
             "Perceived Exertion": exertion}
            for index, (name, exertion) in enumerate([("a.fit", "3.0"), ("b.fit", "9.0"), ("c.fit", "")])
        ]  # fmt: skip
        members = {f"activities/{name}": _FILE for name in ("a.fit", "b.fit", "c.fit")}
        source = strava_bulk.StravaBulkImportSource(
            strava_activities=_wide_manifest(*rows), read_member=_reader(members)
        )
        legs = [_activity(start) for start in _STARTS]
        parent = _activity(_STARTS[0])

        group = source.group_metadata("a.fit", parent, legs, _HASH)
        for leg, metadata in zip(legs, group.legs, strict=True):
            source.apply_metadata(leg, metadata)
        source.apply_metadata(parent, group.parent)

        assert [leg.workout_rpe for leg in legs] == [30, 90, None]
        assert parent.workout_rpe is None


def _fileless_row(activity_id: str = "77", **fields: str) -> dict[str, str]:
    """A wide manifest row of an activity recorded without a file."""
    return {
        "Activity ID": activity_id,
        "Filename": "",
        "Activity Name": "Gym session",
        "Activity Type": "Weight Training",
        "Elapsed Time#2": "3600.5",
        "Moving Time": "3500",
        "Distance#2": "1800.6",
        "Max Speed": "4.5",
        "Average Speed": "0.5",
        "Elevation Gain": "120.4",
        "Elevation Loss": "80",
        "Max Heart Rate#2": "172",
        "Average Heart Rate": "150",
        "Perceived Exertion": "7.0",
        **fields,
    }


class TestActivitiesWithoutAFile:
    """A row the export lists without a file is imported as a manual entry that links its Strava activity."""

    @pytest.fixture(autouse=True)
    def _registered(self, durable_jobs, tmp_path):
        provider_registry.clear()
        strava_integration.register_activity_provider()
        yield
        provider_registry.clear()

    def _run(self, client, members: dict[str, bytes], *, bare: bool = False) -> dict:
        """Import an export; unless ``bare``, one without an activity file gets one the manifest does not list."""
        if not bare and not any(name.startswith("activities/") for name in members):
            members = {**members, "activities/unlisted.gpx": _gpx(datetime(2024, 1, 1, 7, 0, tzinfo=UTC))}
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", _zip(members), "application/zip")},
        )
        assert response.status_code == 202, response.text
        while ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        ):
            pass
        return client.get(f"{_API}/jobs/{response.json()['id']}").json()

    def _stored(self, committed_sessions, user) -> list[activity_models.Activity]:
        with committed_sessions() as db:
            activities = list(
                db.scalars(
                    select(activity_models.Activity)
                    .where(
                        activity_models.Activity.user_id == user.id,
                        activity_models.Activity.start_time < datetime(2024, 1, 1, tzinfo=UTC),
                    )
                    .order_by(activity_models.Activity.start_time)
                )
            )
            for activity in activities:
                activity.sources  # noqa: B018 - loaded before the session closes
            db.expunge_all()
        return activities

    @pytest.fixture
    def owner(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db, timezone="Europe/Lisbon")
            db.commit()
        return user

    def test_a_row_becomes_an_activity_with_the_values_of_its_row(self, sign_in, committed_sessions, owner):
        with committed_sessions() as db:
            gears_integration.create_multiple_gears(
                [gear_payload("Pegasus", user_id=owner.id, gear_type="shoes")], owner.id, db
            )
            db.commit()
        row = _fileless_row(
            **{
                "Activity Type": "Run",
                "Activity Description": "Felt good",
                "Activity Private Note": "Knee",
                "Activity Gear": "Pegasus",
            }
        )
        client = sign_in(owner).client

        job = self._run(client, {"activities.csv": _wide_csv(row)})

        assert (job["status"], job["files_total"], job["files_done"], job["files_skipped"], job["files_failed"]) == (
            "succeeded",
            2,
            2,
            0,
            0,
        )
        [activity] = self._stored(committed_sessions, owner)
        with committed_sessions() as db:
            gear = gears_integration.get_gear_user(owner.id, db)[0]
        assert (activity.name, activity.activity_type) == ("Gym session", activity_constants.ActivityType.RUN.stored)
        assert activity.start_time == datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)
        assert activity.end_time == activity.start_time + timedelta(seconds=3600.5)
        assert (activity.total_elapsed_time, activity.total_timer_time) == (3600.5, 3500.0)
        assert (activity.distance, activity.average_hr, activity.max_hr) == (1801, 150, 172)
        assert (activity.average_speed, activity.max_speed, activity.pace) == (0.5, 4.5, 2.0)
        assert (activity.elevation_gain, activity.elevation_loss, activity.workout_rpe) == (120, 80, 70)
        assert (activity.description, activity.private_notes, activity.timezone) == (
            "Felt good",
            "Knee",
            "Europe/Lisbon",
        )
        assert (activity.calories, activity.gear_ids) == (None, [gear.id])
        assert sorted(
            (source.kind, source.external_id, source.channel, source.precedence) for source in activity.sources
        ) == [("manual", None, "manual", -1), ("strava", "77", "bulk_import", 0)]
        assert (activity.file_id, activity.strava_activity_id) == (None, 77)

    def test_the_detail_view_works_and_there_are_no_streams(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client
        self._run(client, {"activities.csv": _wide_csv(_fileless_row())})
        [activity] = self._stored(committed_sessions, owner)

        detail = client.get(f"{_API}/activities/{activity.id}")
        streams = client.get(f"{_API}/activities/{activity.id}/streams")

        assert detail.status_code == 200, detail.text
        assert detail.json()["name"] == "Gym session"
        assert streams.status_code == 200, streams.text
        assert not streams.json()["offsets_ms"]

    def test_a_sport_endurain_has_no_type_for_is_a_workout_named_for_its_type_when_the_row_has_no_name(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client

        self._run(
            client, {"activities.csv": _wide_csv(_fileless_row(**{"Activity Type": "Zumba", "Activity Name": ""}))}
        )

        [activity] = self._stored(committed_sessions, owner)
        assert (activity.activity_type, activity.name) == (activity_constants.ActivityType.WORKOUT.stored, "Workout")

    def test_a_description_with_a_nul_is_stored_with_the_nul_dropped(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client

        job = self._run(
            client, {"activities.csv": _wide_csv(_fileless_row(**{"Activity Description": "tempo\x00 run"}))}
        )

        [activity] = self._stored(committed_sessions, owner)
        assert (job["files_failed"], activity.description) == (0, "tempo run")

    def test_the_photos_of_the_row_are_attached(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client
        members = {
            "activities.csv": _wide_csv(_fileless_row(Media="media/a.jpg|media/b.jpg")),
            "media/a.jpg": _jpeg("red"),
            "media/b.jpg": _jpeg("blue"),
        }

        self._run(client, members)

        [activity] = self._stored(committed_sessions, owner)
        with committed_sessions() as db:
            media = db.scalars(
                select(activity_media_models.ActivityMedia).where(
                    activity_media_models.ActivityMedia.activity_id == activity.id
                )
            ).all()
        assert len(media) == 2

    def test_the_activity_is_created_on_the_bulk_import_channel_so_nobody_is_notified_of_it(
        self, sign_in, committed_sessions, owner, _publish_local_platform
    ):
        created: list = []
        _publish_local_platform.events.subscribe(activity_events.ACTIVITY_CREATED, created.append)
        client = sign_in(owner).client

        self._run(client, {"activities.csv": _wide_csv(_fileless_row())})

        assert sorted(event.payload["channel"] for event in created) == ["bulk_import", "bulk_import"]

    def test_a_rerun_imports_nothing_and_counts_every_row_skipped(self, sign_in, committed_sessions, owner):
        client = sign_in(owner).client
        members = {"activities.csv": _wide_csv(_fileless_row("77"), _fileless_row("78", **{"Activity Date": _LATER}))}
        self._run(client, members)

        job = self._run(client, members)

        assert (job["status"], job["files_total"], job["files_done"], job["files_skipped"], job["files_failed"]) == (
            "succeeded",
            3,
            3,
            3,
            0,
        )
        assert len(self._stored(committed_sessions, owner)) == 2

    def test_a_row_of_an_effort_the_user_has_is_already_present_and_links_its_strava_id_to_it(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client
        self._run(client, {"activities.csv": _wide_csv(_fileless_row("77"))})

        job = self._run(client, {"activities.csv": _wide_csv(_fileless_row("99"))})

        assert (job["files_done"], job["files_skipped"], job["files_failed"]) == (2, 2, 0)
        [activity] = self._stored(committed_sessions, owner)
        assert [source.external_id for source in activity.sources if source.kind == "strava"] == ["77", "99"]

    def test_an_export_of_rows_without_files_only_is_accepted_and_imports_the_rows(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client
        rows = _wide_csv(_fileless_row("77"), _fileless_row("78", **{"Activity Date": _LATER}))

        job = self._run(client, {"activities.csv": rows}, bare=True)

        assert (job["status"], job["files_total"], job["files_done"], job["files_failed"]) == ("succeeded", 2, 2, 0)
        assert len(self._stored(committed_sessions, owner)) == 2

    def test_an_export_with_no_manifest_and_no_files_is_still_refused(self, sign_in, owner):
        client = sign_in(owner).client

        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": "strava"},
            files={"file": ("export.zip", _zip({"media/a.jpg": _jpeg("red")}), "application/zip")},
        )

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:missing-manifest"

    def _media(self, committed_sessions, activity_id) -> list[activity_media_models.ActivityMedia]:
        with committed_sessions() as db:
            return list(
                db.scalars(
                    select(activity_media_models.ActivityMedia).where(
                        activity_media_models.ActivityMedia.activity_id == activity_id
                    )
                )
            )

    def test_a_rerun_counted_skipped_attaches_the_photos_it_lacks_and_does_not_duplicate_the_others(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client
        photo = {"media/a.jpg": _jpeg("red"), "media/b.jpg": _jpeg("blue")}
        self._run(client, {"activities.csv": _wide_csv(_fileless_row(Media="media/a.jpg")), **photo})
        [activity] = self._stored(committed_sessions, owner)
        assert len(self._media(committed_sessions, activity.id)) == 1

        job = self._run(client, {"activities.csv": _wide_csv(_fileless_row(Media="media/a.jpg|media/b.jpg")), **photo})

        assert (job["files_done"], job["files_skipped"]) == (2, 2)
        assert len(self._media(committed_sessions, activity.id)) == 2

    def test_the_photos_of_a_row_of_an_effort_the_user_has_go_to_that_activity(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client
        self._run(client, {"activities.csv": _wide_csv(_fileless_row("77"))})

        self._run(
            client,
            {"activities.csv": _wide_csv(_fileless_row("99", Media="media/a.jpg")), "media/a.jpg": _jpeg("red")},
        )

        [activity] = self._stored(committed_sessions, owner)
        assert len(self._media(committed_sessions, activity.id)) == 1

    def test_a_row_without_a_valid_activity_id_is_imported_and_a_rerun_finds_it_by_its_effort(
        self, sign_in, committed_sessions, owner
    ):
        client = sign_in(owner).client
        members = {"activities.csv": _wide_csv(_fileless_row("not an id"))}

        first = self._run(client, members)
        second = self._run(client, members)

        assert (first["files_done"], first["files_skipped"]) == (2, 0)
        assert (second["files_done"], second["files_skipped"]) == (2, 2)
        [activity] = self._stored(committed_sessions, owner)
        assert [source.kind for source in activity.sources] == ["manual"]

    @pytest.mark.parametrize(
        "fields",
        [
            {"Elapsed Time#2": "nan"},
            {"Elapsed Time#2": ""},
            {"Elapsed Time#2": "0"},
            {"Distance#2": "-5"},
            {"Distance#2": ""},
            {"Activity Date": "21 Oct 2023"},
            {"Elapsed Time#2": "1e300"},
            {"Elapsed Time#2": "1000000000000"},
            {"Elapsed Time#2": "864000"},
            {"Moving Time": "3601"},
            {"Distance#2": "3000000000"},
            {"Elevation Gain": "3000000000"},
            {"Elevation Loss": "3000000000"},
            {"Max Heart Rate#2": "1e300"},
            {"Average Speed": "100000000000"},
            {"Max Speed": "100000000000"},
            {"Average Speed": "0.00000000001"},
            {"Average Speed": "1e-300"},
        ],
        ids=[
            "nan elapsed",
            "no elapsed",
            "zero elapsed",
            "negative distance",
            "no distance",
            "unreadable date",
            "elapsed 1e300",
            "elapsed past the calendar",
            "elapsed of ten days",
            "moving time above elapsed",
            "distance above the column",
            "elevation gain above the column",
            "elevation loss above the column",
            "heart rate above the column",
            "average speed above the column",
            "max speed above the column",
            "speed whose pace is above the column",
            "tiny speed",
        ],
    )
    def test_a_row_that_is_not_an_activity_is_counted_failed_by_its_id_and_the_job_goes_on(
        self, sign_in, committed_sessions, owner, caplog, fields
    ):
        client = sign_in(owner).client
        rows = [_fileless_row("77", **fields), _fileless_row("78", **{"Activity Date": _LATER})]

        with caplog.at_level(logging.WARNING):
            job = self._run(client, {"activities.csv": _wide_csv(*rows)})

        assert (job["status"], job["files_done"], job["files_failed"], job["failed_files"]) == (
            "succeeded",
            2,
            1,
            [{"name": "manifest:77", "reason": "invalid_file"}],
        )
        [activity] = self._stored(committed_sessions, owner)
        assert [source.external_id for source in activity.sources if source.kind == "strava"] == ["78"]
        [record] = [r for r in caplog.records if "without a file could not be imported" in r.getMessage()]
        assert record.entry == "manifest:77"
        assert "Gym session" not in str(record.__dict__)
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR], "a bad row is not a server error"

    def test_the_files_come_first_and_a_batch_that_stops_among_the_rows_resumes_after_the_last_one(
        self, sign_in, committed_sessions, owner, monkeypatch
    ):
        monkeypatch.setattr(ingestion_bulk_import, "_BATCH_MAX_FILES", 2)
        client = sign_in(owner).client
        rows = [
            {"Activity ID": "1", "Filename": "activities/1.gpx"},
            _fileless_row("30", **{"Activity Date": _LATER}),
            _fileless_row("4", **{"Activity Date": _LATEST}),
            _fileless_row("500", **{"Activity Date": _LATEST_2}),
        ]
        members = {
            "activities.csv": _wide_csv(*rows),
            "activities/1.gpx": _gpx(datetime(2023, 10, 21, 7, 41, 47, tzinfo=UTC)),
        }

        job = self._run(client, members)

        assert (job["status"], job["files_total"], job["files_done"], job["files_failed"]) == ("succeeded", 4, 4, 0)
        assert len(self._stored(committed_sessions, owner)) == 4
        with committed_sessions() as db:
            cursor = db.scalars(select(ingestion_models.ActivityIngestionJob.cursor)).one()
        assert cursor == "manifest:500"


class TestFilelessEntries:
    """The rows without a file are listed under stable ids a job can resume by."""

    def _source(self, *rows: dict[str, str]) -> strava_bulk.StravaBulkImportSource:
        return strava_bulk.StravaBulkImportSource(user_id=uuid.uuid4(), strava_activities=_wide_manifest(*rows))

    def test_the_ids_are_the_strava_activity_ids_sorted_as_text(self):
        source = self._source(
            _fileless_row("500"), _fileless_row("30"), _fileless_row("4"), {"Filename": "activities/a.fit"}
        )

        assert source.fileless_entries() == ["manifest:30", "manifest:4", "manifest:500"]

    def test_a_row_without_a_valid_id_is_named_by_its_place_among_the_rows_without_a_file(self):
        source = self._source(_fileless_row("9"), _fileless_row("x"), _fileless_row(""))

        assert source.fileless_entries() == ["manifest:9", "manifest:row-000001", "manifest:row-000002"]

    def test_an_activity_the_manifest_lists_twice_is_one_entry_from_its_first_row(self):
        source = self._source(
            _fileless_row("9", **{"Activity Name": "First"}), _fileless_row("9", **{"Activity Name": "Second"})
        )

        assert source.fileless_entries() == ["manifest:9"]
        assert source.build_fileless_activity("manifest:9", "UTC").activity.name == "First"

    def test_a_source_without_a_manifest_lists_none(self):
        assert strava_bulk.StravaBulkImportSource().fileless_entries() == []

    def test_an_entry_the_manifest_does_not_list_is_not_found(self):
        with pytest.raises(core_exceptions.NotFoundError):
            self._source(_fileless_row("9")).build_fileless_activity("manifest:10", "UTC")

    def test_the_generic_source_lists_none_and_builds_none(self):
        source = activity_ingestion_contracts.BulkImportSource()

        assert source.fileless_entries() == []
        with pytest.raises(core_exceptions.NotFoundError):
            source.build_fileless_activity("manifest:1", None)

    def test_a_long_description_and_note_are_cut_to_what_an_activity_holds(self):
        source = self._source(
            _fileless_row("9", **{"Activity Description": "d" * 3000, "Activity Private Note": "n" * 3000})
        )

        activity = source.build_fileless_activity("manifest:9", "UTC").activity

        assert (len(activity.description), len(activity.private_notes)) == (2500, 2500)

    def test_a_perceived_exertion_outside_the_scale_gives_no_rpe(self):
        source = self._source(_fileless_row("9", **{"Perceived Exertion": "11"}))

        assert source.build_fileless_activity("manifest:9", "UTC").activity.workout_rpe is None
