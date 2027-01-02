"""An upload or sync of an effort the user has: it is merged into that activity, a better source rewrites it."""

import shutil
import uuid
from pathlib import Path

import jasil.runtime as platform_runtime
import pytest
from jasil.providers import StorageBackendUnavailableError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.integration_service as file_storage_integration
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_file_storage.scheduled_jobs as file_jobs
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_streams.models as stream_models
from tests._factories.activities import make_parsed_activity
from tests._factories.reprocess import FIXTURES, RUN, TRIATHLON
from tests._factories.users import make_user

_RUN_TCX = FIXTURES / "outdoor_run" / "activity_24273515840.tcx"
_RUN_GPX = FIXTURES / "outdoor_run" / "activity_24273515840.gpx"
_DERIVED = (
    "distance",
    "end_time",
    "start_time",
    "total_elapsed_time",
    "total_timer_time",
    "average_hr",
    "max_hr",
    "calories",
    "tracker_manufacturer",
    "heart_rate_source",
    "elevation_gain",
    "analysis_version",
)


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


@pytest.fixture
def created_events(platform) -> list:
    events: list = []
    platform.events.subscribe(activity_events.ACTIVITY_CREATED, events.append)
    return events


def _import(db: Session, user_id: uuid.UUID, path: Path, tmp_path: Path, storage, source=None):
    staged = tmp_path / f"{uuid.uuid4().hex}{path.suffix}"
    shutil.copyfile(path, staged)
    created = pipeline_service.validate_prepare_and_store_file(
        user_id,
        str(staged),
        db,
        source=source or ingestion_contracts.UploadSource(),
        storage=storage,
        isolation=platform_runtime.get_active_platform().isolation,
    )
    db.commit()
    assert created
    return created.activities


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _kinds(db: Session, activity_id: uuid.UUID) -> list[tuple[str, int]]:
    return sorted((source.kind, source.precedence) for source in _row(db, activity_id).sources)


def _channels(db: Session, activity_id: uuid.UUID) -> list[str | None]:
    return sorted((source.channel for source in _row(db, activity_id).sources), key=str)


def _values(db: Session, activity_id: uuid.UUID) -> dict[str, object]:
    row = _row(db, activity_id)
    return {column: getattr(row, column) for column in _DERIVED}


def _file_rows(db: Session) -> list[file_models.ActivityFile]:
    return list(db.scalars(select(file_models.ActivityFile)))


def _count(db: Session) -> int:
    return len(db.scalars(select(activity_models.Activity.id)).all())


def _edit(db: Session, activity_id: uuid.UUID, **values: object) -> None:
    db.execute(update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(**values))
    db.commit()


class TestTheSameFileTwice:
    def test_the_second_upload_returns_the_first_activity_and_stores_nothing(
        self, db, owner, tmp_path, storage, created_events
    ):
        [first] = _import(db, owner.id, RUN, tmp_path, storage)

        [again] = _import(db, owner.id, RUN, tmp_path, storage)

        assert again.id == first.id
        assert _count(db) == 1
        assert len(_file_rows(db)) == 1
        assert len(created_events) == 1


class TestTheChannelOfASource:
    def test_an_upload_and_a_bulk_import_record_how_each_source_arrived(self, db, owner, tmp_path, storage):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage)
        assert _channels(db, fit.id) == ["upload"]

        _import(db, owner.id, _RUN_TCX, tmp_path, storage, source=ingestion_contracts.BulkImportSource())

        assert _channels(db, fit.id) == ["bulk_import", "upload"], "an attached source carries its own channel"

    def test_a_better_source_that_recomputes_the_activity_carries_its_own_channel(self, db, owner, tmp_path, storage):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage, source=ingestion_contracts.BulkImportSource())

        _import(db, owner.id, RUN, tmp_path, storage)

        assert _channels(db, tcx.id) == ["bulk_import", "upload"]


class TestAWorseSourceArrivingLater:
    def test_a_tcx_after_a_fit_is_attached_and_the_activity_stays_as_it_was(
        self, db, owner, tmp_path, storage, created_events
    ):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage)
        _edit(db, fit.id, name="Mine")
        before = _values(db, fit.id)
        file_before = _row(db, fit.id).file_id
        version_before = _row(db, fit.id).version

        [merged] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        assert merged.id == fit.id
        assert _count(db) == 1
        assert _kinds(db, fit.id) == [("file", 1), ("file", 2)]
        assert _values(db, fit.id) == before
        assert (_row(db, fit.id).file_id, _row(db, fit.id).version) == (file_before, version_before)
        assert _row(db, fit.id).name == "Mine"
        assert [row.extension for row in _file_rows(db)] == [".fit"], "the weaker file is not retained"
        assert len(created_events) == 1

    def test_the_attached_file_is_recognised_when_it_comes_again(self, db, owner, tmp_path, storage):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage)
        _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        [again] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        assert again.id == fit.id
        assert _count(db) == 1
        assert len(_row(db, fit.id).sources) == 2

    def test_a_gpx_after_a_tcx_ties_and_the_stored_recording_is_kept(self, db, owner, tmp_path, storage):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        before = _values(db, tcx.id)

        _import(db, owner.id, _RUN_GPX, tmp_path, storage)

        assert _count(db) == 1
        assert _values(db, tcx.id) == before
        assert _kinds(db, tcx.id) == [("file", 1), ("file", 1)]

    def test_the_same_fit_from_a_second_device_is_attached_with_its_own_source(self, db, owner, tmp_path, storage):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage)
        before = _values(db, fit.id)

        [merged] = _import(
            db, owner.id, RUN, tmp_path, storage, source=ingestion_contracts.GarminSource(activity_id=9001)
        )

        assert merged.id == fit.id
        assert _count(db) == 1
        assert _kinds(db, fit.id) == [("file", 2), ("garmin", 2)]
        assert _values(db, fit.id) == before
        assert _row(db, fit.id).garminconnect_activity_id == 9001


class TestABetterSourceArrivingLater:
    def test_a_fit_after_a_tcx_recomputes_the_activity_in_place_and_keeps_what_the_owner_set(
        self, db, owner, tmp_path, storage, created_events
    ):
        other = make_user(db, timezone="UTC")
        db.commit()
        [expected] = _import(db, other.id, RUN, tmp_path, storage)
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        _edit(db, tcx.id, name="Mine", description="My notes", visibility=2, hide_hr=True)
        version_before = _row(db, tcx.id).version
        tcx_file = _row(db, tcx.id).file_id

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        assert merged.id == tcx.id
        assert _count(db) == 2
        row = _row(db, tcx.id)
        assert _values(db, tcx.id) == _values(db, expected.id)
        assert (row.name, row.description, row.visibility, row.hide_hr) == ("Mine", "My notes", 2, True)
        assert row.version == version_before, "a recompute from a file is no edit"
        assert _kinds(db, tcx.id) == [("file", 1), ("file", 2)]
        assert row.file_id != tcx_file
        assert sorted(file.extension for file in _file_rows(db)) == [".fit", ".fit"], "the TCX's row is gone"
        assert len(created_events) == 2, "the owner's activity and the other user's, no event for the recompute"
        samples = db.scalars(
            select(stream_models.ActivitySamples).where(stream_models.ActivitySamples.activity_id == tcx.id)
        ).all()
        assert len(samples) == 1

    def test_a_storage_failure_after_the_recompute_commits_leaves_the_import_stored(
        self, db, owner, tmp_path, storage, break_storage
    ):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        old_file = _row(db, tcx.id).file_id
        faulty = break_storage(delete=StorageBackendUnavailableError("down"))

        [merged] = _import(db, owner.id, RUN, tmp_path, faulty)

        assert merged.id == tcx.id
        db.expire_all()
        assert [row.state for row in _file_rows(db) if row.id == old_file] == ["deleting"]

    def test_a_crash_after_the_recompute_commits_leaves_the_replaced_file_deleting_for_the_sweep(
        self, db, owner, tmp_path, storage, monkeypatch
    ):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        old_file = _row(db, tcx.id).file_id
        [old_ref] = file_storage_integration.resolve_refs([old_file], db).values()

        def crash(file_id: uuid.UUID, storage_provider) -> None:
            raise RuntimeError("the process died after the commit")

        monkeypatch.setattr(file_storage_integration, "delete_deleting_file", crash)
        with pytest.raises(RuntimeError):
            _import(db, owner.id, RUN, tmp_path, storage)

        db.expire_all()
        states = {file.id: file.state for file in _file_rows(db)}
        assert states[old_file] == "deleting", "the reference went in the commit, so the row is no longer attached"
        assert storage.get("activity_files", old_ref.storage_key) is not None
        assert _row(db, tcx.id).file_id != old_file

        file_jobs.sweep_orphaned_activity_files()

        db.expire_all()
        assert old_file not in {file.id for file in _file_rows(db)}
        assert storage.get("activity_files", old_ref.storage_key) is None

    def test_the_recomputed_activity_is_found_again_by_either_file(self, db, owner, tmp_path, storage):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        _import(db, owner.id, RUN, tmp_path, storage)

        assert _import(db, owner.id, RUN, tmp_path, storage)[0].id == tcx.id
        assert _import(db, owner.id, _RUN_TCX, tmp_path, storage)[0].id == tcx.id
        assert _count(db) == 1

    def test_a_fit_after_a_strava_activity_takes_the_files_name_and_description_and_moves_the_version(
        self, db, owner, tmp_path, storage, created_events
    ):
        other = make_user(db, timezone="UTC")
        db.commit()
        [expected] = _import(db, other.id, RUN, tmp_path, storage)
        expected_row = _row(db, expected.id)
        strava = ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                source=activity_contracts.ImportSource(channel="strava_sync", precedence=0),
                start=expected_row.start_time,
                end_time=expected_row.end_time,
                activity_type=activity_constants.ActivityType.RUN.stored,
                name="Strava's name",
                description="Strava's text",
                strava_activity_id=4242,
                calories=1,
            ),
            db,
        ).activity
        db.commit()
        _edit(db, strava.id, visibility=2, hide_map=True)
        version_before = _row(db, strava.id).version
        assert _row(db, strava.id).heart_rate_source is None

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        assert merged.id == strava.id
        assert _row(db, strava.id).heart_rate_source == activity_constants.HeartRateSource.WRIST.stored
        assert _count(db) == 2
        row = _row(db, strava.id)
        assert (row.name, row.description) == (expected_row.name, expected_row.description)
        assert row.version == version_before + 1, "a stale client write must be refused"
        assert (row.visibility, row.hide_map) == (2, True)
        assert _values(db, strava.id) == _values(db, expected.id)
        assert _kinds(db, strava.id) == [("file", 2), ("strava", 0)]
        assert row.strava_activity_id == 4242
        assert row.file_id is not None
        assert len(created_events) == 2

    def test_a_tcx_after_a_strava_activity_also_takes_the_text(self, db, owner, tmp_path, storage):
        other = make_user(db, timezone="UTC")
        db.commit()
        [expected] = _import(db, other.id, _RUN_TCX, tmp_path, storage)
        expected_row = _row(db, expected.id)
        strava = ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                source=activity_contracts.ImportSource(channel="strava_sync", precedence=0),
                start=expected_row.start_time,
                end_time=expected_row.end_time,
                activity_type=activity_constants.ActivityType.RUN.stored,
                name="Strava's name",
                strava_activity_id=4243,
            ),
            db,
        ).activity
        db.commit()

        _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        row = _row(db, strava.id)
        assert row.name == expected_row.name
        assert row.version == 2

    def test_an_activity_that_a_device_file_also_recorded_does_not_take_a_later_files_text(
        self, db, owner, tmp_path, storage
    ):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                source=activity_contracts.ImportSource(channel="strava_sync", precedence=0),
                start=_row(db, tcx.id).start_time,
                end_time=_row(db, tcx.id).end_time,
                activity_type=activity_constants.ActivityType.RUN.stored,
                strava_activity_id=4244,
            ),
            db,
        )
        db.commit()
        _edit(db, tcx.id, name="Mine")
        version = _row(db, tcx.id).version

        _import(db, owner.id, RUN, tmp_path, storage)

        assert (_row(db, tcx.id).name, _row(db, tcx.id).version) == ("Mine", version)

    def test_a_better_source_is_attached_to_a_trimmed_activity_and_keeps_its_file(self, db, owner, tmp_path, storage):
        [trimmed] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        file_id = _row(db, trimmed.id).file_id
        _edit(db, trimmed.id, trim_start_ms=60_000, trim_end_ms=120_000, distance=42.0)
        before = _values(db, trimmed.id)

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        # The retained file is the recording the trimmed values were computed from, so a better source is recorded as a
        # source only and the file stays: clearing the window re-derives the activity from it.
        assert merged.id == trimmed.id
        assert _values(db, trimmed.id) == before
        assert _row(db, trimmed.id).file_id == file_id
        assert _kinds(db, trimmed.id) == [("file", 1), ("file", 2)]


class TestAMultisportFile:
    def test_the_same_file_from_garmin_is_attached_to_the_group_by_its_parent(self, db, owner, tmp_path, storage):
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)
        rows_before = _count(db)

        [merged] = _import(
            db, owner.id, TRIATHLON, tmp_path, storage, source=ingestion_contracts.GarminSource(activity_id=777)
        )

        assert merged.id == parent.id
        assert _count(db) == rows_before
        assert _kinds(db, parent.id) == [("file", 2), ("garmin", 2)]

    @pytest.mark.parametrize(("leg_precedence", "recomputed"), [(2, False), (1, True)])
    def test_a_group_is_recomputed_only_while_no_leg_holds_a_source_as_good(
        self, db, owner, tmp_path, storage, leg_precedence, recomputed
    ):
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)
        group = [parent.id, *activity_integration.get_leg_ids_by_parent([parent.id], db)[parent.id]]
        db.execute(
            update(activity_models.ActivitySource)
            .where(activity_models.ActivitySource.activity_id.in_(group))
            .values(precedence=1)
        )
        db.execute(
            update(activity_models.ActivitySource)
            .where(activity_models.ActivitySource.activity_id == group[1])
            .values(precedence=leg_precedence)
        )
        db.commit()

        may = activity_integration.lock_for_recompute(parent.id, _row(db, parent.id).file_id, 2, db)

        assert may is recomputed


def _triathlon_legs(db: Session, tmp_path: Path, storage) -> list[activity_models.Activity]:
    """The legs the triathlon file gives, imported for another user, in start order."""
    other = make_user(db, timezone="UTC")
    db.commit()
    [parent] = _import(db, other.id, TRIATHLON, tmp_path, storage)
    db.expire_all()
    return list(
        db.scalars(
            select(activity_models.Activity)
            .where(activity_models.Activity.parent_activity_id == parent.id)
            .order_by(activity_models.Activity.start_time)
        )
    )


def _ride_like(db: Session, user_id: uuid.UUID, leg: activity_models.Activity, **fields: object):
    """A stand-alone activity of the effort a triathlon leg records, stored before the file."""
    result = ingestion_service.ingest(
        make_parsed_activity(
            user_id,
            start=leg.start_time,
            end_time=leg.end_time,
            activity_type=leg.activity_type,
            **fields,
        ),
        db,
    )
    db.commit()
    return result.activity


class TestAMultisportFileOfAnActivityStoredOnItsOwn:
    def test_a_strava_ride_becomes_the_bike_leg_and_takes_the_files_data_and_text(
        self, db, owner, tmp_path, storage, created_events
    ):
        legs = _triathlon_legs(db, tmp_path, storage)
        bike = legs[2]
        ride = _ride_like(
            db,
            owner.id,
            bike,
            name="Strava's ride",
            description="Strava's text",
            strava_activity_id=4250,
            calories=1,
        )
        _edit(db, ride.id, visibility=1, hide_map=True)
        created_events.clear()

        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)

        assert parent.id != ride.id
        row = _row(db, ride.id)
        assert row.parent_activity_id == parent.id
        assert (row.name, row.description) == (bike.name, bike.description)
        expected = _values(db, bike.id)
        assert _values(db, ride.id) == expected
        assert _kinds(db, ride.id) == [("file", 2), ("strava", 0)]
        assert row.strava_activity_id == 4250
        assert row.file_id is None
        assert not activity_integration.is_live_strava_activity(ride.id, db)
        assert row.visibility >= 1
        assert (_row(db, parent.id).visibility, _row(db, parent.id).hide_map, row.hide_map) == (
            row.visibility,
            True,
            True,
        )
        assert len(created_events) == 5, "the parent and the four new legs"
        assert _count(db) == 12

    def test_a_later_garmin_sync_of_the_same_file_stores_nothing(self, db, owner, tmp_path, storage):
        legs = _triathlon_legs(db, tmp_path, storage)
        _ride_like(db, owner.id, legs[2], strava_activity_id=4251)
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)
        rows_before = _count(db)

        [merged] = _import(
            db, owner.id, TRIATHLON, tmp_path, storage, source=ingestion_contracts.GarminSource(activity_id=778)
        )

        assert merged.id == parent.id
        assert _count(db) == rows_before

    def test_a_ride_of_unknown_origin_becomes_the_bike_leg_and_keeps_its_values(self, db, owner, tmp_path, storage):
        legs = _triathlon_legs(db, tmp_path, storage)
        ride = _ride_like(db, owner.id, legs[2], name="Mine", distance=1234)

        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)

        row = _row(db, ride.id)
        assert (row.parent_activity_id, row.name, row.distance) == (parent.id, "Mine", 1234)
        assert _kinds(db, ride.id) == [("file", 2), ("unknown", 2)]
