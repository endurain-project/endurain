"""A recording of the effort of a manual entry: a file replaces its numbers, a Strava sync leaves them."""

import shutil
import uuid
from pathlib import Path

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.manual_entry_service as manual_entry_service
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_ingestion.schema as ingestion_schema
from tests._factories.activities import make_parsed_activity
from tests._factories.reprocess import RUN
from tests._factories.users import make_user


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


def _import(db: Session, user_id: uuid.UUID, path: Path, tmp_path: Path, storage):
    staged = tmp_path / f"{uuid.uuid4().hex}{path.suffix}"
    shutil.copyfile(path, staged)
    created = pipeline_service.validate_prepare_and_store_file(
        user_id,
        str(staged),
        db,
        source=ingestion_contracts.UploadSource(),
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


def _manual_entry_of(db: Session, owner_id: uuid.UUID, recorded: activity_models.Activity):
    """Enter by hand an activity of the effort of ``recorded``, with numbers a recording would not repeat."""
    duration = int((recorded.end_time - recorded.start_time).total_seconds())
    entry = ingestion_schema.ManualActivityCreate(
        name="My run",
        activity_type=activity_constants.ActivityType.RUN,
        start_time=recorded.start_time,
        timezone="UTC",
        duration_seconds=duration,
        distance=7777,
        calories=123,
        description="My notes",
    )
    return manual_entry_service.create_manual_activity(owner_id, entry, db)


@pytest.fixture
def recorded(db, owner, tmp_path, storage):
    """A FIT run of another user, whose times and values the owner's manual entry is made to match."""
    other = make_user(db, timezone="UTC")
    db.commit()
    [expected] = _import(db, other.id, RUN, tmp_path, storage)
    return _row(db, expected.id)


class TestAFileOfTheSameEffort:
    def test_replaces_the_numbers_keeps_the_text_and_adds_the_file_source(self, db, owner, recorded, tmp_path, storage):
        manual = _manual_entry_of(db, owner.id, recorded)
        assert _kinds(db, manual.id) == [("manual", -1)]
        assert _row(db, manual.id).file_id is None

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        assert merged.id == manual.id
        row = _row(db, manual.id)
        assert (row.name, row.description) == ("My run", "My notes")
        assert row.distance == recorded.distance
        assert row.calories == recorded.calories
        assert row.average_hr == recorded.average_hr
        assert row.file_id is not None
        assert _kinds(db, manual.id) == [("file", 2), ("manual", -1)]
        assert (
            len(db.scalars(select(activity_models.Activity).where(activity_models.Activity.user_id == owner.id)).all())
            == 1
        )


class TestAStravaSyncOfTheSameEffort:
    def test_is_attached_and_the_manual_numbers_stay(self, db, owner, recorded):
        manual = _manual_entry_of(db, owner.id, recorded)

        stored = ingestion_service.store_parsed_activity(
            make_parsed_activity(
                owner.id,
                source=activity_contracts.ImportSource(channel="strava_sync", precedence=0),
                start=recorded.start_time,
                end_time=recorded.end_time,
                activity_type=activity_constants.ActivityType.RUN.stored,
                name="Strava's name",
                distance=10000,
                calories=999,
                strava_activity_id=5151,
            ),
            db,
        )
        db.commit()

        assert stored.id == manual.id
        row = _row(db, manual.id)
        assert (row.name, row.distance, row.calories) == ("My run", 7777, 123)
        assert _kinds(db, manual.id) == [("manual", -1), ("strava", 0)]
