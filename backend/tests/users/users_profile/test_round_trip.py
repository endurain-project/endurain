"""A profile export fed back into an import, on the real database and the test platform's local storage.

Pins what the profile archive carries today: every section, the split per-activity files, the
stored blobs and the way archived ids are re-keyed onto the rows the import creates. The first test
exports a seeded account, wipes it, imports the archive into a fresh account with the same
username and email, exports again and expects the two archives to describe the same data. The
second imports a checked-in archive, so the archive format stays importable.
"""

import base64
import io
import json
import re
import struct
import uuid
import zipfile
import zlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import jasil.providers as platform_providers
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

import core.config as core_config
import core.hashing as core_hashing
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity_climbs.contracts as climbs_contracts
import modules.activities.activity_climbs.crud as climbs_crud
import modules.activities.activity_file_storage.constants as activity_file_constants
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_laps.crud as laps_crud
import modules.activities.activity_media.constants as media_constants
import modules.activities.activity_media.contracts as media_contracts
import modules.activities.activity_media.crud as media_crud
import modules.activities.activity_sets.contracts as sets_contracts
import modules.activities.activity_sets.crud as sets_crud
import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_workout_steps.contracts as steps_contracts
import modules.activities.activity_workout_steps.crud as steps_crud
import modules.garmin.crud as garmin_crud
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.integration_service as gear_integration
import modules.gears.gear.schema as gear_schema
import modules.gears.gear_components.crud as components_crud
import modules.gears.gear_components.schema as components_schema
import modules.health.health_fasting.contracts as fasting_contracts
import modules.health.health_fasting.schema as fasting_schema
import modules.health.health_fasting.service as fasting_service
import modules.health.health_poop.contracts as poop_contracts
import modules.health.health_poop.service as poop_service
import modules.health.health_sleep.contracts as sleep_contracts
import modules.health.health_sleep.integration_service as sleep_integration
import modules.health.health_steps.contracts as steps_health_contracts
import modules.health.health_steps.integration_service as steps_health_integration
import modules.health.health_targets.crud as targets_crud
import modules.health.health_targets.schema as targets_schema
import modules.health.health_water.contracts as water_contracts
import modules.health.health_water.service as water_service
import modules.health.health_weight.contracts as weight_contracts
import modules.health.health_weight.integration_service as weight_integration
import modules.strava.crud as strava_crud
import modules.users.users.constants as users_constants
import modules.users.users.crud as users_crud
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
import modules.users.users_default_gear.schema as default_gear_schema
import modules.users.users_default_gear.service as default_gear_service
import modules.users.users_goals.integration_service as goals_integration
import modules.users.users_goals.schema as goals_schema
import modules.users.users_privacy_settings.integration_service as privacy_integration
import modules.users.users_privacy_settings.schema as privacy_schema
import modules.users.users_profile.constants as profile_constants
import modules.users.users_profile.exceptions as profile_exceptions
import modules.users.users_profile.export_service as profile_export_service
import modules.users.users_profile.import_service as profile_import_service
import modules.users.users_profile.service as profile_service
from modules.health.health_weight.bmi import calculate_bmi
from tests._factories import garmin as garmin_factories
from tests._factories import strava as strava_factories
from tests._factories.activities import make_activity, make_samples
from tests._factories.health import (
    make_client_source,
    make_health_sleep,
    make_health_steps,
    make_health_water,
    make_health_weight,
)
from tests._factories.ingestion import retain_file
from tests._factories.users import make_user

#: The checked-in archive of an export written by v0.21, before an archive named its release, which the import refuses.
_PRE_V2027_1_FIXTURE = Path(__file__).parent / "fixtures" / "profile_export_archive_v0_21.json"

_USERNAME = "roundtrip"
_EMAIL = "round.trip@example.com"

#: Small enough that the activities are exported and imported over more than one batch.
_BATCH_SIZE = 4

_MEMORY_LIMIT_MB = 1_000_000

_ACTIVITY_FILE_AREA = activity_file_constants.ACTIVITY_FILE_STORAGE_AREA

_GPX = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<gpx version="1.1" creator="endurain-test" xmlns="http://www.topografix.com/GPX/1/1">'
    b"<trk><name>Seed</name><trkseg>"
    b'<trkpt lat="38.7" lon="-9.1"><ele>10</ele><time>2026-07-28T09:00:00Z</time></trkpt>'
    b'<trkpt lat="38.8" lon="-9.2"><ele>12</ele><time>2026-07-28T09:00:10Z</time></trkpt>'
    b"</trkseg></trk></gpx>"
)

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

#: The entries that hold one record per date and data source.
_PER_SOURCE_ENTRIES = {f"data/health_{kind}.json" for kind in ("steps", "weight", "water", "sleep")}
#: Keys that name another row; the normaliser re-keys them onto the position of the row they name.
_GEAR_KEYS = re.compile(r"(^|_)gear_id$")


@pytest.fixture
def storage(_publish_local_platform) -> platform_providers.StorageProvider:
    return _publish_local_platform.storage


@pytest.fixture(autouse=True)
def _small_export_batches(monkeypatch):
    """Export a few activities at a time, so the activities are read over several pages."""
    # The pytest process holds what earlier tests allocated, which the memory limit is not about.
    config = profile_export_service.ExportPerformanceConfig(batch_size=_BATCH_SIZE, max_memory_mb=_MEMORY_LIMIT_MB)
    monkeypatch.setattr(
        profile_export_service.ExportPerformanceConfig, "get_auto_config", classmethod(lambda cls: config)
    )


@pytest.fixture(autouse=True)
def _small_export_parts(monkeypatch):
    """Close a part after every record, so the split components come in several files and an activity spans them."""
    monkeypatch.setattr(profile_constants, "ARCHIVE_PART_TARGET_BYTES", 1)


def _png(width: int = 2, height: int = 2, shade: int = 200) -> bytes:
    """Return a valid PNG, different for each shade."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + bytes([shade, shade, shade]) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def _create_account(factory: sessionmaker[Session]) -> uuid.UUID:
    """Create the account the archive is exported from and imported into, with its default rows.

    Strava and Garmin Connect are linked, so their gear sync settings, which live with the link, are exported and
    imported.
    """
    with factory() as db:
        created = make_user(db, name="Round Trip", username=_USERNAME, email=_EMAIL)
        strava_factories.link_strava(db, created.id)
        garmin_factories.link_garmin(db, created.id)
        db.commit()
        return created.id


def _activity(user_id: uuid.UUID, index: int, gear_id: uuid.UUID) -> activity_contracts.ActivityCore:
    return activity_contracts.ActivityCore(
        user_id=user_id,
        name=f"Ride {index}",
        description=f"Seed activity {index}",
        distance=10_000 + index * 1_000,
        activity_type=1 if index % 2 else 4,
        start_time=datetime(2026, 7, 20 + index, 9, 0, tzinfo=UTC),
        end_time=datetime(2026, 7, 20 + index, 10, 0, tzinfo=UTC),
        timezone="Europe/Lisbon",
        total_elapsed_time=3600.0,
        total_timer_time=3540.0,
        calories=500 + index,
        elevation_gain=120.0 + index,
        visibility=2,
        gear_ids=[gear_id],
        **{flag: index == 2 for flag in _PRIVACY_FLAGS},
    )


def _seed_gears(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    road = gear_crud.create_gear(
        gear_schema.GearCreate(
            nickname="Road Bike",
            gear_type=gear_schema.GearType.BIKE,
            brand="Canyon",
            model="Endurace",
            initial_distance=12_500.0,
        ),
        user_id,
        db,
    )
    shoes = gear_crud.create_gear(
        gear_schema.GearCreate(nickname="Trail Shoes", gear_type=gear_schema.GearType.SHOES, brand="Hoka"),
        user_id,
        db,
    )
    components_crud.create_gear_component(
        components_schema.GearComponentCreate(
            gear_id=road.id,
            type="chain",
            brand="Shimano",
            model="XT",
            purchase_date=date(2026, 1, 5),
            expected_usage=3000,
            purchase_value="45.50",
        ),
        user_id,
        db,
    )
    components_crud.create_gear_component(
        components_schema.GearComponentCreate(gear_id=road.id, type="cassette", brand="SRAM", model="XG"),
        user_id,
        db,
    )
    return [road.id, shoes.id]


def _seed_activities(
    db: Session, user_id: uuid.UUID, gear_ids: list[uuid.UUID], storage: platform_providers.StorageProvider
):
    """Add three activities with every kind of per-activity child, an activity file and a media blob."""
    for index in range(3):
        # Each activity is stored with the source ingestion gives it, so the archive lists sources as a real one does.
        source = activity_contracts.NewSource(
            "file",
            None,
            core_hashing.sha256_hex(f"seed-{index}".encode()),
            datetime(2026, 7, 20 + index, 9, tzinfo=UTC),
            2,
        )
        created = activity_crud.create_activity(_activity(user_id, index, gear_ids[index % 2]), db, source=source)
        activity_id = created.id
        assert activity_id is not None
        laps_crud.create_activity_laps(
            [
                {"start_time": f"2026-07-{20 + index}T09:00:00", "total_distance": 5_000 + lap, "total_calories": lap}
                for lap in range(2)
            ],
            activity_id,
            db,
        )
        sets_crud.create_activity_sets(
            [
                sets_contracts.ActivitySetsCreate(
                    activity_id=activity_id,
                    duration=30.5 + part,
                    repetitions=10,
                    weight=20.0,
                    set_type="active",
                    start_time=f"2026-07-{20 + index}T09:0{part}:00",
                    category=1,
                    category_subtype=2,
                )
                for part in range(2)
            ],
            activity_id,
            db,
        )
        climbs_crud.create_activity_climbs(
            [
                climbs_contracts.ActivityClimbsCreate(
                    start_time=datetime(2026, 7, 20 + index, 9, climb, tzinfo=UTC),
                    duration=42.5,
                    grade_scale="vermin",
                    grade_code=6 + climb,
                    completed=climb == 1,
                    sent=False,
                    falls=climb,
                )
                for climb in range(2)
            ],
            activity_id,
            db,
        )
        streams_crud.create_activity_samples(
            activity_id,
            streams_contracts.ParsedSamples(
                offsets_ms=[0, 1500, 3000],
                heart_rate=[120.0 + index, None, 125.0 + index],
                speed=[2.5, 3.0, 3.5],
                distance=[0.0, 4.0, 9.5],
                latitude=[38.7 + index, 38.8 + index, None],
                longitude=[-9.1 - index, -9.2 - index, None],
            ),
            db,
        )
        steps_crud.create_activity_workout_steps(
            [
                steps_contracts.ActivityWorkoutStepsCreate(
                    message_index=step, duration_type="time", duration_value=60.0 + step, intensity="active"
                )
                for step in range(2)
            ],
            activity_id,
            db,
        )
        media_key = f"{activity_id}_seed{index}.png"
        blob = _png(shade=100 + index)
        media_crud.create_activity_medias(
            [
                media_contracts.ActivityMediaCreate(
                    media_path=media_key, media_type=1, content_hash=core_hashing.sha256_hex(blob)
                )
            ],
            activity_id,
            db,
        )
        storage.save(media_constants.MEDIA_STORAGE_AREA, media_key, blob)
        if index != 1:
            # Committed first: two activities with the same file take one row, and the second stage must see the first.
            db.commit()
            retain_file(user_id, activity_id, _GPX, storage, extension=".gpx")


def _seed_health(db: Session, user_id: uuid.UUID) -> None:
    watch = make_client_source(db, user_id, name="Watch")
    for day in range(1, 4):
        weight_integration.upsert_health_weight(
            user_id,
            weight_contracts.HealthWeightImport(
                date=date(2026, 7, day), weight_kg=70.0 + day, body_fat_percent=15.5, source="garmin"
            ),
            db,
        )
        sleep_integration.upsert_health_sleep(
            user_id,
            sleep_contracts.HealthSleepImport(
                date=date(2026, 7, day),
                sleep_start_time_gmt=datetime(2026, 7, day, 22, 0, tzinfo=UTC),
                sleep_end_time_gmt=datetime(2026, 7, day + 1, 6, 0, tzinfo=UTC),
                total_sleep_seconds=27_000 + day,
                deep_sleep_seconds=5_000,
                sleep_score_overall=80 + day,
            ),
            db,
        )
        steps_health_integration.upsert_health_steps(
            user_id, steps_health_contracts.HealthStepsImport(date=date(2026, 7, day), steps=8_000 + day), db
        )
        from_watch = {"data_source": watch, "date": date(2026, 7, day), "source": "client"}
        make_health_steps(db, user_id, steps=9_000 + day, **from_watch)
        make_health_weight(db, user_id, weight_kg=71.0 + day, bmi=calculate_bmi(71.0 + day, 178), **from_watch)
        make_health_water(db, user_id, amount_ml=1_000.0 + day, **from_watch)
        make_health_sleep(db, user_id, total_sleep_seconds=26_000 + day, **from_watch)
        water_service.stage_upsert_health_water(
            user_id, water_contracts.HealthWaterImport(date=date(2026, 7, day), amount_ml=1_500.0 + day), db
        )
    targets_crud.edit_health_targets(
        targets_schema.HealthTargetsUpdate(
            weight_kg=68.0, steps=10_000, sleep_seconds=28_800, water_ml=2_000, poop_count=1
        ),
        user_id,
        db,
        if_match="*",
    )
    fasting_service.stage_import_health_fasting(
        user_id,
        fasting_contracts.HealthFastingImport(
            fast_start_time=datetime(2026, 7, 1, 20, 0, tzinfo=UTC),
            fast_end_time=datetime(2026, 7, 2, 12, 0, tzinfo=UTC),
            target_duration_seconds=57_600,
            status=fasting_schema.FastingStatus.COMPLETED,
            notes="16:8",
        ),
        db,
    )
    poop_service.stage_import_health_poop(
        user_id,
        poop_contracts.HealthPoopImport(date_time=datetime(2026, 7, 1, 8, 0, tzinfo=UTC), bristol_type=4, notes="ok"),
        db,
    )


def _seed(factory: sessionmaker[Session], storage: platform_providers.StorageProvider) -> uuid.UUID:
    """Create the account and fill every section the archive carries; return its id."""
    user_id = _create_account(factory)
    with factory() as db:
        users_integration.edit_profile(
            user_id,
            users_schema.ProfileUpdate(city="Lisbon", height=178, birthdate=date(1990, 5, 17)),
            db,
            if_match="*",
        )
        gear_ids = _seed_gears(db, user_id)
        default_gear_service.stage_default_gear_edit(
            default_gear_schema.UserDefaultGearUpdate(
                assignments=[
                    default_gear_schema.DefaultGearAssignment(activity_type="ride", gear_ids=[gear_ids[0]]),
                    default_gear_schema.DefaultGearAssignment(activity_type="run", gear_ids=[gear_ids[1]]),
                ]
            ),
            user_id,
            db,
            if_match="*",
        )
        for goal_type, goal in (("calories", {"goal_calories": 5000}), ("distance", {"goal_distance": 40_000})):
            goals_integration.create_goal(
                user_id,
                goals_schema.UserGoalCreate(interval="weekly", activity_type="run", goal_type=goal_type, **goal),
                db,
            )
        strava_crud.set_strava_sync_gear_if_linked(user_id, True, db)
        garmin_crud.set_garminconnect_sync_gear_if_linked(user_id, True, db)
        privacy_integration.edit_privacy_settings(
            user_id,
            privacy_schema.UserPrivacySettingsUpdate(hide_activity_map=True, hide_activity_hr=True),
            db,
            if_match="*",
        )
        _seed_activities(db, user_id, gear_ids, storage)
        _seed_health(db, user_id)
        db.commit()
    with factory() as db:
        users_integration.store_user_photo(user_id, ".png", _png(8, 8, 50), storage, db)
    return user_id


def _export(factory: sessionmaker[Session], storage: platform_providers.StorageProvider, user_id: uuid.UUID) -> bytes:
    """Export the way production does and read back the staged archive."""
    with factory() as db:
        profile_service.stage_export(user_id, storage, db)
    key = profile_constants.export_staged_key(user_id)
    data = storage.get(profile_constants.EXPORT_STAGING_AREA, key)
    assert data is not None
    storage.delete(profile_constants.EXPORT_STAGING_AREA, key)
    return data


def _import(
    factory: sessionmaker[Session], storage: platform_providers.StorageProvider, user_id: uuid.UUID, archive: bytes
) -> dict[str, int]:
    """Import the way the import job does, on a session of its own and a loop of its own."""
    with factory() as db:
        importer = profile_import_service.ImportService(
            user_id,
            storage,
            db,
            profile_import_service.ImportPerformanceConfig(batch_size=_BATCH_SIZE // 2, max_memory_mb=_MEMORY_LIMIT_MB),
        )
        return importer.import_from_zip_data(archive)


def _wipe(factory: sessionmaker[Session], storage: platform_providers.StorageProvider, user_id: uuid.UUID) -> None:
    """Delete the account's rows and every blob the account owned, activities and files first as erasure does."""
    with factory() as db:
        db.execute(text("DELETE FROM activities WHERE user_id = :id"), {"id": user_id})
        db.commit()
    activity_file_storage_integration.erase_user_files(user_id, storage, None)
    with factory() as db:
        users_crud.delete_user(user_id, db)
        db.commit()
    for area in (_ACTIVITY_FILE_AREA, media_constants.MEDIA_STORAGE_AREA, users_constants.USER_IMAGE_STORAGE_AREA):
        for key in storage.list_keys(area, ""):
            storage.delete(area, key)


def _entries(archive: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(archive)) as zipf:
        return {name: zipf.read(name) for name in zipf.namelist()}


def _json_entries(entries: dict[str, bytes]) -> dict[str, Any]:
    return {name: json.loads(data) for name, data in entries.items() if name.endswith(".json")}


class _Normaliser:
    """Re-key an archive's ids onto the position of the row they name.

    The import gives every row a new id, so two archives of the same data differ in every id. A gear or an activity is
    identified by its position in the archive's own list, and a health data source by its kind and name. Each key that
    names one (``activity_id``, ``gear_id``, ``*_gear_id``, ``gear_ids``, ``data_source_id``, the id inside a media key
    or a file name) is rewritten to that. A link that points at the wrong row, or at none, shows up as a difference. The
    ids of every other row, the owner, the version counter and the ``updated_at`` stamp, which the import renews, are
    dropped.
    """

    #: ``activity_files/{activity_id}.gpx`` and ``activity_media/{activity_id}_{suffix}``.
    _BLOB = re.compile(r"^(?P<folder>activity_files|activity_media)/(?P<id>[0-9a-f-]{36})(?P<rest>[._].*)$")
    _USER_IMAGE = re.compile(r"^user_images/[0-9a-f-]{36}(?P<ext>\..*)$")
    _MEDIA_KEY = re.compile(r"^(?P<id>[0-9a-f-]{36})_(?P<rest>.*)$")

    def __init__(self, entries: dict[str, Any]) -> None:
        self.gears = {row["id"]: f"gear-{position}" for position, row in enumerate(entries["data/gears.json"])}
        self.activities = {
            row["id"]: f"activity-{position}" for position, row in enumerate(entries["data/activities.json"])
        }

        self.data_sources = {
            row["id"]: f"{row['kind']}-{row['name']}" for row in entries["data/health_data_sources.json"]
        }

    def name(self, entry: str) -> str:
        if match := self._USER_IMAGE.match(entry):
            return f"user_images/user{match['ext']}"
        if match := self._BLOB.match(entry):
            return f"{match['folder']}/{self.activities[match['id']]}{match['rest']}"
        return entry

    def entry(self, name: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if name == "data/health_data_sources.json":
            # The new account's own manual source is younger than the one it stands for.
            return [{"id": source} for source in sorted(self.data_sources[row["id"]] for row in rows)]
        rekeyed = [self._row(name, row) for row in rows]
        if name in _PER_SOURCE_ENTRIES:
            # The records of one day are listed by id, which the import assigns anew.
            rekeyed.sort(key=lambda row: (row["date"], row["data_source_id"]))
        return rekeyed

    def _row(self, name: str, row: dict[str, Any]) -> dict[str, Any]:
        keep_id = {"data/gears.json": self.gears, "data/activities.json": self.activities}.get(name)
        out: dict[str, Any] = {}
        for key, value in row.items():
            if key == "id":
                if keep_id is not None:
                    out[key] = keep_id[value]
            elif key in ("user_id", "version", "updated_at"):
                continue
            elif key == "activity_id":
                out[key] = self.activities[value]
            elif key == "data_source_id":
                out[key] = self.data_sources[value]
            elif _GEAR_KEYS.search(key):
                out[key] = None if value is None else self.gears[value]
            elif key == "gear_ids":
                out[key] = sorted(self.gears[gear_id] for gear_id in value)
            elif key == "assignments":
                out[key] = [
                    {**assignment, "gear_ids": sorted(self.gears[gear_id] for gear_id in assignment["gear_ids"])}
                    for assignment in value
                ]
            elif key == "photo_path":
                # A signed URL naming the owner: only whether there is a photo can carry over.
                out[key] = bool(value)
            elif key == "media_path" and isinstance(value, str) and (match := self._MEDIA_KEY.match(value)):
                out[key] = f"{self.activities[match['id']]}_{match['rest']}"
            else:
                out[key] = value
        return out


#: The per-activity child files, whole or split into numbered parts (``data/activity_laps_001.json``).
_CHILD_FILE = re.compile(r"^data/(?P<family>activity_\w+?)(_\d{3})?\.json$")


def _normalised(archive: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return an archive's JSON entries and binary entries, with ids re-keyed and names made comparable.

    A child file lists its rows in the order of their activity's id, which the import assigns anew, so
    the rows of one kind are compared as a set across its parts, while each part keeps its row count.
    """
    entries = _entries(archive)
    parsed = _json_entries(entries)
    normaliser = _Normaliser(parsed)
    data: dict[str, Any] = {}
    for name, rows in parsed.items():
        if not name.startswith("data/"):
            data[name] = rows
        elif match := _CHILD_FILE.match(name):
            family = normaliser.entry(name, rows)
            data[f"{name} (size)"] = len(rows)
            data.setdefault(f"family:{match['family']}", []).extend(family)
        else:
            data[name] = normaliser.entry(name, rows)
    for key, value in data.items():
        if key.startswith("family:"):
            value.sort(key=lambda row: json.dumps(row, sort_keys=True))
    binaries = {normaliser.name(name): blob for name, blob in entries.items() if not name.endswith(".json")}
    return data, binaries


def test_an_export_imported_into_a_fresh_account_exports_the_same_archive(committed_sessions, storage):
    first_user = _seed(committed_sessions, storage)
    first = _export(committed_sessions, storage, first_user)

    _wipe(committed_sessions, storage, first_user)
    second_user = _create_account(committed_sessions)
    assert second_user != first_user
    imported = _import(committed_sessions, storage, second_user, first)
    second = _export(committed_sessions, storage, second_user)

    first_data, first_binaries = _normalised(first)
    second_data, second_binaries = _normalised(second)

    assert first_data.keys() == second_data.keys()
    assert first_data["data/archive.json"] == [{"release": core_config.API_RELEASE}]
    assert first_data["counts.json"][0]["archive"] == 1
    assert any(name.startswith("data/activity_samples") for name in first_data), "the samples are exported"
    assert "activity_samples" in first_data["counts.json"][0]
    assert any(re.fullmatch(r"data/activity_laps_\d{3}\.json \(size\)", name) for name in first_data), "no split files"
    assert first_binaries.keys() == second_binaries.keys()
    assert {name for name in first_binaries if name.startswith("activity_files/")}
    assert {name for name in first_binaries if name.startswith("activity_media/")}
    assert {name for name in first_binaries if name.startswith("user_images/")}
    for name in first_binaries:
        assert first_binaries[name] == second_binaries[name], name

    assert second_data["counts.json"] == first_data["counts.json"]
    assert imported["gears"] == 2
    assert imported["activities"] == 3
    for name, rows in first_data.items():
        if name != "counts.json":
            assert second_data[name] == rows, name


def test_the_restored_samples_have_their_best_efforts(committed_sessions, storage):
    first_user = _create_account(committed_sessions)
    with committed_sessions() as db:
        make_samples(db, make_activity(db, first_user), list(range(0, 11000, 1000)), power=[200.0] * 11)
        db.commit()
    archive = _export(committed_sessions, storage, first_user)

    _wipe(committed_sessions, storage, first_user)
    second_user = _create_account(committed_sessions)
    _import(committed_sessions, storage, second_user, archive)

    with committed_sessions() as db:
        rows = db.execute(
            text(
                "SELECT e.kind, e.value FROM activity_best_efforts e JOIN activities a ON a.id = e.activity_id "
                "WHERE a.user_id = :id"
            ),
            {"id": second_user},
        ).all()
    assert [tuple(row) for row in rows] == [(101, 200.0)]


def test_an_archive_exported_before_v2027_1_is_refused_and_imports_nothing(committed_sessions, storage):
    document = json.loads(_PRE_V2027_1_FIXTURE.read_text(encoding="utf-8"))
    user_id = _create_account(committed_sessions)

    with pytest.raises(profile_exceptions.ImportArchiveFromOlderVersionError):
        _import(committed_sessions, storage, user_id, _archive_of(document))

    with committed_sessions() as db:
        assert gear_integration.get_gear_user(user_id, db) == []
        assert db.execute(text("SELECT count(*) FROM activities WHERE user_id = :u"), {"u": user_id}).scalar_one() == 0
        assert (
            db.execute(text("SELECT count(*) FROM health_weight WHERE user_id = :u"), {"u": user_id}).scalar_one() == 0
        )


def _archive_of(document: dict[str, dict[str, Any]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
        for name, entry in document.items():
            zipf.writestr(name, json.dumps(entry["json"]) if "json" in entry else base64.b64decode(entry["base64"]))
    return buffer.getvalue()
