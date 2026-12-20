"""Restoring an activity's original file fetched again from its provider: what it stores, regroups and refuses."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.computation as activities_computation
from tests._factories.ingestion import fit_file, retained_file, stored_bytes
from tests._factories.reprocess import RUN, TRIATHLON, degrade, import_fixture, import_legacy_legs, start_ordered
from tests._factories.users import make_user

_AREA = file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_CHANNEL = activity_constants.SOURCE_CHANNEL_GARMIN_SYNC
_Outcome = ingestion_constants.RestoreOutcome
_GARMIN_ID = "24846754341"


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


@pytest.fixture
def other(db: Session):
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _file_rows(db: Session) -> list[file_models.ActivityFile]:
    db.expire_all()
    return list(db.scalars(select(file_models.ActivityFile)).all())


def _file_row(db: Session, activity_id: uuid.UUID) -> file_models.ActivityFile:
    file_id = _row(db, activity_id).file_id
    assert file_id is not None
    return db.execute(select(file_models.ActivityFile).where(file_models.ActivityFile.id == file_id)).scalar_one()


def _drop_files(db: Session, activity_ids: list[uuid.UUID], storage) -> None:
    """Leave activities with no retained file at all: no row, no blob and no legacy copy."""
    db.expire_all()
    file_ids = [
        file_id
        for file_id in db.scalars(
            select(activity_models.Activity.file_id).where(activity_models.Activity.id.in_(activity_ids))
        )
        if file_id is not None
    ]
    rows = list(db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.id.in_(file_ids))))
    keys = [row.storage_key for row in rows]
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id.in_(activity_ids)).values(file_id=None)
    )
    db.execute(delete(file_models.ActivityFile).where(file_models.ActivityFile.id.in_(file_ids)))
    db.commit()
    for key in keys:
        storage.delete(_AREA, key)
    for activity_id in activity_ids:
        for extension in (".fit", ".gpx", ".tcx"):
            storage.delete(_AREA, f"processed/{activity_id}{extension}")


def _garmin_sources(db: Session, user_id: uuid.UUID, activity_ids: list[uuid.UUID]) -> None:
    """Give each activity the Garmin source of its session, as the Garmin sync stored legs before groups."""
    for activity_id in activity_ids:
        start = _row(db, activity_id).start_time
        db.execute(
            delete(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == activity_id)
        )
        db.add(
            activity_models.ActivitySource(
                activity_id=activity_id,
                user_id=user_id,
                kind="garmin",
                external_id=_GARMIN_ID,
                session_start=start,
                precedence=2,
            )
        )
    db.commit()


def _legs_of(db: Session, parent_id: uuid.UUID) -> list[uuid.UUID]:
    db.expire_all()
    return list(
        db.execute(
            select(activity_models.Activity.id)
            .where(activity_models.Activity.parent_activity_id == parent_id)
            .order_by(activity_models.Activity.start_time)
        ).scalars()
    )


def _staged(tmp_path: Path, data: bytes, extension: str = ".fit") -> str:
    path = tmp_path / f"{uuid.uuid4().hex}{extension}"
    path.write_bytes(data)
    return str(path)


def _restore(activity_id: uuid.UUID, path: str) -> ingestion_constants.RestoreOutcome:
    return ingestion_integration.restore_activity_file(activity_id, path, channel=_CHANNEL)


class TestAnActivityWithNoFile:
    def test_takes_the_file_and_is_recomputed_from_it(self, db, owner, other, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        [expected_id] = import_fixture(db, other.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)
        degrade(db, activity_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(analysis_version=activities_computation.ANALYSIS_VERSION)
        )
        db.commit()
        version = _row(db, activity_id).version

        outcome = _restore(activity_id, _staged(tmp_path, RUN.read_bytes()))

        assert outcome is _Outcome.RESTORED
        row = _row(db, activity_id)
        assert _file_row(db, activity_id).sha256 == hashlib.sha256(RUN.read_bytes()).hexdigest()
        assert retained_file(activity_id, storage) == (".fit", RUN.read_bytes())
        assert row.distance == _row(db, expected_id).distance
        assert row.analysis_version == activities_computation.ANALYSIS_VERSION
        assert row.version == version

    def test_a_file_that_does_not_record_it_is_refused_and_nothing_is_kept(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)

        outcome = _restore(activity_id, _staged(tmp_path, fit_file(start=datetime(2001, 1, 1, tzinfo=UTC))))

        assert outcome is _Outcome.NO_MATCH
        assert _row(db, activity_id).file_id is None
        assert _file_rows(db) == []

    def test_a_file_that_cannot_be_parsed_is_refused(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)

        outcome = _restore(activity_id, _staged(tmp_path, b"this is not a fit file at all"))

        assert outcome is _Outcome.NO_MATCH
        assert _row(db, activity_id).file_id is None
        assert _file_rows(db) == []

    def test_a_deleted_activity_has_changed(self, db, storage, tmp_path):
        assert _restore(uuid.uuid4(), _staged(tmp_path, RUN.read_bytes())) is _Outcome.CHANGED
        assert _file_rows(db) == []


class TestLegsStoredOnTheirOwnBeforeGroups:
    def test_end_under_one_multisport_parent_that_keeps_the_file(self, db, owner, storage, tmp_path, monkeypatch):
        legs = start_ordered(db, import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch))
        _drop_files(db, legs, storage)
        _garmin_sources(db, owner.id, legs)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id.in_(legs))
            .values(analysis_version=activities_computation.ANALYSIS_VERSION)
        )
        db.commit()

        outcome = _restore(legs[2], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.RESTORED
        parent_id = _row(db, legs[0]).parent_activity_id
        assert parent_id is not None
        assert _legs_of(db, parent_id) == legs
        parent = _row(db, parent_id)
        assert parent.activity_type == activity_constants.ActivityType.MULTISPORT.stored
        assert parent.garminconnect_activity_id == int(_GARMIN_ID)
        assert _file_row(db, parent_id).sha256 == hashlib.sha256(TRIATHLON.read_bytes()).hexdigest()
        assert retained_file(parent_id, storage) == (".fit", TRIATHLON.read_bytes())
        assert all(_row(db, leg).file_id is None for leg in legs)

    def test_are_not_grouped_with_an_activity_of_another_provider_recording(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = start_ordered(db, import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch))
        _drop_files(db, legs, storage)
        _garmin_sources(db, owner.id, legs[1:])

        outcome = _restore(legs[2], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.RESTORED
        assert {_row(db, leg).parent_activity_id for leg in legs} == {None}
        assert _row(db, legs[2]).file_id is not None


class TestAFileRowWhoseBlobIsGone:
    def test_the_same_bytes_are_written_back_under_the_row(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        row = _file_row(db, activity_id)
        storage.delete(_AREA, row.storage_key)
        updated_at = _row(db, activity_id).updated_at

        outcome = _restore(activity_id, _staged(tmp_path, RUN.read_bytes()))

        assert outcome is _Outcome.RESTORED
        assert [file.id for file in _file_rows(db)] == [row.id]
        assert stored_bytes(storage, row.storage_key) == RUN.read_bytes()
        assert _row(db, activity_id).updated_at == updated_at

    def test_other_bytes_replace_the_row_and_recompute_the_activity(self, db, owner, storage, tmp_path):
        start = datetime(2024, 5, 1, 7, 0, tzinfo=UTC)
        [activity_id] = import_fixture(
            db, owner.id, _fixture(tmp_path, fit_file(start=start, points=20)), tmp_path, storage
        )
        old = _file_row(db, activity_id)
        old_id = old.id
        storage.delete(_AREA, old.storage_key)
        longer = fit_file(start=start, points=40)

        outcome = _restore(activity_id, _staged(tmp_path, longer))

        assert outcome is _Outcome.RESTORED
        new = _file_row(db, activity_id)
        assert new.id != old_id
        assert new.sha256 == hashlib.sha256(longer).hexdigest()
        assert [file.id for file in _file_rows(db)] == [new.id]
        assert retained_file(activity_id, storage) == (".fit", longer)
        assert _row(db, activity_id).end_time - start == timedelta(seconds=30 * 39)


class TestAnActivityWhoseFileIsThere:
    def test_is_left_as_it_is(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        row = _file_row(db, activity_id)
        updated_at = _row(db, activity_id).updated_at

        outcome = _restore(activity_id, _staged(tmp_path, fit_file()))

        assert outcome is _Outcome.PRESENT
        assert [file.id for file in _file_rows(db)] == [row.id]
        assert _row(db, activity_id).updated_at == updated_at


class TestALeg:
    def test_has_changed_as_its_file_is_its_multisport_activitys(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        leg = _legs_of(db, parent_id)[0]

        assert _restore(leg, _staged(tmp_path, TRIATHLON.read_bytes())) is _Outcome.CHANGED


def _fixture(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / f"{uuid.uuid4().hex}.fit"
    path.write_bytes(data)
    return path
