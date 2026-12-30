"""A bulk import records each activity, gear and component it touched, with what it did to it."""

import shutil
import uuid
from datetime import UTC, datetime

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select

import core.config as core_config
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.crud as ingestion_crud
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
from tests._factories.garmin import activity_gpx
from tests._factories.ingestion import activities_of, archive_of, queued_events, stage_job
from tests._factories.reprocess import FIXTURES, RUN, TRIATHLON
from tests._factories.users import make_user
from tests.activities.activity_ingestion.test_bulk_import import _handler
from tests.activities.activity_ingestion.test_effort_merge import _ride_like, _triathlon_legs
from tests.activities.activity_ingestion.test_fileless_import import _entry, _ListedSource

_BULK = f"{core_config.ROOT_PATH}/activities/bulk-import"
_RUN_TCX = FIXTURES / "outdoor_run" / "activity_24273515840.tcx"
_START = datetime(2026, 3, 1, 8, tzinfo=UTC)


@pytest.fixture
def owner(db):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


@pytest.fixture
def job_id(db, owner) -> uuid.UUID:
    return stage_job(db, owner.id, kind=ingestion_constants.IngestionJobKind.BULK_IMPORT, status="completed").id


def _items(db) -> list[tuple[uuid.UUID | None, str]]:
    db.expire_all()
    items = ingestion_models.ActivityIngestionJobItem
    return [(row.activity_id, row.outcome) for row in db.scalars(select(items).order_by(items.id))]


def _import(db, user_id, path, tmp_path, storage, job_id):
    staged = tmp_path / f"{uuid.uuid4().hex}{path.suffix}"
    shutil.copyfile(path, staged)
    stored = pipeline_service.validate_prepare_and_store_file(
        user_id,
        str(staged),
        db,
        source=ingestion_contracts.BulkImportSource(user_id=user_id, job_id=job_id),
        storage=storage,
        isolation=platform_runtime.get_active_platform().isolation,
    )
    return stored.activities


class TestWhatAFileDid:
    def test_a_new_activity_is_created(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, RUN, tmp_path, storage, job_id)

        assert _items(db) == [(activity.id, "created")]

    def test_a_file_already_stored_records_nothing(self, db, owner, job_id, tmp_path, storage):
        _import(db, owner.id, RUN, tmp_path, storage, job_id)
        later = stage_job(db, owner.id, kind=ingestion_constants.IngestionJobKind.BULK_IMPORT, status="completed").id

        _import(db, owner.id, RUN, tmp_path, storage, later)

        assert len(_items(db)) == 1

    def test_a_worse_recording_of_a_stored_activity_is_attached(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, RUN, tmp_path, storage, None)

        _import(db, owner.id, _RUN_TCX, tmp_path, storage, job_id)

        assert _items(db) == [(activity.id, "attached")]

    def test_a_better_recording_of_a_stored_activity_replaces_its_data(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, _RUN_TCX, tmp_path, storage, None)

        _import(db, owner.id, RUN, tmp_path, storage, job_id)

        assert _items(db) == [(activity.id, "replaced")]

    def test_an_activity_the_same_import_meets_again_stays_created(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, _RUN_TCX, tmp_path, storage, job_id)

        _import(db, owner.id, RUN, tmp_path, storage, job_id)

        assert _items(db) == [(activity.id, "created")]

    def test_a_multisport_file_records_its_parent_alone(self, db, owner, job_id, tmp_path, storage):
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage, job_id)

        assert _items(db) == [(parent.id, "created")]

    def test_a_multisport_file_around_a_stored_activity_is_regrouped(self, db, owner, job_id, tmp_path, storage):
        legs = _triathlon_legs(db, tmp_path, storage)
        ride = _ride_like(db, owner.id, legs[2], strava_activity_id=4250)

        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage, job_id)

        assert dict(_items(db)) == {parent.id: "regrouped", ride.id: "replaced"}

    def test_a_manifest_entry_without_a_file_is_created(self, db, owner, job_id):
        source = _ListedSource(user_id=owner.id, job_id=job_id, entries={"manifest:1": _entry(owner.id, 1)})

        stored = pipeline_service.store_fileless_entry(owner.id, "manifest:1", db, source=source)

        assert _items(db) == [(stored.activities[0].id, "created")]


class TestTheRows:
    def test_deleting_the_activity_removes_its_item(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, RUN, tmp_path, storage, job_id)

        db.delete(db.get(activity_models.Activity, activity.id))
        db.commit()

        assert _items(db) == []

    def test_deleting_the_job_removes_its_items_and_keeps_the_activity(self, db, owner, job_id, tmp_path, storage):
        [activity] = _import(db, owner.id, RUN, tmp_path, storage, job_id)

        db.delete(db.get(ingestion_models.ActivityIngestionJob, job_id))
        db.commit()

        assert _items(db) == []
        assert db.get(activity_models.Activity, activity.id) is not None


class TestAnImport:
    def test_every_activity_of_the_archive_is_recorded_on_its_job(self, make_signed_in, pool, committed_sessions):
        me = make_signed_in()
        members = {
            "a.gpx": activity_gpx(start=_START, name="A"),
            "b.gpx": activity_gpx(start=_START.replace(day=2), name="B"),
        }

        response = me.client.post(_BULK, files={"file": ("export.zip", archive_of(members))})
        pool.drain()

        with committed_sessions() as db:
            rows = db.scalars(select(ingestion_models.ActivityIngestionJobItem)).all()
            assert {str(row.job_id) for row in rows} == {response.json()["id"]}
            assert {row.activity_id for row in rows} == {a.id for a in activities_of(committed_sessions, me.user.id)}

    def test_a_batch_that_dies_after_storing_a_file_still_knows_it_created_the_activity(
        self, make_signed_in, durable_jobs, committed_sessions, monkeypatch
    ):
        me = make_signed_in()
        archive = archive_of({"a.gpx": activity_gpx(start=_START, name="A")})
        me.client.post(_BULK, files={"file": ("export.zip", archive)})
        [event] = queued_events(committed_sessions)
        with monkeypatch.context() as crash:
            crash.setattr(ingestion_crud, "mark_bulk_completed", _die)
            with pytest.raises(RuntimeError):
                _handler()(event)

        _handler()(event)

        with committed_sessions() as db:
            [(activity_id, outcome)] = _items(db)
        [activity] = activities_of(committed_sessions, me.user.id)
        assert (activity_id, outcome) == (activity.id, "created")


def _die(*_args, **_kwargs):
    raise RuntimeError("the worker died")
