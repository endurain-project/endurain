"""A bulk import's activities without a file: stored as manual entries that link the manifest's activity id."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jasil.jobs import ContinueJob
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import select
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity.query as activity_query
import modules.activities.activity_ingestion.bulk_import_service as bulk
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.migration_service as migration_service
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
from tests._factories.activities import make_activity_at, make_parsed_activity
from tests._factories.garmin import activity_gpx
from tests._factories.gears import make_gear
from tests._factories.ingestion import activities_of, archive_of, queued_events, read_job
from tests._factories.reprocess import RUN
from tests._factories.users import make_user
from tests.activities.activity_ingestion.test_bulk_import import _handler
from tests.activities.activity_ingestion.test_manual_replacement import _import

_API = core_config.ROOT_PATH
_START = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _ListedSource(ingestion_contracts.BulkImportSource):
    """A bulk import whose manifest lists activities without a file, by id, each built from ``entries``."""

    entries: dict[str, ingestion_contracts.FilelessActivity | Exception] = field(default_factory=dict)
    artifacts: list[tuple[list[uuid.UUID], str]] = field(default_factory=list)
    failures: list[Exception] = field(default_factory=list)

    def fileless_entries(self) -> list[str]:
        return sorted(self.entries)

    def build_fileless_activity(self, entry_id: str, timezone: str | None) -> ingestion_contracts.FilelessActivity:
        entry = self.entries[entry_id]
        if isinstance(entry, Exception):
            raise entry
        return entry

    def import_side_artifacts(self, created_activities, file_base_name, db) -> None:
        if self.failures:
            raise self.failures.pop(0)
        self.artifacts.append(([activity.id for activity in created_activities], file_base_name))


def _entry(
    user_id: uuid.UUID, day: int, strava_id: str | None = None, *, start: datetime | None = None, **overrides: object
) -> ingestion_contracts.FilelessActivity:
    """An activity of one hour on a day of April 2026, listed under a Strava activity."""
    parsed = make_parsed_activity(
        user_id,
        start=start or _START + timedelta(days=day),
        **{
            "name": f"Day {day}",
            "activity_type": activity_constants.ActivityType.WORKOUT.stored,
            **overrides,
        },
    )
    return ingestion_contracts.FilelessActivity(
        activity=parsed.activity, metadata=ingestion_contracts.BulkImportMetadata(strava_activity_id=strava_id)
    )


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


@pytest.fixture
def created_events(_publish_local_platform) -> list:
    """The ``activity.created`` events the bus delivered."""
    delivered: list = []
    _publish_local_platform.events.subscribe(activity_events.ACTIVITY_CREATED, delivered.append)
    return delivered


def _store(db: Session, owner_id: uuid.UUID, source: ingestion_contracts.BulkImportSource, entry_id: str):
    stored = pipeline_service.store_fileless_entry(owner_id, entry_id, db, source=source)
    db.commit()
    return stored


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _sources(db: Session, activity_id: uuid.UUID) -> list[tuple]:
    return sorted(
        (source.kind, source.external_id, source.precedence, source.channel) for source in _row(db, activity_id).sources
    )


def _count(db: Session) -> int:
    return len(db.scalars(select(activity_models.Activity)).all())


class TestAStoredEntry:
    def test_has_the_manual_source_and_the_linked_strava_source_of_the_bulk_import(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})

        stored = _store(db, owner.id, source, "e1")

        assert stored.added is True
        [activity] = stored.activities
        assert _sources(db, activity.id) == [
            ("manual", None, -1, "manual"),
            ("strava", "555", 0, "bulk_import"),
        ]
        assert _row(db, activity.id).file_id is None

    def test_publishes_activity_created_on_the_bulk_import_channel(self, db, owner, created_events):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})

        _store(db, owner.id, source, "e1")

        [event] = created_events
        assert event.payload["channel"] == activity_constants.SOURCE_CHANNEL_BULK_IMPORT

    def test_is_not_live_strava_data(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})
        [activity] = _store(db, owner.id, source, "e1").activities

        live = db.scalars(select(activity_models.Activity.id).where(activity_query.is_live_strava_data())).all()

        assert activity.id not in live

    def test_without_a_strava_id_has_only_the_manual_source(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1)})

        [activity] = _store(db, owner.id, source, "e1").activities

        assert _sources(db, activity.id) == [("manual", None, -1, "manual")]

    def test_takes_the_owners_privacy_defaults_and_the_gear_the_manifest_names(self, db, owner):
        gear = make_gear(db, owner.id, gear_type="bike")
        db.commit()
        entry = _entry(owner.id, 1, "555")
        entry = ingestion_contracts.FilelessActivity(
            activity=entry.activity,
            metadata=ingestion_contracts.BulkImportMetadata(strava_activity_id="555", gear_ids=(gear.id,)),
        )
        entry.activity.activity_type = activity_constants.ActivityType.RIDE
        source = _ListedSource(user_id=owner.id, entries={"e1": entry})

        [activity] = _store(db, owner.id, source, "e1").activities

        assert _row(db, activity.id).gear_ids == [gear.id]

    def test_hands_the_created_activity_to_the_sources_side_artifacts(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})

        [activity] = _store(db, owner.id, source, "e1").activities

        assert source.artifacts == [([activity.id], "e1")]

    def test_an_invalid_entry_raises_and_stores_nothing(self, db, owner):
        source = _ListedSource(
            user_id=owner.id, entries={"e1": core_exceptions.InvalidInputError("The activity has no readable date")}
        )

        with pytest.raises(core_exceptions.InvalidInputError):
            _store(db, owner.id, source, "e1")

        assert _count(db) == 0


class TestAnEntryThatIsAlreadyPresent:
    def test_the_same_strava_activity_again_stores_nothing_and_adds_nothing(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})
        [first] = _store(db, owner.id, source, "e1").activities

        again = _store(db, owner.id, source, "e1")

        assert (again.added, [activity.id for activity in again.activities]) == (False, [first.id])
        assert _count(db) == 1

    def test_the_side_artifacts_of_the_held_activity_are_offered_again_so_a_missed_photo_is_attached(self, db, owner):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})
        [first] = _store(db, owner.id, source, "e1").activities

        _store(db, owner.id, source, "e1")

        assert source.artifacts == [([first.id], "e1"), ([first.id], "e1")]

    def test_a_failure_between_the_commit_and_the_side_artifacts_is_healed_by_the_rerun(self, db, owner):
        source = _ListedSource(
            user_id=owner.id,
            entries={"e1": _entry(owner.id, 1, "555")},
            failures=[StorageBackendUnavailableError("storage is down")],
        )
        with pytest.raises(StorageBackendUnavailableError):
            _store(db, owner.id, source, "e1")
        [held] = db.scalars(select(activity_models.Activity)).all()

        again = _store(db, owner.id, source, "e1")

        assert (again.added, [activity.id for activity in again.activities]) == (False, [held.id])
        assert source.artifacts == [([held.id], "e1")]

    def test_a_strava_activity_a_sync_stored_is_present_whatever_its_effort(self, db, owner):
        stored = make_activity_at(db, owner.id, _START + timedelta(days=30))
        db.commit()
        activity_integration.attach_source(
            stored.id, owner.id, activity_contracts.NewSource("strava", "555", None, None, 0, "strava_sync"), db
        )
        db.commit()
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})

        result = _store(db, owner.id, source, "e1")

        assert (result.added, [activity.id for activity in result.activities], _count(db)) == (
            False,
            [stored.id],
            1,
        )

    def test_the_same_effort_under_another_id_stores_nothing_and_links_the_other_id_to_the_activity(self, db, owner):
        source = _ListedSource(
            user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555"), "e2": _entry(owner.id, 1, "556")}
        )
        [first] = _store(db, owner.id, source, "e1").activities

        again = _store(db, owner.id, source, "e2")

        assert (again.added, [activity.id for activity in again.activities], _count(db)) == (False, [first.id], 1)
        assert _sources(db, first.id) == [
            ("manual", None, -1, "manual"),
            ("strava", "555", 0, "bulk_import"),
            ("strava", "556", 0, "bulk_import"),
        ]


class TestAFileOfTheSameEffortLater:
    def test_replaces_the_numbers_of_the_entry_and_keeps_its_sources(self, db, owner, tmp_path, storage):
        other = make_user(db, timezone="UTC")
        db.commit()
        [recorded] = _import(db, other.id, RUN, tmp_path, storage)
        recorded_row = _row(db, recorded.id)
        entry = _entry(
            owner.id,
            0,
            "555",
            start=recorded_row.start_time,
            end_time=recorded_row.end_time,
            activity_type=activity_constants.ActivityType.RUN.stored,
            distance=7777,
            name="From Strava",
        )
        source = _ListedSource(user_id=owner.id, entries={"e1": entry})
        [manual] = _store(db, owner.id, source, "e1").activities
        assert _row(db, manual.id).distance == 7777

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        assert merged.id == manual.id
        row = _row(db, manual.id)
        assert (row.name, row.distance) == ("From Strava", recorded_row.distance)
        assert _sources(db, manual.id) == [
            ("file", None, 2, "upload"),
            ("manual", None, -1, "manual"),
            ("strava", "555", 0, "bulk_import"),
        ]


class TestReprocessing:
    def test_skips_an_entry_since_it_has_no_file(self, db, owner, storage, isolation):
        source = _ListedSource(user_id=owner.id, entries={"e1": _entry(owner.id, 1, "555")})
        [activity] = _store(db, owner.id, source, "e1").activities
        before = _row(db, activity.id).distance

        outcome = migration_service.reprocess_activity(activity.id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.NO_FILE
        assert _row(db, activity.id).distance == before


def _format(entries_of, **options: object) -> ingestion_contracts.BulkImportFormat:
    """A format whose source lists the entries ``entries_of(user_id)`` builds, besides the archive's ``.gpx`` files."""
    return ingestion_contracts.BulkImportFormat(
        name="acme",
        is_activity_member=lambda name: name.endswith(".gpx"),
        is_export_member=lambda name: True,
        drop_directory=lambda user_id: f"{core_config.FILES_BULK_IMPORT_DIR}/acme/{user_id}",
        build_source=lambda user_id, *_args: _ListedSource(user_id=user_id, entries=entries_of(user_id)),
        **options,
    )


def _accept(me, members: dict[str, bytes]):
    return me.client.post(
        f"{_API}/activities/bulk-import",
        files={"file": ("export.zip", archive_of(members))},
        params={"source": "acme"},
    )


def _ride(day: int, *, name: str = "Ride") -> bytes:
    return activity_gpx(start=_START + timedelta(days=day), name=name)


@pytest.fixture
def me(make_signed_in):
    return make_signed_in()


class TestInAJob:
    def _entries(self, user_id, *, broken: tuple[str, ...] = ()):
        return {
            f"manifest:{n}": (
                core_exceptions.InvalidInputError("no date")
                if f"manifest:{n}" in broken
                else _entry(user_id, 10 + n, str(n))
            )
            for n in (1, 2, 3)
        }

    def test_the_entries_are_imported_after_the_files_and_counted_with_them(
        self, me, providers, pool, committed_sessions
    ):
        ingestion_integration.register_bulk_import_format(_format(self._entries))

        response = _accept(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done, row.files_skipped, row.files_failed) == (
            "completed",
            5,
            5,
            0,
            0,
        )
        assert row.cursor == "manifest:3"
        assert len(activities_of(committed_sessions, me.user.id)) == 5

    def test_a_rerun_counts_every_entry_skipped(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(_format(self._entries))
        _accept(me, {"a.gpx": _ride(1)})
        pool.drain()

        response = _accept(me, {"a.gpx": _ride(1)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_total, row.files_done, row.files_skipped, row.files_failed) == (4, 4, 4, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 4

    def test_a_failed_entry_is_named_by_its_id_and_the_rest_are_imported(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(
            _format(lambda user_id: self._entries(user_id, broken=("manifest:2",)))
        )

        response = _accept(me, {"a.gpx": _ride(1)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_done, row.files_failed, row.failed_files) == (
            "completed",
            3,
            1,
            [{"name": "manifest:2", "reason": "invalid_file"}],
        )
        assert len(activities_of(committed_sessions, me.user.id)) == 3

    def test_a_format_without_entries_keeps_its_total(self, me, providers, pool, committed_sessions):
        ingestion_integration.register_bulk_import_format(_format(lambda user_id: {}))

        response = _accept(me, {"a.gpx": _ride(1)})
        pool.drain()

        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.files_total, row.files_done) == (1, 1)


class TestAnExportOfEntriesOnly:
    def _entries(self, user_id):
        return {f"manifest:{n}": _entry(user_id, 10 + n, str(n)) for n in (1, 2)}

    def _check(self, names) -> None:
        if "manifest.csv" not in names:
            raise core_exceptions.MissingManifestError("no manifest")

    def _entries_format(self):
        return _format(self._entries, check_layout=self._check, entries_without_files=True)

    def test_an_archive_without_files_is_accepted_when_the_format_takes_entries_from_the_manifest(
        self, me, providers, pool, committed_sessions
    ):
        ingestion_integration.register_bulk_import_format(self._entries_format())

        response = _accept(me, {"manifest.csv": b"x"})
        pool.drain()

        assert response.status_code == 202, response.text
        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 2, 2)
        assert len(activities_of(committed_sessions, me.user.id)) == 2

    def test_an_archive_the_layout_check_refuses_is_refused_whatever_the_format_takes(self, me, providers, pool):
        ingestion_integration.register_bulk_import_format(self._entries_format())

        response = _accept(me, {"notes.txt": b"x"})

        assert response.status_code == 400
        assert response.json()["type"] != "urn:endurain:error:no-importable-files"

    def test_an_archive_without_files_is_refused_by_a_format_that_has_no_entries(self, me, providers, pool):
        ingestion_integration.register_bulk_import_format(_format(self._entries, check_layout=self._check))

        response = _accept(me, {"manifest.csv": b"x"})

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:no-importable-files"

    def test_a_folder_without_files_is_accepted_when_the_format_takes_entries_from_the_manifest(
        self, me, providers, pool, committed_sessions
    ):
        ingestion_integration.register_bulk_import_format(self._entries_format())
        folder = Path(core_config.FILES_BULK_IMPORT_DIR) / "acme" / str(me.user.id)
        folder.mkdir(parents=True)
        (folder / "manifest.csv").write_bytes(b"x")

        response = me.client.post(f"{_API}/activities/bulk-import/folder", params={"source": "acme"})
        pool.drain()

        assert response.status_code == 202, response.text
        row = read_job(committed_sessions, uuid.UUID(response.json()["id"]))
        assert (row.status, row.files_total, row.files_done) == ("completed", 2, 2)

    def test_an_empty_folder_is_still_refused(self, me, providers, pool):
        ingestion_integration.register_bulk_import_format(self._entries_format())

        response = me.client.post(f"{_API}/activities/bulk-import/folder", params={"source": "acme"})

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:no-importable-files"


class TestInBatches:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Every test here runs on the durable profile."""

    def _entries(self, user_id):
        return {f"manifest:{n}": _entry(user_id, 10 + n, str(n)) for n in (1, 2, 3, 4)}

    def test_a_batch_that_stops_among_the_entries_resumes_after_the_last_one_it_handled(
        self, me, providers, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 3)
        ingestion_integration.register_bulk_import_format(_format(self._entries))
        job_id = uuid.UUID(_accept(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)}).json()["id"])
        event = queued_events(committed_sessions)[0]

        with pytest.raises(ContinueJob):
            _handler()(event)
        first = read_job(committed_sessions, job_id)
        assert (first.status, first.cursor, first.files_done, first.files_total) == ("pending", "manifest:1", 3, 6)

        _handler()(event)
        last = read_job(committed_sessions, job_id)
        assert (last.status, last.cursor, last.files_done, last.files_total) == ("completed", "manifest:4", 6, 6)
        assert len(activities_of(committed_sessions, me.user.id)) == 6

    def test_a_batch_that_stops_between_the_files_and_the_entries_imports_each_once(
        self, me, providers, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 2)
        ingestion_integration.register_bulk_import_format(_format(self._entries))
        job_id = uuid.UUID(_accept(me, {"a.gpx": _ride(1), "b.gpx": _ride(2)}).json()["id"])
        event = queued_events(committed_sessions)[0]

        cursors = []
        for _ in range(2):
            with pytest.raises(ContinueJob):
                _handler()(event)
            cursors.append(read_job(committed_sessions, job_id).cursor)
        _handler()(event)

        row = read_job(committed_sessions, job_id)
        assert cursors == ["b.gpx", "manifest:2"]
        assert (row.status, row.files_done, row.files_failed, row.files_skipped) == ("completed", 6, 0, 0)
        assert len(activities_of(committed_sessions, me.user.id)) == 6

    def test_a_file_that_sorts_after_the_entry_ids_is_still_imported_before_them(
        self, me, providers, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(bulk, "_BATCH_MAX_FILES", 3)
        ingestion_integration.register_bulk_import_format(_format(self._entries))
        job_id = uuid.UUID(_accept(me, {"z.gpx": _ride(1)}).json()["id"])
        event = queued_events(committed_sessions)[0]

        with pytest.raises(ContinueJob):
            _handler()(event)
        _handler()(event)

        row = read_job(committed_sessions, job_id)
        assert (row.files_done, row.files_skipped) == (5, 0), (
            "the file sorts after the ids, yet it is imported first and once"
        )
