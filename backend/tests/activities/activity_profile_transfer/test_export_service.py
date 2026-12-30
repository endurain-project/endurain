"""The activities' section of the profile export, on the real database and the platform's storage."""

from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_workout_steps.contracts as steps_contracts
import modules.activities.activity_workout_steps.crud as steps_crud
import modules.users.users_profile.constants as users_profile_constants
import modules.users.users_profile.exceptions as profile_exceptions
import modules.users.users_profile.utils as profile_utils
from tests._factories.activities import (
    make_activity,
    make_activity_at,
    make_activity_children,
    make_activity_media,
    store_media_file,
)
from tests._factories.ingestion import retain_file
from tests._factories.users import make_user
from tests.activities.activity_profile_transfer import support


@pytest.fixture
def storage(_publish_local_platform) -> platform_providers.StorageProvider:
    return _publish_local_platform.storage


class TestWhatTheArchiveHolds:
    def test_a_user_without_activities_gets_empty_entries_and_every_count_at_zero(self, db: Session, storage) -> None:
        user = make_user(db)

        exported = support.export_activities(db, user.id, storage)

        assert exported.after_commit is None
        assert exported.json("data/activities.json") == []
        assert set(exported.counts) >= support.COUNT_KEYS
        assert all(exported.counts[key] == 0 for key in support.COUNT_KEYS)

    def test_only_the_users_own_activities_are_exported_across_pages(self, db: Session, storage) -> None:
        owner = make_user(db)
        stranger = make_user(db)
        mine = [make_activity(db, owner.id, name=f"Run {index}") for index in range(3)]
        make_activity(db, stranger.id, name="Not mine")

        exported = support.export_activities(db, owner.id, storage, batch_size=2)

        listed = exported.json("data/activities.json")
        assert sorted(row["name"] for row in listed) == ["Run 0", "Run 1", "Run 2"]
        assert {row["id"] for row in listed} == {str(activity.id) for activity in mine}
        assert exported.counts["activities"] == 3

    def test_activities_deleted_and_added_while_it_runs_do_not_shift_the_others(self, db: Session, storage) -> None:
        # Regression: the pages were counted from the newest activity, so a change to the list between two of them
        # left an activity out or listed one twice.
        owner = make_user(db)
        first_day = datetime(2026, 7, 1, 9, tzinfo=UTC)
        kept = [make_activity_at(db, owner.id, first_day + timedelta(days=day)) for day in range(6)]
        deleted = make_activity_at(db, owner.id, first_day + timedelta(days=10))
        pages = 0

        def change_the_list(step: str) -> None:
            nonlocal pages
            if not step.startswith("activity batch"):
                return
            pages += 1
            if pages == 1:
                db.execute(sa.delete(activity_models.Activity).where(activity_models.Activity.id == deleted.id))
            if pages == 2:
                for day in (20, 21, 22):
                    make_activity_at(db, owner.id, first_day + timedelta(days=day))

        exported = support.export_activities(db, owner.id, storage, batch_size=2, check_memory=change_the_list)

        listed = [row["id"] for row in exported.json("data/activities.json")]
        assert pages > 2
        assert len(listed) == len(set(listed))
        assert {str(activity.id) for activity in kept} <= set(listed)

    def test_the_components_of_other_users_activities_are_left_out(self, db: Session, storage) -> None:
        owner = make_user(db)
        stranger = make_user(db)
        make_activity_children(db, make_activity(db, owner.id))
        make_activity_children(db, make_activity(db, stranger.id))

        exported = support.export_activities(db, owner.id, storage)

        assert len(exported.json("data/activity_laps_000.json")) == 1
        assert len(exported.json("data/activity_sets_000.json")) == 1
        assert len(exported.json("data/activity_samples_000.json")) == 1
        assert "data/activity_streams.json" not in exported.names
        assert len(exported.json("data/activity_workout_steps.json")) == 1
        assert exported.counts["activity_laps"] == 1
        assert exported.counts["activity_workout_steps"] == 1

    def test_a_workout_step_is_exported_with_its_name(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        steps_crud.create_activity_workout_steps(
            [steps_contracts.ActivityWorkoutStepsCreate(message_index=0, name="Heavy day with Bob")], activity.id, db
        )

        exported = support.export_activities(db, owner.id, storage)

        assert [row["name"] for row in exported.json("data/activity_workout_steps.json")] == ["Heavy day with Bob"]

    def test_a_large_component_is_written_in_numbered_parts_and_a_small_one_stays_whole(
        self, db: Session, storage
    ) -> None:
        owner = make_user(db)
        for _ in range(3):
            make_activity_children(db, make_activity(db, owner.id))

        exported = support.export_activities(db, owner.id, storage, batch_size=2)

        assert [name for name in exported.names if name.startswith("data/activity_laps")] == [
            "data/activity_laps_000.json"
        ]
        assert len(exported.json("data/activity_laps_000.json")) == 3
        assert exported.counts["activity_laps"] == 3
        assert len(exported.json("data/activity_workout_steps.json")) == 3

    def test_the_record_that_fills_a_part_closes_it(self, db: Session, storage, monkeypatch) -> None:
        owner = make_user(db)
        for _ in range(3):
            make_activity_children(db, make_activity(db, owner.id))
        monkeypatch.setattr(users_profile_constants, "ARCHIVE_PART_TARGET_BYTES", 1)

        exported = support.export_activities(db, owner.id, storage)

        parts = [name for name in exported.names if name.startswith("data/activity_laps")]
        assert parts == ["data/activity_laps_000.json", "data/activity_laps_001.json", "data/activity_laps_002.json"]
        assert all(len(exported.json(part)) == 1 for part in parts)
        assert exported.counts["activity_laps"] == 3

    def test_a_large_component_is_read_one_activity_at_a_time(self, db: Session, storage) -> None:
        owner = make_user(db)
        for _ in range(3):
            make_activity_children(db, make_activity(db, owner.id))
        operations: list[str] = []

        support.export_activities(db, owner.id, storage, batch_size=10, check_memory=operations.append)

        assert [operation for operation in operations if operation.startswith("activity_laps ")] == [
            "activity_laps activity 1",
            "activity_laps activity 2",
            "activity_laps activity 3",
        ]

    def test_a_component_nobody_has_still_gets_an_empty_entry(self, db: Session, storage) -> None:
        owner = make_user(db)
        make_activity(db, owner.id)

        exported = support.export_activities(db, owner.id, storage)

        assert exported.json("data/activity_laps.json") == []
        assert exported.json("data/activity_workout_steps.json") == []
        assert exported.counts["activity_laps"] == 0


class TestFilesAndMedia:
    def test_the_files_and_media_are_written_after_the_rows_are_committed(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        retain_file(owner.id, activity.id, support.GPX, storage, extension=".gpx")
        store_media_file(storage, activity.id, "photo.png", support.png())

        before = support.export_activities(db, owner.id, storage, run_after_commit=False)
        assert before.after_commit is not None
        assert not [name for name in before.names if name.startswith(("activity_files/", "activity_media/"))]

        exported = support.export_activities(db, owner.id, storage)

        assert exported.entries[f"activity_files/{activity.id}.gpx"] == support.GPX
        assert exported.entries[f"activity_media/{activity.id}_photo.png"] == support.png()
        assert exported.counts["activity_files"] == 1
        assert exported.counts["media"] == 1

    def test_no_transaction_stays_open_while_the_files_and_media_are_read(self, db: Session, storage) -> None:
        owner = make_user(db)
        for _ in range(3):
            activity = make_activity(db, owner.id)
            retain_file(owner.id, activity.id, support.GPX, storage, extension=".gpx")
            store_media_file(storage, activity.id, "photo.png", support.png())
        open_during_io: list[str] = []

        class Watching(support.UnavailableStorage):
            def get(self, area: str, key: str) -> bytes | None:
                if db.in_transaction():
                    open_during_io.append(key)
                return super().get(area, key)

        exported = support.export_activities(db, owner.id, Watching(storage), batch_size=2)

        assert exported.counts["activity_files"] == 3
        assert exported.counts["media"] == 3
        assert open_during_io == []

    def test_an_activity_without_a_file_or_media_adds_nothing(self, db: Session, storage) -> None:
        owner = make_user(db)
        make_activity(db, owner.id)

        exported = support.export_activities(db, owner.id, storage)

        assert exported.counts["activity_files"] == 0
        assert exported.counts["media"] == 0
        assert not [name for name in exported.names if name.startswith(("activity_files/", "activity_media/"))]

    def test_only_the_users_own_files_and_media_are_exported(self, db: Session, storage) -> None:
        owner = make_user(db)
        stranger = make_user(db)
        theirs = make_activity(db, stranger.id)
        retain_file(stranger.id, theirs.id, support.GPX, storage, extension=".gpx")
        store_media_file(storage, theirs.id, "photo.png", support.png())
        make_activity(db, owner.id)

        exported = support.export_activities(db, owner.id, storage)

        assert not [name for name in exported.names if name.startswith(("activity_files/", "activity_media/"))]

    def test_activities_sharing_one_file_row_each_get_an_entry(self, db: Session, storage) -> None:
        owner = make_user(db)
        first = make_activity(db, owner.id)
        second = make_activity(db, owner.id)
        shared = retain_file(owner.id, first.id, support.GPX, storage, extension=".gpx")
        activity_integration.set_file_id(second.id, shared, db)

        exported = support.export_activities(db, owner.id, storage)

        assert exported.entries[f"activity_files/{first.id}.gpx"] == support.GPX
        assert exported.entries[f"activity_files/{second.id}.gpx"] == support.GPX
        assert exported.counts["activity_files"] == 2

    def test_a_storage_outage_while_reading_a_file_fails_the_export_so_it_is_retried(
        self, db: Session, storage
    ) -> None:
        owner = make_user(db)
        broken = make_activity(db, owner.id)
        broken_file = retain_file(owner.id, broken.id, b"broken", storage, extension=".gpx")
        flaky = support.UnavailableStorage(storage, unreadable=(str(broken_file),))

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            support.export_activities(db, owner.id, flaky)

    def test_an_unexpected_storage_error_fails_the_export(self, db: Session, storage) -> None:
        owner = make_user(db)
        make_activity(db, owner.id)

        with pytest.raises(RuntimeError, match="bug"):
            support.export_activities(db, owner.id, support.UnavailableStorage(storage, broken=RuntimeError("bug")))

    def test_a_media_listing_that_fails_skips_only_that_activitys_media(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        retain_file(owner.id, activity.id, support.GPX, storage, extension=".gpx")
        store_media_file(storage, activity.id, "photo.png", support.png())

        exported = support.export_activities(db, owner.id, support.UnavailableStorage(storage, unlistable=True))

        assert exported.counts["media"] == 0
        assert exported.counts["activity_files"] == 1

    def test_a_media_blob_that_cannot_be_read_is_skipped_and_the_others_are_exported(
        self, db: Session, storage
    ) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        store_media_file(storage, activity.id, "bad.png", support.png(10))
        store_media_file(storage, activity.id, "good.png", support.png(20))

        exported = support.export_activities(
            db, owner.id, support.UnavailableStorage(storage, unreadable=(f"{activity.id}_bad",))
        )

        assert [name for name in exported.names if name.startswith("activity_media/")] == [
            f"activity_media/{activity.id}_good.png"
        ]
        assert exported.counts["media"] == 1

    def test_a_full_archive_fails_the_export_instead_of_ending_partial(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        retain_file(owner.id, activity.id, support.GPX, storage, extension=".gpx")

        class FullDisk(profile_utils.ZipArchiveWriter):
            def write_bytes(self, path: str, data: bytes) -> None:
                raise OSError("no space left")

        with pytest.raises(OSError, match="no space left"):
            support.export_activities(db, owner.id, storage, writer_type=FullDisk)

    def test_a_full_archive_fails_the_export_when_it_writes_media(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        store_media_file(storage, activity.id, "photo.png", support.png())

        class FullDisk(profile_utils.ZipArchiveWriter):
            def write_bytes(self, path: str, data: bytes) -> None:
                raise OSError("no space left")

        with pytest.raises(OSError, match="no space left"):
            support.export_activities(db, owner.id, storage, writer_type=FullDisk)

    def test_the_time_limit_is_enforced_between_the_files_and_the_media(self, db: Session, storage) -> None:
        owner = make_user(db)
        activity = make_activity(db, owner.id)
        retain_file(owner.id, activity.id, support.GPX, storage, extension=".gpx")
        store_media_file(storage, activity.id, "photo.png", support.png())
        make_activity_media(db, activity, f"{activity.id}_photo.png")

        def out_of_time() -> None:
            raise profile_exceptions.ExportTimeoutError("out of time")

        with pytest.raises(profile_exceptions.ExportTimeoutError):
            support.export_activities(db, owner.id, storage, check_timeout=out_of_time)


class TestLimits:
    def test_a_memory_limit_hit_while_reading_stops_the_export(self, db: Session, storage) -> None:
        owner = make_user(db)
        make_activity(db, owner.id)

        def too_much(_operation: str) -> None:
            raise profile_exceptions.MemoryAllocationError("memory limit exceeded")

        with pytest.raises(profile_exceptions.MemoryAllocationError):
            support.export_activities(db, owner.id, storage, check_memory=too_much)

    def test_a_memory_limit_hit_with_no_activities_stops_the_export_before_anything_is_written(
        self, db: Session, storage
    ) -> None:
        owner = make_user(db)
        operations: list[str] = []

        def too_much(operation: str) -> None:
            operations.append(operation)
            raise profile_exceptions.MemoryAllocationError("memory limit exceeded")

        with pytest.raises(profile_exceptions.MemoryAllocationError):
            support.export_activities(db, owner.id, storage, check_memory=too_much)

        assert len(operations) == 1
