"""The training thresholds' section of the profile export and import, on the real database."""

import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta

import jasil.providers as platform_providers
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.users.users_profile.contracts as users_profile_contracts
import modules.users.users_profile.utils as profile_utils
from tests._factories.training import make_detected_threshold, make_threshold
from tests._factories.users import make_user

_ARCHIVE_PATH = "data/training_thresholds.json"
_USER_PATH = "data/user.json"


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
        training_thresholds_integration.profile_section().export(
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


def _import(db, user_id, storage, entries):
    """Run the section's restore over an archive of the entries; return the counts it reported."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipf:
        for name, content in entries.items():
            zipf.writestr(name, json.dumps(content))
    counts: dict[str, int] = {}
    training_thresholds_integration.profile_section().restore(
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
            check_timeout=_no_check,
            check_activity_count=_no_check,
        )
    )
    return counts


def _rows(db, user_id):
    """The user's values as ``(metric, sport, value, effective_from)``, in a stable order."""
    return sorted(
        (row.metric, row.sport or "", row.value, row.effective_from)
        for row in training_thresholds_crud.list_thresholds(user_id, db)
    )


def _record(**overrides):
    record = {"metric": "max_hr", "sport": None, "value": 190, "effective_from": "2024-01-01"}
    record.update(overrides)
    return record


class TestSection:
    def test_the_section_is_keyed_by_its_count_key(self):
        section = training_thresholds_integration.profile_section()

        assert isinstance(section, users_profile_contracts.ProfileArchiveSection)
        assert section.key == "training_thresholds"


class TestRoundTrip:
    def test_exported_values_are_restored_for_another_user_with_the_same_content(self, db, source, target, storage):
        make_threshold(db, source.id, metric="max_hr", sport=None, value=190, effective_from=date(2024, 1, 1))
        make_threshold(db, source.id, metric="ftp", sport="bike", value=250, effective_from=date(2024, 2, 1))
        make_threshold(db, source.id, metric="css", sport="swim", value=95, effective_from=date(2024, 3, 1))
        make_threshold(db, target.id, metric="ftp", sport="run", value=300, effective_from=date(2024, 1, 1))
        entries, export_counts = _export(db, source.id, storage)

        counts = _import(db, target.id, storage, entries)

        assert export_counts["training_thresholds"] == 3
        assert counts["training_thresholds"] == 3
        assert _rows(db, target.id) == sorted(
            [*_rows(db, source.id), ("ftp", "run", 300, date(2024, 1, 1))],
        )


class TestLegacyMaxHeartRate:
    def test_an_archive_from_before_v0_23_gives_its_max_heart_rate_as_a_value_for_all_sports_from_the_account_creation(
        self, db, storage
    ):
        member = make_user(db, timezone="UTC", created_at=datetime(2023, 3, 4, 23, 30, tzinfo=UTC))

        counts = _import(db, member.id, storage, {_USER_PATH: [{"max_heart_rate": 190}]})

        assert counts["training_thresholds"] == 1
        assert _rows(db, member.id) == [("max_hr", "", 190, date(2023, 3, 4))]

    def test_importing_the_same_legacy_archive_twice_stages_it_once(self, db, storage):
        member = make_user(db, timezone="UTC", created_at=datetime(2023, 3, 4, 12, 0, tzinfo=UTC))
        entries = {_USER_PATH: [{"max_heart_rate": 190}]}

        first = _import(db, member.id, storage, entries)
        second = _import(db, member.id, storage, entries)

        assert (first["training_thresholds"], second["training_thresholds"]) == (1, 0)
        assert _rows(db, member.id) == [("max_hr", "", 190, date(2023, 3, 4))]

    @pytest.mark.parametrize(
        "user",
        [{}, {"max_heart_rate": None}, {"max_heart_rate": "190"}, {"max_heart_rate": 300}, {"max_heart_rate": True}],
        ids=["absent", "null", "string", "out-of-bounds", "boolean"],
    )
    def test_an_unusable_max_heart_rate_gives_no_value(self, db, target, storage, user):
        counts = _import(db, target.id, storage, {_USER_PATH: [user]})

        assert counts["training_thresholds"] == 0
        assert _rows(db, target.id) == []

    def test_an_archive_with_a_thresholds_entry_never_falls_back_to_the_max_heart_rate(self, db, target, storage):
        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: [], _USER_PATH: [{"max_heart_rate": 190}]})

        assert counts["training_thresholds"] == 0
        assert _rows(db, target.id) == []


class TestSkippedRecords:
    def test_a_duplicate_of_a_value_the_account_has_is_skipped_and_the_rest_are_imported(self, db, target, storage):
        make_threshold(db, target.id, metric="max_hr", sport=None, value=180, effective_from=date(2024, 1, 1))
        records = [_record(value=190), _record(metric="ftp", sport="bike", value=250)]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_thresholds"] == 1
        assert _rows(db, target.id) == [("ftp", "bike", 250, date(2024, 1, 1)), ("max_hr", "", 180, date(2024, 1, 1))]

    def test_an_invalid_record_is_skipped_and_the_rest_are_imported(self, db, target, storage):
        records = [_record(value=300), _record(metric="resting_hr", sport="run", value=50), _record(value=185)]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_thresholds"] == 1
        assert _rows(db, target.id) == [("max_hr", "", 185, date(2024, 1, 1))]

    def test_a_record_dated_after_the_users_today_is_skipped_and_the_rest_are_imported(self, db, target, storage):
        tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
        records = [_record(value=185, effective_from=tomorrow), _record(metric="ftp", sport="bike", value=250)]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_thresholds"] == 1
        assert _rows(db, target.id) == [("ftp", "bike", 250, date(2024, 1, 1))]

    def test_the_identity_an_archive_carries_is_not_written(self, db, source, target, storage):
        records = [_record(id="not-a-uuid", user_id=str(source.id), version=7)]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        assert counts["training_thresholds"] == 1
        stored = training_thresholds_crud.list_thresholds(target.id, db)
        assert [(row.user_id, row.version) for row in stored] == [(target.id, 1)]


class TestDetectedValues:
    def test_the_export_carries_the_source_and_the_activity_of_each_value(self, db, source, storage):
        entered = make_threshold(db, source.id, metric="max_hr", sport=None, value=190)
        detected = make_detected_threshold(db, source.id, value=170)

        entries, counts = _export(db, source.id, storage)

        records = {record["metric"]: record for record in entries[_ARCHIVE_PATH]}
        assert counts["training_thresholds"] == 2
        assert (records["max_hr"]["source"], records["max_hr"]["activity_id"]) == ("entered", None)
        assert records["max_hr"]["id"] == str(entered.id)
        assert (records["threshold_hr"]["source"], records["threshold_hr"]["activity_id"]) == (
            "detected",
            str(detected.activity_id),
        )

    def test_a_detected_record_is_skipped_and_an_entered_one_restored(self, db, source, target, storage):
        make_threshold(db, source.id, metric="max_hr", sport=None, value=190)
        make_detected_threshold(db, source.id, value=170)
        entries, _ = _export(db, source.id, storage)

        counts = _import(db, target.id, storage, entries)

        assert counts["training_thresholds"] == 1
        assert _rows(db, target.id) == [("max_hr", "", 190, date(2024, 1, 1))]

    def test_a_record_without_a_source_is_restored_as_entered(self, db, target, storage):
        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: [_record(value=185)]})

        assert counts["training_thresholds"] == 1
        assert [row.source for row in training_thresholds_crud.list_thresholds(target.id, db)] == ["entered"]

    def test_a_record_that_claims_to_be_entered_with_an_activity_is_restored_as_entered(self, db, target, storage):
        counts = _import(
            db, target.id, storage, {_ARCHIVE_PATH: [_record(source="entered", activity_id=str(uuid.uuid4()))]}
        )

        stored = training_thresholds_crud.list_thresholds(target.id, db)
        assert counts["training_thresholds"] == 1
        assert [(row.source, row.activity_id) for row in stored] == [("entered", None)]

    def test_a_detected_value_on_the_same_date_does_not_block_a_restored_entered_one(self, db, target, storage):
        detected = make_detected_threshold(db, target.id, metric="threshold_hr", sport="run", value=170)
        records = [_record(metric="threshold_hr", sport="run", value=165, effective_from="2024-01-01")]

        counts = _import(db, target.id, storage, {_ARCHIVE_PATH: records})

        stored = training_thresholds_crud.list_thresholds(target.id, db)
        assert counts["training_thresholds"] == 1
        assert [(row.source, row.value) for row in stored] == [("entered", 165)]
        assert not training_thresholds_crud.threshold_exists(target.id, detected.id, db)


class TestTheUsersLock:
    def test_a_restore_waits_while_the_users_thresholds_are_locked(self, committed_sessions, storage):
        with committed_sessions() as db:
            user_id = make_user(db, timezone="UTC").id
            db.commit()
        records = [_record(metric="threshold_hr", sport="run", value=165, effective_from="2024-01-01")]

        with committed_sessions() as holder, committed_sessions() as waiter:
            training_thresholds_integration.lock_user_thresholds(user_id, holder)
            waiter.execute(text("SET LOCAL lock_timeout = '1s'"))

            with pytest.raises(OperationalError):
                _import(waiter, user_id, storage, {_ARCHIVE_PATH: records})
