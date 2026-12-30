"""Best efforts follow the samples through the real write paths: upload, reprocess, recompute, and the deletions."""

import shutil
import uuid
from pathlib import Path

import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import modules.activities.activity.service as activity_service
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.migration_service as ingestion_migration
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_streams.best_efforts as streams_best_efforts
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.models as streams_models
import modules.users.users.constants as users_constants
import modules.users.users.crud as users_crud
import modules.users.users.deletion_job_service as users_deletion_job_service
import modules.users.users.deletion_state_store as users_deletion_state_store
import modules.users.users.events as users_events
from tests._factories.reprocess import FIXTURES, RUN, degrade, import_fixture
from tests._factories.users import make_user

_RUN_TCX = FIXTURES / "outdoor_run" / "activity_24273515840.tcx"
_Kind = activity_streams_constants.EffortKind
#: What the outdoor run's 4.6 km with a power meter hold.
_RUN_KINDS = [
    _Kind.DISTANCE_400M,
    _Kind.DISTANCE_1K,
    _Kind.DISTANCE_1MILE,
    _Kind.POWER_5S,
    _Kind.POWER_1MIN,
    _Kind.POWER_5MIN,
    _Kind.POWER_20MIN,
]
#: An effort no recording holds, to see that a write replaces what is stored.
_STALE = 1.0


@pytest.fixture
def platform(_publish_local_platform):
    return _publish_local_platform


@pytest.fixture
def storage(platform):
    return platform.storage


@pytest.fixture
def isolation():
    return platform_runtime.get_active_platform().isolation


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


def _import(db: Session, user_id: uuid.UUID, path: Path, tmp_path: Path, storage) -> uuid.UUID:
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
    [activity] = created.activities
    return activity.id


def _stored(db: Session, activity_id: uuid.UUID) -> dict[activity_streams_constants.EffortKind, float]:
    """The stored efforts of an activity, value by kind."""
    db.expire_all()
    efforts = streams_models.ActivityBestEffort
    rows = db.execute(
        sa.select(efforts.kind, efforts.value).where(efforts.activity_id == activity_id).order_by(efforts.kind)
    )
    return {_Kind.from_stored(kind): value for kind, value in rows}


def _of_the_stored_samples(db: Session, activity_id: uuid.UUID) -> dict[activity_streams_constants.EffortKind, object]:
    """What the samples as stored hold, to the precision their 32-bit columns keep."""
    samples = streams_crud.get_activity_samples(activity_id, db)
    assert samples is not None
    return {
        effort.kind: pytest.approx(effort.value, rel=1e-4) for effort in streams_best_efforts.best_efforts_of(samples)
    }


def _make_stale(db: Session, activity_id: uuid.UUID) -> None:
    efforts = streams_models.ActivityBestEffort
    db.execute(sa.update(efforts).where(efforts.activity_id == activity_id).values(value=_STALE))
    db.commit()


def _count(db: Session) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityBestEffort))


class TestAnUpload:
    def test_stores_the_best_efforts_of_the_file(self, db, owner, tmp_path, storage):
        activity_id = _import(db, owner.id, RUN, tmp_path, storage)

        stored = _stored(db, activity_id)

        assert list(stored) == _RUN_KINDS
        assert stored == _of_the_stored_samples(db, activity_id)


class TestAReprocess:
    def test_replaces_the_best_efforts_with_those_of_the_new_samples(self, db, owner, tmp_path, storage, isolation):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _make_stale(db, activity_id)
        degrade(db, activity_id)

        ingestion_migration.reprocess_activity(activity_id, storage, isolation)

        stored = _stored(db, activity_id)
        assert list(stored) == _RUN_KINDS
        assert stored == _of_the_stored_samples(db, activity_id)


class TestARecomputeFromABetterSource:
    def test_replaces_the_best_efforts_with_those_of_the_better_recording(self, db, owner, tmp_path, storage):
        activity_id = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
        _make_stale(db, activity_id)

        assert _import(db, owner.id, RUN, tmp_path, storage) == activity_id

        stored = _stored(db, activity_id)
        assert list(stored) == _RUN_KINDS
        assert stored == _of_the_stored_samples(db, activity_id)


class TestDeleting:
    def test_an_activity_deletes_its_best_efforts(self, db, owner, tmp_path, storage):
        activity_id = _import(db, owner.id, RUN, tmp_path, storage)
        assert _count(db) == len(_RUN_KINDS)

        activity_service.delete_activity(activity_id, owner.id, db, if_match="*")

        assert _count(db) == 0

    def test_a_user_deletes_their_best_efforts(self, committed_sessions, platform, tmp_path, storage):
        with committed_sessions() as db:
            user = make_user(db, timezone="Europe/Lisbon")
            db.commit()
            _import(db, user.id, RUN, tmp_path, storage)
            assert _count(db) == len(_RUN_KINDS)
            users_crud.stage_deletion_request(user.id, db)
            db.commit()
        states = users_deletion_state_store.UserDeletionStateStore(platform.state)
        job = states.begin(user.id, users_constants.DeletionKind.ACCOUNT, conflict="held", owner_id=user.id)

        users_deletion_job_service.run_deletion(
            users_events.DeletionRequestedPayload(user_id=user.id, job_id=job.id),
            states,
            storage,
            platform.mail,
            first_pass=False,
        )

        with committed_sessions() as db:
            assert _count(db) == 0
