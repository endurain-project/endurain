"""The training zones' section of the profile export and import, on the real database."""

import io
import json
import zipfile

import jasil.providers as platform_providers
import pytest

import modules.training.training_zones.crud as training_zones_crud
import modules.training.training_zones.integration_service as training_zones_integration
import modules.users.users_profile.contracts as users_profile_contracts
import modules.users.users_profile.exceptions as profile_exceptions
import modules.users.users_profile.utils as profile_utils
from tests._factories.training import make_zone_set
from tests._factories.users import make_user

_ARCHIVE_PATH = "data/training_zone_sets.json"


@pytest.fixture
def storage(_publish_local_platform) -> platform_providers.StorageProvider:
    return _publish_local_platform.storage


@pytest.fixture
def source(db):
    return make_user(db, timezone="UTC")


@pytest.fixture
def target(db):
    return make_user(db, timezone="UTC")


def _no_check(*_args: object) -> None:
    """Accept every memory, time and activity-count check."""


def _export(db, user_id, storage):
    """Run the section's export into an archive; return its entries and the counts it reported."""
    counts: dict[str, int] = {}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipf:
        training_zones_integration.profile_section().export(
            users_profile_contracts.ProfileExportContext(
                user_id=user_id,
                db=db,
                storage=storage,
                archive=profile_utils.ZipArchiveWriter(zipf, counts),
                counts=counts,
                batch_size=10,
                check_memory=_no_check,
                check_timeout=_no_check,
            )
        )
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as written:
        return {name: json.loads(written.read(name)) for name in written.namelist()}, counts


def _import(db, user_id, storage, entries, check_timeout=_no_check):
    """Run the section's restore over an archive of the entries; return the counts it reported."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipf:
        for name, content in entries.items():
            zipf.writestr(name, json.dumps(content))
    counts: dict[str, int] = {}
    training_zones_integration.profile_section().restore(
        users_profile_contracts.ProfileImportContext(
            user_id=user_id,
            db=db,
            storage=storage,
            archive=profile_utils.ZipArchiveReader(
                zipfile.ZipFile(io.BytesIO(buffer.getvalue())),
                max_json_bytes=1024 * 1024,
                max_uncompressed_bytes=10 * 1024 * 1024,
                max_memory_mb=1024,
                enable_memory_monitoring=False,
            ),
            counts=counts,
            ids={},
            batch_size=10,
            check_memory=_no_check,
            check_timeout=check_timeout,
            check_activity_count=_no_check,
        )
    )
    return counts


def _rows(db, user_id):
    """The user's sets as ``(kind, sport, method, edges)``, in a stable order."""
    return sorted(
        (row.kind, row.sport or "", row.method, tuple(row.edges_percent))
        for row in training_zones_crud.list_zone_sets(user_id, db)
    )


def _record(**overrides):
    record = {"kind": "heart_rate", "sport": None, "method": "percent_max_hr", "edges_percent": [60, 70, 80, 90]}
    record.update(overrides)
    return record


class TestSection:
    def test_the_section_is_keyed_by_its_count_key(self):
        section = training_zones_integration.profile_section()

        assert isinstance(section, users_profile_contracts.ProfileArchiveSection)
        assert section.key == "training_zone_sets"


class TestExport:
    def test_the_export_writes_every_set_to_its_archive_entry(self, db, source, storage):
        hr = make_zone_set(db, source.id, sport="run")
        power = make_zone_set(db, source.id, kind="power", method="percent_ftp", edges_percent=[56, 76])

        entries, counts = _export(db, source.id, storage)

        assert counts["training_zone_sets"] == 2
        assert {record["id"] for record in entries[_ARCHIVE_PATH]} == {str(hr.id), str(power.id)}
        written = {record["kind"]: record for record in entries[_ARCHIVE_PATH]}
        assert written["power"]["edges_percent"] == [56, 76]
        assert written["heart_rate"]["sport"] == "run"

    def test_the_export_of_a_user_without_sets_writes_an_empty_list(self, db, source, storage):
        entries, counts = _export(db, source.id, storage)

        assert entries[_ARCHIVE_PATH] == []
        assert counts["training_zone_sets"] == 0

    def test_another_users_sets_are_not_exported(self, db, source, target, storage):
        make_zone_set(db, target.id)

        entries, _ = _export(db, source.id, storage)

        assert entries[_ARCHIVE_PATH] == []


class TestRoundTrip:
    def test_exported_sets_are_restored_for_another_user_with_the_same_content(self, db, source, target, storage):
        make_zone_set(db, source.id, sport="run", edges_percent=[50, 60, 70])
        make_zone_set(db, source.id, kind="power", method="percent_ftp", edges_percent=[56, 76])
        make_zone_set(db, source.id, kind="pace", sport="swim", method="percent_css", edges_percent=[120, 100])
        make_zone_set(db, target.id, sport="bike")
        entries, export_counts = _export(db, source.id, storage)

        counts = _import(db, target.id, storage, entries)

        assert export_counts["training_zone_sets"] == 3
        assert counts["training_zone_sets"] == 3
        assert _rows(db, target.id) == sorted(
            [*_rows(db, source.id), ("heart_rate", "bike", "percent_max_hr", (55, 65, 75, 85))]
        )

    def test_the_time_limit_stops_the_restore_between_records(self, db, target, storage):
        checks = 0

        def out_of_time_after_the_first_record() -> None:
            nonlocal checks
            checks += 1
            if checks > 1:
                raise profile_exceptions.ImportTimeoutError("out of time")

        with pytest.raises(profile_exceptions.ImportTimeoutError):
            _import(
                db,
                target.id,
                storage,
                {_ARCHIVE_PATH: [_record(), _record(sport="run")]},
                check_timeout=out_of_time_after_the_first_record,
            )

        assert _rows(db, target.id) == [("heart_rate", "", "percent_max_hr", (60, 70, 80, 90))]

    def test_restored_sets_belong_to_the_importer_at_version_one(self, db, source, target, storage):
        records = [_record(id="not-a-uuid", user_id=str(source.id), version=7)]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        stored = training_zones_crud.list_zone_sets(target.id, db)
        assert counts["training_zone_sets"] == 1
        assert [(row.user_id, row.version) for row in stored] == [(target.id, 1)]


class TestSkippedRecords:
    def test_a_duplicate_of_a_set_the_account_has_is_skipped_and_the_rest_are_imported(self, db, target, storage):
        make_zone_set(db, target.id, sport="run", edges_percent=[50, 60])
        records = [
            _record(sport="run"),
            _record(kind="power", method="percent_ftp", edges_percent=[56, 76]),
        ]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_zone_sets"] == 1
        assert _rows(db, target.id) == [
            ("heart_rate", "run", "percent_max_hr", (50, 60)),
            ("power", "", "percent_ftp", (56, 76)),
        ]

    def test_a_duplicate_inside_the_archive_is_staged_once(self, db, target, storage):
        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: [_record(), _record(edges_percent=[50, 60])]})

        assert counts["training_zone_sets"] == 1
        assert _rows(db, target.id) == [("heart_rate", "", "percent_max_hr", (60, 70, 80, 90))]

    @pytest.mark.parametrize(
        "invalid",
        [
            {"edges_percent": [90, 80]},
            {"edges_percent": [60]},
            {"edges_percent": [60, 70, 150]},
            {"method": "percent_ftp"},
            {"kind": "pace", "method": "percent_threshold_pace", "sport": "swim", "edges_percent": [120, 100]},
            {"kind": "cadence"},
            {"sport": "curling"},
            {"edges_percent": "60,70"},
        ],
        ids=[
            "decreasing",
            "one-edge",
            "out-of-bounds",
            "method-of-another-kind",
            "pace-for-swim",
            "unknown-kind",
            "unknown-sport",
            "not-a-list",
        ],
    )
    def test_an_invalid_record_is_skipped_and_the_rest_are_imported(self, db, target, storage, invalid):
        records = [_record(**invalid), _record(sport="run")]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_zone_sets"] == 1
        assert _rows(db, target.id) == [("heart_rate", "run", "percent_max_hr", (60, 70, 80, 90))]

    def test_a_record_with_a_field_the_schema_does_not_know_is_restored_without_it(self, db, target, storage):
        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: [_record(colour="red")]})

        assert counts["training_zone_sets"] == 1

    def test_an_archive_without_a_zones_entry_restores_nothing_and_reports_zero(self, db, target, storage):
        counts = _import(db, target.id, storage, {})

        assert counts["training_zone_sets"] == 0
        assert _rows(db, target.id) == []
