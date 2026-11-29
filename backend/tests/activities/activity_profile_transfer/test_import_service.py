"""Tests for the activities' section of the profile data import."""

import dataclasses
import json
import uuid
import weakref
import zipfile
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session
from tests._helpers.auth import MOCK_USER_ID, OTHER_USER_ID

import core.exceptions as core_exceptions
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_profile_transfer.import_service as import_service
import modules.users.users_profile.contracts as users_profile_contracts
import modules.users.users_profile.utils as profile_utils
from modules.users.users_profile.exceptions import (
    ActivityLimitError,
    FileSizeError,
    MemoryAllocationError,
)


def _zip(files: dict[str, object]) -> zipfile.ZipFile:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, bytes) else json.dumps(data))
    return zipfile.ZipFile(BytesIO(buf.getvalue()))


_OLD_GEAR = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d01")
_NEW_GEAR = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d02")
_OLD_ACT = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d03")
_OTHER_ACT = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d04")
_UNKNOWN_ACT = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d05")
_NEW_ACT = uuid.UUID("6a0c1f52-8d3e-4b71-9e25-0f4a7c3b1d06")


def _ctx(
    files: dict[str, object] | None = None,
    *,
    ids=None,
    max_activities: int = 10000,
    batch_size: int = 125,
    storage=None,
    check_memory=None,
    check_timeout=None,
):
    archive = profile_utils.ZipArchiveReader(
        _zip(files or {}),
        max_json_bytes=128 * 1024 * 1024,
        max_uncompressed_bytes=1024 * 1024 * 1024,
        max_memory_mb=1024,
        enable_memory_monitoring=False,
    )

    def check_activity_count(count: int) -> None:
        if count > max_activities:
            raise ActivityLimitError(f"Too many activities ({count})")

    return users_profile_contracts.ProfileImportContext(
        user_id=MOCK_USER_ID,
        db=MagicMock(spec=Session),
        storage=storage or MagicMock(),
        archive=archive,
        counts={},
        ids=ids if ids is not None else {},
        batch_size=batch_size,
        check_memory=check_memory or MagicMock(),
        check_timeout=check_timeout or MagicMock(),
        check_activity_count=check_activity_count,
    )


_ACTIVITY = {
    "id": str(_OLD_ACT),
    "distance": 1000,
    "name": "Morning Run",
    "activity_type": 1,
    "start_time": "2024-01-01T08:00:00",
    "end_time": "2024-01-01T09:00:00",
}


def _no_contributors():
    registry = import_service.activities_contributor_registry
    return (
        patch.object(registry, "profile_activity_contributors", return_value=()),
        patch.object(registry, "profile_global_contributors", return_value=()),
    )


class TestRestoreProfile:
    def test_an_empty_archive_restores_nothing_and_reports_zero_counts(self) -> None:
        import module_registry

        module_registry.configure_activity_contributors()
        ctx = _ctx({"data/activities.json": []})

        assert import_service.restore_profile(ctx) is None

        registry = import_service.activities_contributor_registry
        expected = {"activities", "activity_files", "media"}
        expected |= {c.count_key for c in registry.profile_activity_contributors()}
        expected |= {c.count_key for c in registry.profile_global_contributors()}
        assert expected <= set(ctx.counts)
        assert all(ctx.counts[key] == 0 for key in expected)

    def test_there_is_no_after_commit_work_without_activity_files_or_media(self) -> None:
        ctx = _ctx({"data/activities.json": [], "user_images/1.png": b"x"})
        activity_patch, global_patch = _no_contributors()
        with activity_patch, global_patch:
            assert import_service.restore_profile(ctx) is None

    @pytest.mark.parametrize("name", [f"activity_files/{_OLD_ACT}.gpx", f"activity_media/{_OLD_ACT}_a.png"])
    def test_files_or_media_in_the_archive_return_the_after_commit_work(self, name) -> None:
        ctx = _ctx({"data/activities.json": [], name: b"x"})
        activity_patch, global_patch = _no_contributors()
        with (
            activity_patch,
            global_patch,
            patch.object(import_service, "_restore_activity_files") as files,
            patch.object(import_service, "_restore_activity_media") as media,
        ):
            restore_files = import_service.restore_profile(ctx)
            assert restore_files is not None
            files.assert_not_called()
            restore_files()

        files.assert_called_once_with(ctx, {})
        media.assert_called_once_with(ctx, {})

    def test_the_after_commit_work_holds_the_restored_activity_ids(self) -> None:
        ctx = _ctx({"data/activities.json": [_ACTIVITY], f"activity_files/{_OLD_ACT}.gpx": b"x"})
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored),
            patch.object(import_service, "_restore_activity_files") as files,
            patch.object(import_service, "_restore_activity_media"),
        ):
            restore_files = import_service.restore_profile(ctx)
            assert restore_files is not None
            restore_files()

        files.assert_called_once_with(ctx, {_OLD_ACT: _NEW_ACT})
        assert ctx.ids == {}

    def test_the_gear_ids_published_by_the_gear_section_are_read(self) -> None:
        ctx = _ctx({"data/activities.json": []}, ids={"gears": {_OLD_GEAR: _NEW_GEAR}})
        activity_patch, global_patch = _no_contributors()
        with (
            activity_patch,
            global_patch,
            patch.object(import_service, "_restore_activities", return_value={}) as restore,
        ):
            import_service.restore_profile(ctx)

        restore.assert_called_once_with(ctx, {_OLD_GEAR: _NEW_GEAR})


class TestRestoreActivities:
    def test_an_archive_without_activities_gives_an_empty_mapping(self) -> None:
        assert import_service._restore_activities(_ctx({"data/activities.json": []}), {}) == {}

    def test_the_activity_limit_is_checked_by_the_context(self) -> None:
        ctx = _ctx({"data/activities.json": [{"id": str(_OLD_ACT)}, {"id": str(_OTHER_ACT)}]}, max_activities=1)
        activity_patch, global_patch = _no_contributors()
        with activity_patch, global_patch, pytest.raises(ActivityLimitError):
            import_service._restore_activities(ctx, {})

    def test_a_batch_checks_the_timeout_and_memory_with_the_batch_operation_name(self) -> None:
        check_memory = MagicMock()
        check_timeout = MagicMock()
        ctx = _ctx(
            {"data/activities.json": [_ACTIVITY, {**_ACTIVITY, "id": str(_OTHER_ACT)}]},
            batch_size=1,
            check_memory=check_memory,
            check_timeout=check_timeout,
        )
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored),
        ):
            import_service._restore_activities(ctx, {})

        assert check_timeout.call_count == 2
        assert [call.args[0] for call in check_memory.call_args_list] == ["activities batch 1", "activities batch 2"]

    def test_a_single_batch_maps_gears_and_activity_ids(self) -> None:
        ctx = _ctx(
            {
                "data/activities.json": [
                    {
                        "id": str(_OLD_ACT),
                        "gear_id": str(_OLD_GEAR),
                        "distance": 1000,
                        "name": "Morning Run",
                        "activity_type": 1,
                        "start_time": "2024-01-01T08:00:00",
                        "end_time": "2024-01-01T09:00:00",
                    }
                ],
                "data/activity_laps_000.json": [{"activity_id": str(_OLD_ACT), "lap_index": 1}],
            }
        )
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored) as restore,
        ):
            mapping = import_service._restore_activities(ctx, {_OLD_GEAR: _NEW_GEAR})

        assert mapping == {_OLD_ACT: restored}
        assert ctx.counts["activities"] == 1
        assert restore.call_args.args[0].gear_id == _NEW_GEAR
        # The restore functions only stage; the import commits once at the end.
        ctx.db.commit.assert_not_called()

    def test_an_activity_as_exported_is_imported(self) -> None:
        """An archive's activity is the full read shape, with its version and the URLs and media the server derives."""
        exported = profile_utils.model_to_dict(
            activity_schema.ActivityRead(
                id=_OLD_ACT,
                user_id=OTHER_USER_ID,
                version=2,
                distance=1000,
                name="Morning Run",
                activity_type=1,
                start_time="2024-01-01T08:00:00",
                end_time="2024-01-01T09:00:00",
            )
        )
        ctx = _ctx({"data/activities.json": [exported]})
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored) as restore,
        ):
            mapping = import_service._restore_activities(ctx, {})

        assert mapping == {_OLD_ACT: restored}
        imported = restore.call_args.args[0]
        assert (imported.user_id, imported.name) == (MOCK_USER_ID, "Morning Run")

    def test_an_activity_with_an_integer_id_is_restored_but_gets_no_components(self) -> None:
        ctx = _ctx({"data/activities.json": [{**_ACTIVITY, "id": 1}]})
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored),
        ):
            mapping = import_service._restore_activities(ctx, {})

        assert mapping == {}
        assert ctx.counts["activities"] == 1

    def test_an_activity_without_an_id_is_restored_but_gets_no_components(self) -> None:
        ctx = _ctx(
            {
                "data/activities.json": [
                    {
                        "distance": 1000,
                        "name": "Test",
                        "activity_type": 1,
                        "gear_id": str(_OLD_GEAR),
                        "start_time": "2024-01-01T08:00:00",
                        "end_time": "2024-01-01T09:00:00",
                    }
                ],
            }
        )
        ctx.counts["activities"] = 0
        activity_patch, global_patch = _no_contributors()
        restored = MagicMock()
        restored.id = _NEW_ACT
        with (
            activity_patch,
            global_patch,
            patch.object(import_service.activity_integration, "restore_activity", return_value=restored),
        ):
            mapping = import_service._restore_activities(ctx, {_OLD_GEAR: _NEW_GEAR})

        assert mapping == {}
        assert ctx.counts["activities"] == 1


def _restored(activity_id: uuid.UUID = _NEW_ACT) -> MagicMock:
    return MagicMock(id=activity_id, user_id=MOCK_USER_ID)


def _contributor(key: str = "laps", *, split: bool = True) -> MagicMock:
    """A contributor that restores every record it is handed."""
    contributor = MagicMock(key=key, archive_path=f"data/activity_{key}.json", count_key=f"activity_{key}", split=split)
    contributor.restore.side_effect = lambda records, *_: len(records)
    return contributor


def _restore_components(ctx, restored, *contributors) -> None:
    for contributor in contributors:
        ctx.counts.setdefault(contributor.count_key, 0)
    with patch.object(
        import_service.activities_contributor_registry, "profile_activity_contributors", return_value=contributors
    ):
        import_service._restore_activity_components(ctx, restored)


def _lap(activity_id: uuid.UUID, index: int) -> dict[str, object]:
    return {"activity_id": str(activity_id), "lap_index": index}


class TestRestoreActivityComponents:
    @pytest.mark.parametrize("key", ["laps", "sets", "streams", "workout_steps"])
    def test_each_activity_gets_its_own_records_and_the_count_is_kept(self, key: str) -> None:
        ctx = _ctx({f"data/activity_{key}.json": [_lap(_OLD_ACT, 1), _lap(_OTHER_ACT, 1), _lap(_OLD_ACT, 2)]})
        contributor = _contributor(key, split=False)
        first, second = _restored(), _restored(uuid.uuid4())

        _restore_components(ctx, {_OLD_ACT: first, _OTHER_ACT: second}, contributor)

        assert [call.args for call in contributor.restore.call_args_list] == [
            ([_lap(_OLD_ACT, 1), _lap(_OLD_ACT, 2)], _OLD_ACT, first, ctx.db),
            ([_lap(_OTHER_ACT, 1)], _OTHER_ACT, second, ctx.db),
        ]
        assert ctx.counts[f"activity_{key}"] == 3
        ctx.db.commit.assert_not_called()

    def test_records_of_an_activity_that_was_not_restored_are_ignored(self) -> None:
        ctx = _ctx({"data/activity_laps_000.json": [_lap(_UNKNOWN_ACT, 1), {"activity_id": 7}, {}]})
        contributor = _contributor()

        _restore_components(ctx, {_OLD_ACT: _restored()}, contributor)

        contributor.restore.assert_not_called()
        assert ctx.counts["activity_laps"] == 0

    def test_an_activity_spread_over_two_parts_gets_every_record_in_part_order(self) -> None:
        ctx = _ctx(
            {
                "data/activity_laps_001.json": [_lap(_OLD_ACT, 2)],
                "data/activity_laps_000.json": [_lap(_OLD_ACT, 1)],
            }
        )
        contributor = _contributor()

        _restore_components(ctx, {_OLD_ACT: _restored()}, contributor)

        assert [call.args[0] for call in contributor.restore.call_args_list] == [
            [_lap(_OLD_ACT, 1)],
            [_lap(_OLD_ACT, 2)],
        ]
        assert ctx.counts["activity_laps"] == 2

    def test_nothing_is_read_when_no_activity_was_restored(self) -> None:
        ctx = _ctx({"data/activity_laps_000.json": [_lap(_OLD_ACT, 1)]})

        with patch.object(profile_utils.ZipArchiveReader, "_read") as read:
            _restore_components(ctx, {}, _contributor())

        read.assert_not_called()

    def test_a_parts_records_are_released_before_the_next_part_is_read(self) -> None:
        class Record(dict):
            """A record that can be weakly referenced."""

        read: list[weakref.ref[Record]] = []
        still_held: list[bool] = []

        def load(_reader, _path):
            still_held.extend(earlier() is not None for earlier in read)
            record = Record(_lap(_OLD_ACT, 1))
            read.append(weakref.ref(record))
            return [record]

        ctx = _ctx({"data/activity_laps_000.json": [], "data/activity_laps_001.json": []})
        # Not a mock, which would keep the records it was called with.
        contributor = SimpleNamespace(
            key="laps",
            archive_path="data/activity_laps.json",
            count_key="activity_laps",
            split=True,
            restore=lambda records, *_: len(records),
        )

        with patch.object(profile_utils.ZipArchiveReader, "load_json_part", load):
            _restore_components(ctx, {_OLD_ACT: _restored()}, contributor)

        assert still_held == [False]
        assert ctx.counts["activity_laps"] == 2

    def test_each_part_is_followed_by_the_time_and_memory_checks(self) -> None:
        checks: list[str] = []
        ctx = _ctx(
            {"data/activity_laps_000.json": [], "data/activity_laps_001.json": []},
            check_memory=checks.append,
            check_timeout=lambda: checks.append("time"),
        )

        _restore_components(ctx, {_OLD_ACT: _restored()}, _contributor())

        assert checks == ["time", "laps part 1", "time", "laps part 2"]

    def test_a_part_that_is_not_json_is_skipped_and_the_others_are_restored(self) -> None:
        ctx = _ctx(
            {"data/activity_laps_000.json": b"not-valid-json", "data/activity_laps_001.json": [_lap(_OLD_ACT, 1)]}
        )

        _restore_components(ctx, {_OLD_ACT: _restored()}, _contributor())

        assert ctx.counts["activity_laps"] == 1

    @pytest.mark.parametrize("error", [FileSizeError("too big"), MemoryAllocationError("oom")])
    def test_a_limit_fails_the_restore_instead_of_dropping_records(self, error: Exception) -> None:
        ctx = _ctx({"data/activity_laps_000.json": [_lap(_OLD_ACT, 1)]})

        with patch.object(profile_utils.ZipArchiveReader, "_read", side_effect=error), pytest.raises(type(error)):
            _restore_components(ctx, {_OLD_ACT: _restored()}, _contributor())

    @staticmethod
    def _media_restore(records):
        import modules.activities.activity_media.integration_service as media_integration

        ctx = _ctx({"data/activity_media.json": records})
        with patch.object(media_integration, "_restore_media_records") as restore_media:
            contributor = media_integration.profile_contributor()
            _restore_components(ctx, {_OLD_ACT: _restored()}, contributor)
        return ctx, restore_media

    def test_media_with_a_valid_key_is_restored(self) -> None:
        records = [{"activity_id": str(_OLD_ACT), "media_path": f"{_OLD_ACT}_photo.jpg", "media_type": 1}]
        ctx, restore_media = self._media_restore(records)

        restore_media.assert_called_once()
        assert records[0]["media_path"] == f"{_OLD_ACT}_photo.jpg"
        assert ctx.counts["activity_media"] == 1

    def test_a_key_carrying_a_path_separator_is_skipped(self) -> None:
        """The archive is untrusted: such a value would address a blob outside the flat media area."""
        ctx, restore_media = self._media_restore(
            [{"activity_id": str(_OLD_ACT), "media_path": f"../../etc/{_OLD_ACT}_passwd.jpg", "media_type": 1}]
        )

        restore_media.assert_not_called()
        assert ctx.counts["activity_media"] == 0

    def test_a_key_without_the_activity_prefix_is_skipped(self) -> None:
        ctx, restore_media = self._media_restore(
            [{"activity_id": str(_OLD_ACT), "media_path": "nounderscore.jpg", "media_type": 1}]
        )

        restore_media.assert_not_called()
        assert ctx.counts["activity_media"] == 0

    def test_only_the_records_of_the_activity_are_restored(self) -> None:
        ctx, _ = self._media_restore(
            [
                {"activity_id": str(_OLD_ACT), "media_path": f"{_OLD_ACT}_a.jpg", "media_type": 1},
                {"activity_id": str(_OLD_ACT), "media_path": f"{_OLD_ACT}_b.jpg", "media_type": 1},
                {"activity_id": str(_OTHER_ACT), "media_path": f"{_OTHER_ACT}_c.jpg", "media_type": 1},
            ]
        )

        assert ctx.counts["activity_media"] == 2


class TestComponentsAcrossActivityBatches:
    def test_every_component_entry_is_read_once_within_a_cap_that_fits_one_reading(self) -> None:
        """Reading a part again for each activity batch would spend the archive-wide cap on repeats."""
        ids = [uuid.uuid4() for _ in range(3)]
        files = {
            "data/activities.json": [{**_ACTIVITY, "id": str(activity_id)} for activity_id in ids],
            "data/activity_laps_000.json": [_lap(ids[0], 1), _lap(ids[1], 1)],
            "data/activity_laps_001.json": [_lap(ids[2], 1)],
        }
        ctx = _ctx(files, batch_size=1)
        archive = profile_utils.ZipArchiveReader(
            _zip(files),
            max_json_bytes=1024 * 1024,
            max_uncompressed_bytes=sum(len(json.dumps(data)) for data in files.values()),
            max_memory_mb=1024,
            enable_memory_monitoring=False,
        )
        ctx = dataclasses.replace(ctx, archive=archive)
        contributor = _contributor()
        ctx.counts.update({"activities": 0, "activity_laps": 0})
        activity_patch, global_patch = _no_contributors()
        with (
            activity_patch,
            global_patch,
            patch.object(
                import_service.activities_contributor_registry,
                "profile_activity_contributors",
                return_value=(contributor,),
            ),
            patch.object(
                import_service.activity_integration, "restore_activity", side_effect=lambda *_: _restored(uuid.uuid4())
            ),
        ):
            import_service.restore_profile(ctx)

        assert ctx.counts["activity_laps"] == 3


class TestRestoreGlobalComponents:
    def test_each_contribution_is_restored_once(self) -> None:
        ctx = _ctx()
        ctx.counts["activity_exercise_titles"] = 0
        contributor = MagicMock(
            key="exercise_titles",
            archive_path="data/activity_exercise_titles.json",
            count_key="activity_exercise_titles",
        )
        contributor.restore.return_value = 2
        records = [{"exercise_name": 1}, {"exercise_name": 2}]
        archive = MagicMock()
        archive.load_json.return_value = records
        ctx = users_profile_contracts.ProfileImportContext(
            user_id=ctx.user_id,
            db=ctx.db,
            storage=ctx.storage,
            archive=archive,
            counts=ctx.counts,
            ids=ctx.ids,
            batch_size=ctx.batch_size,
            check_memory=ctx.check_memory,
            check_timeout=ctx.check_timeout,
            check_activity_count=ctx.check_activity_count,
        )

        with patch.object(
            import_service.activities_contributor_registry, "profile_global_contributors", return_value=(contributor,)
        ):
            import_service._restore_global_components(ctx)

        archive.load_json.assert_called_once_with(contributor.archive_path, check_memory=False)
        contributor.restore.assert_called_once_with(records, ctx.db)
        assert ctx.counts["activity_exercise_titles"] == 2
        # Restore only stages the rows; the whole import commits once, later.
        ctx.db.commit.assert_not_called()


class TestSplitFiles:
    def test_split_files_are_returned_sorted(self) -> None:
        file_list = frozenset(
            {
                "data/activity_laps_000.json",
                "data/activity_laps_001.json",
                "data/activity_laps.json",
                "data/other.json",
            }
        )
        assert import_service._get_split_files_list(file_list, "data/activity_laps") == [
            "data/activity_laps_000.json",
            "data/activity_laps_001.json",
        ]

    def test_falls_back_to_the_single_file(self) -> None:
        file_list = frozenset({"data/activity_laps.json", "data/other.json"})
        assert import_service._get_split_files_list(file_list, "data/activity_laps") == ["data/activity_laps.json"]

    def test_no_files_gives_an_empty_list(self) -> None:
        assert import_service._get_split_files_list(frozenset(), "data/activity_laps") == []


class TestRestoreActivityFiles:
    def test_a_valid_file_is_stored_under_the_new_id(self) -> None:
        ctx = _ctx({f"activity_files/{_OLD_ACT}.gpx": b"<gpx></gpx>"})
        ctx.counts["activity_files"] = 0
        validator = MagicMock()
        validator.config.limits.max_activity_file_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
            patch.object(import_service.activity_file_storage_integration, "store_activity_file") as store,
        ):
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})

        assert ctx.counts["activity_files"] == 1
        store.assert_called_once_with(_NEW_ACT, ".gpx", b"<gpx></gpx>", ctx.storage)

    def test_a_file_named_by_an_integer_id_is_skipped(self) -> None:
        ctx = _ctx({"activity_files/1.gpx": b"<gpx></gpx>"})
        ctx.counts["activity_files"] = 0
        validator = MagicMock()
        validator.config.limits.max_activity_file_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
            patch.object(import_service.activity_file_storage_integration, "store_activity_file") as store,
        ):
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})

        store.assert_not_called()
        assert ctx.counts["activity_files"] == 0

    def test_the_memory_check_keeps_its_operation_name(self) -> None:
        check_memory = MagicMock()
        import_service._restore_activity_files(_ctx(check_memory=check_memory), {})

        check_memory.assert_called_once_with("activity files import")

    def test_a_file_without_a_mapping_is_skipped(self) -> None:
        ctx = _ctx({f"activity_files/{_UNKNOWN_ACT}.gpx": b"<gpx></gpx>"})
        ctx.counts["activity_files"] = 0
        with patch.object(import_service.activity_file_storage_integration, "store_activity_file") as store:
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})

        store.assert_not_called()
        assert ctx.counts["activity_files"] == 0

    def test_an_invalid_file_is_dropped(self) -> None:
        ctx = _ctx({f"activity_files/{_OLD_ACT}.gpx": b"<gpx></gpx>"})
        ctx.counts["activity_files"] = 0
        validator = MagicMock()
        validator.config.limits.max_activity_file_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(
                import_service.file_uploads,
                "validate_bytes_sync",
                side_effect=core_exceptions.InvalidInputError("invalid file"),
            ),
            patch.object(import_service.activity_file_storage_integration, "store_activity_file") as store,
        ):
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})

        store.assert_not_called()
        assert ctx.counts["activity_files"] == 0

    def test_a_file_whose_name_is_not_an_archived_activity_is_skipped(self) -> None:
        ctx = _ctx({"activity_files/notes.gpx": b"data"})
        with (
            patch.object(import_service.activity_file_storage_integration, "store_activity_file") as store,
        ):
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})

        store.assert_not_called()

    def test_a_value_error_from_storing_is_not_swallowed(self) -> None:
        ctx = _ctx({f"activity_files/{_OLD_ACT}.gpx": b"data"})
        with (
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
            patch.object(
                import_service.activity_file_storage_integration,
                "store_activity_file",
                side_effect=ValueError("storage rejected the key"),
            ),
            pytest.raises(ValueError, match="storage rejected"),
        ):
            import_service._restore_activity_files(ctx, {_OLD_ACT: _NEW_ACT})


class TestRestoreActivityMedia:
    def test_a_valid_image_is_stored_under_the_new_id(self) -> None:
        storage = MagicMock()
        ctx = _ctx({f"activity_media/{_OLD_ACT}_photo.jpg": b"image-data"}, storage=storage)
        ctx.counts["media"] = 0
        validator = MagicMock()
        validator.config.limits.max_image_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
        ):
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        assert ctx.counts["media"] == 1
        storage.save.assert_called_once_with("activity_media", f"{_NEW_ACT}_photo.jpg", b"image-data")

    def test_a_webp_image_is_stored_under_the_new_id(self) -> None:
        storage = MagicMock()
        ctx = _ctx({f"activity_media/{_OLD_ACT}_photo.webp": b"image-data"}, storage=storage)
        ctx.counts["media"] = 0
        validator = MagicMock()
        validator.config.limits.max_image_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
        ):
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        assert ctx.counts["media"] == 1
        storage.save.assert_called_once_with("activity_media", f"{_NEW_ACT}_photo.webp", b"image-data")

    @pytest.mark.parametrize(
        ("member", "reason"),
        [
            (f"activity_media/{_UNKNOWN_ACT}_photo.jpg", "not an imported activity"),
            ("activity_media/abc_photo.png", "not an imported activity"),
            ("activity_media/nounderscore.png", "unexpected file name"),
            (f"activity_media/{_OLD_ACT}_photo.gif", "unsupported image type"),
        ],
    )
    def test_a_skipped_media_member_is_logged_with_its_reason(self, member, reason) -> None:
        ctx = _ctx({member: b"image-data"})
        ctx.counts["media"] = 0
        with patch.object(import_service.logger, "warning") as warning:
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        warning.assert_called_once()
        assert warning.call_args.kwargs["extra"]["reason"] == reason
        assert ctx.counts["media"] == 0

    def test_the_memory_check_keeps_its_operation_name(self) -> None:
        check_memory = MagicMock()
        import_service._restore_activity_media(_ctx(check_memory=check_memory), {})

        check_memory.assert_called_once_with("activity media import")

    def test_an_image_without_a_mapping_is_skipped(self) -> None:
        storage = MagicMock()
        ctx = _ctx({f"activity_media/{_UNKNOWN_ACT}_photo.jpg": b"image-data"}, storage=storage)
        ctx.counts["media"] = 0
        import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        storage.save.assert_not_called()
        assert ctx.counts["media"] == 0

    def test_an_invalid_image_is_never_stored(self) -> None:
        storage = MagicMock()
        ctx = _ctx({f"activity_media/{_OLD_ACT}_bad.jpg": b"image-data"}, storage=storage)
        ctx.counts["media"] = 0
        validator = MagicMock()
        validator.config.limits.max_image_size = 1000000
        with (
            patch.object(import_service.file_uploads, "file_validator", validator),
            patch.object(
                import_service.file_uploads,
                "validate_bytes_sync",
                side_effect=core_exceptions.InvalidInputError("invalid image"),
            ),
        ):
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        assert ctx.counts["media"] == 0
        storage.save.assert_not_called()

    def test_an_image_whose_name_is_not_an_archived_activity_is_skipped(self) -> None:
        ctx = _ctx({"activity_media/abc_photo.png": b"data"})
        ctx.counts["media"] = 0
        with (
            patch.object(import_service.activity_media_integration, "store_media_blob") as store,
        ):
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})

        store.assert_not_called()
        assert ctx.counts["media"] == 0

    def test_a_value_error_from_storing_is_not_swallowed(self) -> None:
        ctx = _ctx({f"activity_media/{_OLD_ACT}_photo.png": b"data"})
        with (
            patch.object(import_service.file_uploads, "validate_bytes_sync"),
            patch.object(
                import_service.activity_media_integration,
                "store_media_blob",
                side_effect=ValueError("storage rejected the key"),
            ),
            pytest.raises(ValueError, match="storage rejected"),
        ):
            import_service._restore_activity_media(ctx, {_OLD_ACT: _NEW_ACT})
