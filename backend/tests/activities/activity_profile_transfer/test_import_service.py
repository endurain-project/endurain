"""The activities' section of the profile import, on the real database and the platform's storage."""

import json
import uuid
from typing import Any

import jasil.providers as platform_providers
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_laps.models as laps_models
import modules.activities.activity_media.integration_service as media_integration
import modules.activities.activity_media.models as media_models
import modules.activities.activity_workout_steps.models as steps_models
import modules.users.users_profile.exceptions as profile_exceptions
import modules.users.users_profile.utils as profile_utils
from tests._factories.activities import make_activity, make_activity_children, make_activity_media, store_media_file
from tests._factories.gears import make_gear
from tests._factories.ingestion import release_staged_row_once, retain_file, retained_file
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests.activities.activity_profile_transfer import support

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
    "hide_photos",
)
_ARCHIVED_ACTIVITY = uuid.UUID("00000000-0000-4000-8000-00000000a003")
_ARCHIVED_GEAR = uuid.UUID("00000000-0000-4000-8000-00000000a001")
_UNKNOWN_ACTIVITY = uuid.UUID("00000000-0000-4000-8000-00000000a005")


@pytest.fixture
def storage(_publish_local_platform) -> platform_providers.StorageProvider:
    return _publish_local_platform.storage


def _activity_row(**overrides: Any) -> dict[str, Any]:
    """One archived activity, as an export writes it."""
    row: dict[str, Any] = {
        "id": str(_ARCHIVED_ACTIVITY),
        "distance": 1000,
        "name": "Morning Run",
        "activity_type": 1,
        "start_time": "2024-01-01T08:00:00",
        "end_time": "2024-01-01T09:00:00",
        "total_elapsed_time": 3600.0,
        "total_timer_time": 3500.0,
        "is_hidden": False,
        **{flag: False for flag in _PRIVACY_FLAGS},
    }
    row.update(overrides)
    return row


def _restored(db: Session, user_id: uuid.UUID) -> list[activity_schema.ActivityRead]:
    return activity_integration.list_user_activities_page(user_id, db, page_number=1, num_records=100)


def _seed_source(db: Session, storage: platform_providers.StorageProvider) -> tuple[uuid.UUID, dict[str, bytes]]:
    """Export an account with two activities, each with children, a file and a media blob."""
    source = make_user(db)
    for index in range(2):
        activity = make_activity(db, source.id, name=f"Ride {index}", distance=5000 + index)
        make_activity_children(db, activity)
        make_activity_media(db, activity, f"{activity.id}_photo.png")
        retain_file(source.id, activity.id, support.GPX, storage, extension=".gpx")
        store_media_file(storage, activity.id, "photo.png", support.png(index))
    return source.id, support.export_activities(db, source.id, storage, batch_size=2).entries


class TestRestoreProfile:
    def test_an_empty_archive_restores_nothing_and_reports_every_count_at_zero(self, db: Session, storage) -> None:
        user = make_user(db)

        restored = support.import_activities(db, user.id, storage, {"data/activities.json": []})

        assert restored.after_commit is None
        keys = support.COUNT_KEYS | support.IMPORT_ONLY_COUNT_KEYS
        assert set(restored.counts) >= keys
        assert all(restored.counts[key] == 0 for key in keys)
        assert _restored(db, user.id) == []

    def test_an_archive_that_carries_other_files_has_no_deferred_work(self, db: Session, storage) -> None:
        user = make_user(db)

        restored = support.import_activities(
            db, user.id, storage, {"data/activities.json": [], "user_images/1.png": b"x"}
        )

        assert restored.after_commit is None

    @pytest.mark.parametrize("folder", ["activity_files", "activity_media"])
    def test_files_or_media_in_the_archive_give_deferred_work(self, db: Session, storage, folder: str) -> None:
        user = make_user(db)

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [], f"{folder}/{_ARCHIVED_ACTIVITY}.gpx": b"x"},
            run_after_commit=False,
        )

        assert restored.after_commit is not None

    def test_a_whole_export_is_restored_under_the_importing_user_with_new_ids(self, db: Session, storage) -> None:
        source_id, entries = _seed_source(db, storage)
        target = make_user(db)

        restored = support.import_activities(db, target.id, storage, entries)

        rows = sorted(_restored(db, target.id), key=lambda activity: activity.name)
        assert [(activity.name, activity.distance) for activity in rows] == [("Ride 0", 5000), ("Ride 1", 5001)]
        assert all(activity.user_id == target.id for activity in rows)
        assert {activity.id for activity in rows}.isdisjoint({a.id for a in _restored(db, source_id)})
        assert restored.counts["activities"] == 2
        assert restored.counts["activity_laps"] == 2
        assert restored.counts["activity_sets"] == 2
        assert restored.counts["activity_climbs"] == 2
        assert restored.counts["activity_samples"] == 2
        assert restored.counts["activity_workout_steps"] == 2
        assert restored.counts["activity_media"] == 2
        lap_owners = db.scalars(select(laps_models.ActivityLaps.activity_id)).all()
        assert {activity.id for activity in rows} <= set(lap_owners)

    @pytest.mark.parametrize("source", activity_constants.HeartRateSource)
    def test_the_heart_rate_source_is_exported_by_its_name_and_restored(
        self, db: Session, storage, source: activity_constants.HeartRateSource
    ) -> None:
        exporting = make_user(db)
        make_activity(db, exporting.id, average_hr=150, heart_rate_source=source)
        target = make_user(db)

        exported = support.export_activities(db, exporting.id, storage)
        support.import_activities(db, target.id, storage, exported.entries)

        assert [row["heart_rate_source"] for row in exported.json("data/activities.json")] == [source.value]
        assert [activity.heart_rate_source for activity in _restored(db, target.id)] == [source]

    def test_an_activity_left_out_of_the_thresholds_is_restored_as_one(self, db: Session, storage) -> None:
        exporting = make_user(db)
        make_activity(db, exporting.id, excluded_from_thresholds=True)
        target = make_user(db)

        exported = support.export_activities(db, exporting.id, storage)
        support.import_activities(db, target.id, storage, exported.entries)

        assert [activity.excluded_from_thresholds for activity in _restored(db, target.id)] == [True]

    def test_an_archive_that_does_not_say_whether_an_activity_counts_for_the_thresholds_is_restored_with_it_counting(
        self, db: Session, storage
    ) -> None:
        target = make_user(db)

        support.import_activities(db, target.id, storage, {"data/activities.json": [_activity_row()]})

        assert [activity.excluded_from_thresholds for activity in _restored(db, target.id)] == [False]

    @pytest.mark.parametrize("answer", [True, False, None])
    def test_whether_an_activity_was_a_race_is_restored_as_exported(self, db: Session, storage, answer) -> None:
        exporting = make_user(db)
        make_activity(db, exporting.id, is_race=answer)
        target = make_user(db)

        exported = support.export_activities(db, exporting.id, storage)
        support.import_activities(db, target.id, storage, exported.entries)

        assert [row["is_race"] for row in exported.json("data/activities.json")] == [answer]
        assert [activity.is_race for activity in _restored(db, target.id)] == [answer]

    def test_an_archive_that_does_not_say_whether_an_activity_was_a_race_is_restored_without_an_answer(
        self, db: Session, storage
    ) -> None:
        target = make_user(db)

        support.import_activities(db, target.id, storage, {"data/activities.json": [_activity_row()]})

        assert [activity.is_race for activity in _restored(db, target.id)] == [None]

    @pytest.mark.parametrize("answer", [True, False])
    def test_a_multisport_activity_is_restored_with_its_archived_answer_and_its_leg_without_one(
        self, db: Session, storage, answer: bool
    ) -> None:
        target = make_user(db)
        rows = [
            _activity_row(name="Triathlon", activity_type=activity_constants.ActivityType.MULTISPORT, is_race=answer),
            _activity_row(
                id=str(_UNKNOWN_ACTIVITY), name="Leg", parent_activity_id=str(_ARCHIVED_ACTIVITY), is_race=answer
            ),
        ]

        support.import_activities(db, target.id, storage, {"data/activities.json": rows})

        restored = {
            row.name: row
            for row in db.scalars(
                select(activity_models.Activity).where(activity_models.Activity.user_id == target.id)
            ).all()
        }
        assert restored["Leg"].parent_activity_id == restored["Triathlon"].id
        assert {name: row.is_race for name, row in restored.items()} == {"Triathlon": answer, "Leg": None}

    def test_an_archive_without_a_heart_rate_source_is_restored_with_none(self, db: Session, storage) -> None:
        target = make_user(db)

        support.import_activities(db, target.id, storage, {"data/activities.json": [_activity_row(average_hr=150)]})

        [activity] = _restored(db, target.id)
        assert (activity.average_hr, activity.heart_rate_source) == (150, None)

    def test_an_archive_that_does_not_say_whether_photos_are_hidden_is_restored_with_them_hidden(
        self, db: Session, storage
    ) -> None:
        # Pins "Profile archive" of docs/integrate/changes-v0.22-to-v2027.1.md.
        user = make_user(db)
        row = _activity_row()
        del row["hide_photos"]

        support.import_activities(db, user.id, storage, {"data/activities.json": [row]})

        assert [activity.hide_photos for activity in _restored(db, user.id)] == [True]

    def test_workout_step_names_are_restored_and_a_step_without_one_has_none(self, db: Session, storage) -> None:
        target = make_user(db)
        step = {"id": str(uuid.uuid4()), "activity_id": str(_ARCHIVED_ACTIVITY), "message_index": 0}
        entries = {
            "data/activities.json": [_activity_row()],
            "data/activity_workout_steps.json": [
                {**step, "name": "Heavy day with Bob"},
                {**step, "id": str(uuid.uuid4()), "message_index": 1},
            ],
        }

        restored = support.import_activities(db, target.id, storage, entries)

        names = db.execute(
            select(steps_models.ActivityWorkoutSteps.message_index, steps_models.ActivityWorkoutSteps.name).order_by(
                steps_models.ActivityWorkoutSteps.message_index
            )
        ).all()
        assert [tuple(row) for row in names] == [(0, "Heavy day with Bob"), (1, None)]
        assert restored.counts["activity_workout_steps"] == 2

    def test_the_files_and_media_are_stored_under_the_new_activity_ids(self, db: Session, storage) -> None:
        _, entries = _seed_source(db, storage)
        target = make_user(db)

        restored = support.import_activities(db, target.id, storage, entries)

        for activity in _restored(db, target.id):
            assert retained_file(activity.id, storage) == (".gpx", support.GPX)
            blobs = media_integration.list_media_blobs(activity.id, storage)
            assert [key for key, _ in blobs] == [f"{activity.id}_photo.png"]
        assert restored.counts["activity_files"] == 2
        assert restored.counts["media"] == 2

    def test_identical_archived_files_share_one_attached_row(self, db: Session, storage) -> None:
        _, entries = _seed_source(db, storage)
        target = make_user(db)

        support.import_activities(db, target.id, storage, entries)

        restored = _restored(db, target.id)
        rows = db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.user_id == target.id)).all()
        assert len(rows) == 1
        assert rows[0].state == "attached"
        assert {activity_integration.get_file_ids([a.id], db)[a.id] for a in restored} == {rows[0].id}

    def test_a_file_whose_staged_row_is_released_before_the_attach_is_staged_again_and_attached(
        self, db: Session, storage, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, entries = _seed_source(db, storage)
        target = make_user(db)
        release_staged_row_once(monkeypatch)

        restored = support.import_activities(db, target.id, storage, entries)

        for activity in _restored(db, target.id):
            assert retained_file(activity.id, storage) == (".gpx", support.GPX)
        rows = db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.user_id == target.id)).all()
        assert [row.state for row in rows] == ["attached"]
        assert restored.counts["activity_files"] == 2

    def test_the_files_wait_for_the_deferred_work(self, db: Session, storage) -> None:
        _, entries = _seed_source(db, storage)
        target = make_user(db)

        restored = support.import_activities(db, target.id, storage, entries, run_after_commit=False)

        activity = _restored(db, target.id)[0]
        assert retained_file(activity.id, storage) is None
        assert restored.counts["activity_files"] == 0
        assert restored.after_commit is not None
        restored.after_commit()
        assert retained_file(activity.id, storage) is not None

    def test_a_file_attached_after_the_reprocess_visited_its_activity_has_it_visit_again(
        self, db: Session, storage
    ) -> None:
        _, entries = _seed_source(db, storage)
        target = make_user(db)
        restored = support.import_activities(db, target.id, storage, entries, run_after_commit=False)
        activity = _restored(db, target.id)[0]
        activity_integration.stamp_analysis_version(activity.id, 1, None, db)
        db.commit()

        restored.after_commit()

        db.expire_all()
        assert db.get(activity_models.Activity, activity.id).analysis_version == 0

    def test_a_restore_publishes_no_activity_created_event(self, db: Session, storage, _publish_local_platform) -> None:
        published: list[object] = []
        _publish_local_platform.events.subscribe(activity_events.ACTIVITY_CREATED, published.append)
        user = make_user(db)

        support.import_activities(db, user.id, storage, {"data/activities.json": [_activity_row()]})

        assert len(_restored(db, user.id)) == 1
        assert published == []


class TestRestoreActivities:
    def test_an_activity_as_exported_is_imported_without_the_fields_the_server_derives(
        self, db: Session, storage
    ) -> None:
        user = make_user(db)
        stranger = make_user(db)
        exported = profile_utils.model_to_dict(
            activity_schema.ActivityRead(
                id=_ARCHIVED_ACTIVITY,
                user_id=stranger.id,
                version=7,
                distance=1000,
                name="Morning Run",
                activity_type=1,
                start_time="2024-01-01T08:00:00",
                end_time="2024-01-01T09:00:00",
                total_elapsed_time=3600.0,
                total_timer_time=3500.0,
                is_hidden=False,
                **{flag: False for flag in _PRIVACY_FLAGS},
            )
        )

        support.import_activities(db, user.id, storage, {"data/activities.json": [exported]})

        [activity] = _restored(db, user.id)
        assert (activity.user_id, activity.name) == (user.id, "Morning Run")
        assert activity.id != _ARCHIVED_ACTIVITY
        assert activity.version == 1
        assert _restored(db, stranger.id) == []

    def test_the_restored_gears_replace_the_archived_gear_ids_and_one_not_restored_is_dropped(
        self, db: Session, storage
    ) -> None:
        user = make_user(db)
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, user.id, nickname="Treadmill", gear_type="treadmill")
        archived_treadmill = uuid.uuid4()
        row = _activity_row(
            activity_type=40, gear_ids=[str(_ARCHIVED_GEAR), str(archived_treadmill), str(uuid.uuid4())]
        )

        support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [row]},
            ids={"gears": {_ARCHIVED_GEAR: shoes.id, archived_treadmill: treadmill.id}},
        )

        [activity] = _restored(db, user.id)
        assert activity.gear_ids == sorted([shoes.id, treadmill.id])

    def test_a_restored_gear_the_activity_type_does_not_take_is_dropped(self, db: Session, storage) -> None:
        user = make_user(db)
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        bike = make_gear(db, user.id, nickname="Bike", gear_type="bike")
        archived_bike = uuid.uuid4()

        support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [_activity_row(gear_ids=[str(archived_bike), str(_ARCHIVED_GEAR)])]},
            ids={"gears": {_ARCHIVED_GEAR: shoes.id, archived_bike: bike.id}},
        )

        [activity] = _restored(db, user.id)
        assert activity.gear_ids == [shoes.id]

    @pytest.mark.parametrize(
        ("archived", "restored"),
        [("Mars/Olympus_Mons", None), ("Europe/Lisbon", "Europe/Lisbon"), ("US/Pacific", "America/Los_Angeles")],
    )
    def test_a_timezone_nobody_knows_is_left_out_and_the_activity_kept(
        self, db: Session, storage, archived, restored
    ) -> None:
        user = make_user(db)

        support.import_activities(db, user.id, storage, {"data/activities.json": [_activity_row(timezone=archived)]})

        [activity] = _restored(db, user.id)
        assert activity.timezone == restored

    def test_a_gear_that_was_not_restored_leaves_the_activity_without_gear(self, db: Session, storage) -> None:
        user = make_user(db)

        support.import_activities(
            db, user.id, storage, {"data/activities.json": [_activity_row(gear_ids=[str(_ARCHIVED_GEAR)])]}
        )

        [activity] = _restored(db, user.id)
        assert activity.gear_ids == []

    def test_an_activity_with_an_integer_id_is_restored_but_gets_no_components(self, db: Session, storage) -> None:
        user = make_user(db)
        restored = support.import_activities(
            db,
            user.id,
            storage,
            {
                "data/activities.json": [_activity_row(id=1)],
                "data/activity_laps.json": [{"activity_id": 1, "start_time": "2024-01-01T08:00:00"}],
            },
        )

        assert len(_restored(db, user.id)) == 1
        assert restored.counts["activities"] == 1
        assert restored.counts["activity_laps"] == 0

    def test_an_activity_without_an_id_is_restored_but_gets_no_components(self, db: Session, storage) -> None:
        user = make_user(db)
        row = _activity_row()
        del row["id"]

        restored = support.import_activities(db, user.id, storage, {"data/activities.json": [row]})

        assert len(_restored(db, user.id)) == 1
        assert restored.counts["activities"] == 1
        assert restored.after_commit is None

    def test_an_archive_over_the_activity_limit_stages_nothing(self, db: Session, storage) -> None:
        user = make_user(db)
        rows = [_activity_row(), _activity_row(id=str(_UNKNOWN_ACTIVITY))]

        with pytest.raises(profile_exceptions.ActivityLimitError):
            support.import_activities(db, user.id, storage, {"data/activities.json": rows}, max_activities=1)

        assert _restored(db, user.id) == []

    def test_activities_are_restored_batch_by_batch(self, db: Session, storage) -> None:
        user = make_user(db)
        rows = [_activity_row(id=str(uuid.UUID(int=index + 1)), name=f"Run {index}") for index in range(5)]

        restored = support.import_activities(db, user.id, storage, {"data/activities.json": rows}, batch_size=2)

        assert sorted(activity.name for activity in _restored(db, user.id)) == [f"Run {index}" for index in range(5)]
        assert restored.counts["activities"] == 5

    def test_the_time_limit_stops_the_restore_before_the_first_activity(self, db: Session, storage) -> None:
        user = make_user(db)

        def out_of_time() -> None:
            raise profile_exceptions.ImportTimeoutError("out of time")

        with pytest.raises(profile_exceptions.ImportTimeoutError):
            support.import_activities(
                db, user.id, storage, {"data/activities.json": [_activity_row()]}, check_timeout=out_of_time
            )

        assert _restored(db, user.id) == []

    def test_a_memory_limit_hit_while_restoring_stops_the_import(self, db: Session, storage) -> None:
        user = make_user(db)

        def too_much(_operation: str) -> None:
            raise profile_exceptions.MemoryAllocationError("memory limit exceeded")

        with pytest.raises(profile_exceptions.MemoryAllocationError):
            support.import_activities(
                db, user.id, storage, {"data/activities.json": [_activity_row()]}, check_memory=too_much
            )


class TestComponents:
    def test_only_the_components_of_a_restored_activity_are_restored(self, db: Session, storage) -> None:
        user = make_user(db)
        record = {"activity_id": str(_ARCHIVED_ACTIVITY), "start_time": "2024-01-01T08:00:00"}
        stray = {"activity_id": str(_UNKNOWN_ACTIVITY), "start_time": "2024-01-01T08:00:00"}

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [_activity_row()], "data/activity_laps.json": [record, stray]},
        )

        [activity] = _restored(db, user.id)
        laps = db.scalars(select(laps_models.ActivityLaps).where(laps_models.ActivityLaps.activity_id == activity.id))
        assert len(laps.all()) == 1
        assert restored.counts["activity_laps"] == 1

    def test_split_parts_are_restored_in_name_order(self, db: Session, storage) -> None:
        user = make_user(db)
        archived = _ARCHIVED_ACTIVITY
        laps = [{"activity_id": str(archived), "start_time": f"2024-01-01T08:0{index}:00"} for index in range(3)]

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {
                "data/activities.json": [_activity_row()],
                "data/activity_laps_001.json": [laps[1]],
                "data/activity_laps_000.json": [laps[0]],
                "data/activity_laps_002.json": [laps[2]],
                "data/activity_laps.json": [laps[0]],
            },
        )

        assert restored.counts["activity_laps"] == 3

    def test_a_part_that_is_not_json_is_skipped_and_the_other_parts_are_restored(self, db: Session, storage) -> None:
        user = make_user(db)
        lap = {"activity_id": str(_ARCHIVED_ACTIVITY), "start_time": "2024-01-01T08:00:00"}

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {
                "data/activities.json": [_activity_row()],
                "data/activity_laps_000.json": b"not-valid-json",
                "data/activity_laps_001.json": [lap],
            },
        )

        assert restored.counts["activity_laps"] == 1
        assert restored.counts["activities"] == 1

    def test_a_part_larger_than_the_json_limit_fails_the_restore_instead_of_dropping_records(
        self, db: Session, storage
    ) -> None:
        user = make_user(db)
        lap = {"activity_id": str(_ARCHIVED_ACTIVITY), "start_time": "2024-01-01T08:00:00"}

        with pytest.raises(profile_exceptions.FileSizeError):
            support.import_activities(
                db,
                user.id,
                storage,
                {
                    "data/activities.json": [_activity_row()],
                    "data/activity_laps_000.json": [lap] * 200,
                    "data/activity_laps_001.json": [lap],
                },
                max_json_bytes=1000,
            )

    def test_every_entry_is_read_once_however_many_activity_batches_there_are(self, db: Session, storage) -> None:
        """Each read counts against the archive-wide cap, so a cap that fits one reading of the archive is enough."""
        user = make_user(db)
        ids = [uuid.UUID(int=index + 1) for index in range(4)]
        entries: dict[str, Any] = {
            "data/activities.json": [_activity_row(id=str(archived), name=f"Run {archived.int}") for archived in ids],
            **{
                f"data/activity_laps_{part:03d}.json": [
                    {"activity_id": str(archived), "start_time": "2024-01-01T08:00:00"} for archived in ids[part::2]
                ]
                for part in range(2)
            },
        }

        restored = support.import_activities(
            db,
            user.id,
            storage,
            entries,
            batch_size=1,
            max_uncompressed_bytes=sum(len(json.dumps(content)) for content in entries.values()),
        )

        assert restored.counts["activities"] == 4
        assert restored.counts["activity_laps"] == 4

    def test_a_part_that_is_not_a_list_is_skipped(self, db: Session, storage) -> None:
        user = make_user(db)
        lap = {"activity_id": str(_ARCHIVED_ACTIVITY), "start_time": "2024-01-01T08:00:00"}

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {
                "data/activities.json": [_activity_row()],
                "data/activity_laps_000.json": {"not": "a list"},
                "data/activity_laps_001.json": [lap],
            },
        )

        assert restored.counts["activity_laps"] == 1

    def test_a_media_record_whose_key_leaves_the_media_area_is_not_restored(self, db: Session, storage) -> None:
        """The archive is untrusted: such a value would address a blob outside the flat media area."""
        user = make_user(db)
        records = [
            {"activity_id": str(_ARCHIVED_ACTIVITY), "media_path": f"{_ARCHIVED_ACTIVITY}_ok.jpg", "media_type": 1},
            {
                "activity_id": str(_ARCHIVED_ACTIVITY),
                "media_path": f"../../etc/{_ARCHIVED_ACTIVITY}_passwd.jpg",
                "media_type": 1,
            },
            {"activity_id": str(_ARCHIVED_ACTIVITY), "media_path": "nounderscore.jpg", "media_type": 1},
        ]

        restored = support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [_activity_row()], "data/activity_media.json": records},
        )

        assert restored.counts["activity_media"] == 1
        [activity] = _restored(db, user.id)
        stored = db.scalars(
            select(media_models.ActivityMedia.media_path).where(media_models.ActivityMedia.activity_id == activity.id)
        ).all()
        assert stored == [f"{activity.id}_ok.jpg"]


class TestRestoredFiles:
    def _import_file(self, db: Session, storage, name: str, data: bytes, **kwargs: Any) -> tuple[Any, uuid.UUID]:
        user = make_user(db)
        restored = support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [_activity_row()], name: data},
            **kwargs,
        )
        [activity] = _restored(db, user.id)
        return restored, activity.id

    @pytest.mark.parametrize("extension", [".gpx"])
    def test_a_valid_file_is_stored_under_the_new_id(self, db: Session, storage, extension: str) -> None:
        restored, activity_id = self._import_file(
            db, storage, f"activity_files/{_ARCHIVED_ACTIVITY}{extension}", support.GPX
        )

        assert retained_file(activity_id, storage) == (extension, support.GPX)
        assert restored.counts["activity_files"] == 1

    def test_no_file_is_stored_when_the_server_keeps_none(self, db: Session, storage) -> None:
        edit_server_settings(db, activity_file_retention="none")
        db.commit()

        restored, activity_id = self._import_file(db, storage, f"activity_files/{_ARCHIVED_ACTIVITY}.gpx", support.GPX)

        assert retained_file(activity_id, storage) is None
        assert restored.counts["activity_files"] == 0
        assert db.scalars(select(file_models.ActivityFile)).all() == []

    def test_an_invalid_file_is_dropped(self, db: Session, storage) -> None:
        restored, activity_id = self._import_file(
            db, storage, f"activity_files/{_ARCHIVED_ACTIVITY}.gpx", b"this is not an activity file"
        )

        assert retained_file(activity_id, storage) is None
        assert restored.counts["activity_files"] == 0

    @pytest.mark.parametrize(
        "name",
        [
            f"activity_files/{_UNKNOWN_ACTIVITY}.gpx",
            "activity_files/1.gpx",
            "activity_files/notes.gpx",
            f"activity_files/{_ARCHIVED_ACTIVITY}.txt",
        ],
    )
    def test_a_file_that_names_no_restored_activity_is_skipped(self, db: Session, storage, name: str) -> None:
        restored, activity_id = self._import_file(db, storage, name, support.GPX)

        assert retained_file(activity_id, storage) is None
        assert restored.counts["activity_files"] == 0

    def _import_media(
        self, db: Session, storage, photos: dict[str, bytes], *, recorded: list[str] | None = None, **limits: Any
    ) -> tuple[Any, uuid.UUID, uuid.UUID]:
        """Import an activity with photo files and the media records that name them, all of them unless told which."""
        user = make_user(db, **limits)
        records = [
            {
                "activity_id": str(_ARCHIVED_ACTIVITY),
                "media_path": f"{_ARCHIVED_ACTIVITY}_{name}",
                "media_type": "photo",
                "size_bytes": 1,
            }
            for name in (photos if recorded is None else recorded)
        ]
        restored = support.import_activities(
            db,
            user.id,
            storage,
            {
                "data/activities.json": [_activity_row()],
                "data/activity_media.json": records,
                **{f"activity_media/{_ARCHIVED_ACTIVITY}_{name}": data for name, data in photos.items()},
            },
        )
        [activity] = _restored(db, user.id)
        return restored, activity.id, user.id

    def test_a_valid_image_is_stored_under_the_new_id_and_counts_with_its_own_size(self, db: Session, storage) -> None:
        restored, activity_id, user_id = self._import_media(db, storage, {"photo.png": support.png()})

        assert media_integration.list_media_blobs(activity_id, storage) == [(f"{activity_id}_photo.png", support.png())]
        assert restored.counts["media"] == 1
        assert media_integration.get_used_bytes(user_id, db) == len(support.png())

    def test_an_image_no_media_record_names_is_not_stored(self, db: Session, storage) -> None:
        restored, activity_id, _ = self._import_media(db, storage, {"photo.png": support.png()}, recorded=[])

        assert media_integration.list_media_blobs(activity_id, storage) == []
        assert restored.counts["media"] == 0

    def test_the_images_past_the_accounts_quota_are_left_out_with_their_records_in_name_order(
        self, db: Session, storage
    ) -> None:
        photos = {"c.png": support.png(3), "a.png": support.png(1), "b.png": support.png(2)}
        quota = len(support.png(1)) + 1

        restored, activity_id, _ = self._import_media(db, storage, photos, media_quota_bytes=quota)

        kept = [f"{activity_id}_a.png", f"{activity_id}_b.png"]
        assert sorted(key for key, _ in media_integration.list_media_blobs(activity_id, storage)) == kept
        assert sorted(db.scalars(select(media_models.ActivityMedia.media_path))) == kept
        assert (restored.counts["media"], restored.counts["activity_media"]) == (2, 2)

    def test_an_invalid_image_is_never_stored(self, db: Session, storage) -> None:
        restored, activity_id = self._import_file(
            db, storage, f"activity_media/{_ARCHIVED_ACTIVITY}_bad.png", b"not an image"
        )

        assert media_integration.list_media_blobs(activity_id, storage) == []
        assert restored.counts["media"] == 0

    @pytest.mark.parametrize(
        "name",
        [
            f"activity_media/{_UNKNOWN_ACTIVITY}_photo.png",
            "activity_media/abc_photo.png",
            "activity_media/nounderscore.png",
            f"activity_media/{_ARCHIVED_ACTIVITY}_photo.gif",
        ],
    )
    def test_a_media_file_that_cannot_be_matched_is_skipped(self, db: Session, storage, name: str) -> None:
        restored, activity_id = self._import_file(db, storage, name, support.png())

        assert media_integration.list_media_blobs(activity_id, storage) == []
        assert restored.counts["media"] == 0

    def test_the_memory_check_runs_for_the_files_and_the_media(self, db: Session, storage) -> None:
        user = make_user(db)
        operations: list[str] = []

        support.import_activities(
            db,
            user.id,
            storage,
            {"data/activities.json": [], f"activity_files/{_ARCHIVED_ACTIVITY}.gpx": support.GPX},
            check_memory=operations.append,
        )

        assert {"activity files import", "activity media import"} <= set(operations)
