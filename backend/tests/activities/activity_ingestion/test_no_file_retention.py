"""With the server set to keep no original files, an import stores none and a recompute drops the one it replaces."""

import shutil
import uuid
from pathlib import Path

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
from tests._factories.reprocess import FIXTURES, RUN
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_RUN_TCX = FIXTURES / "outdoor_run" / "activity_24273515840.tcx"


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


@pytest.fixture
def keeps_no_files(db: Session) -> None:
    edit_server_settings(db, activity_file_retention="none")
    db.commit()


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


def _activity(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _file_rows(db: Session) -> list[file_models.ActivityFile]:
    return list(db.scalars(select(file_models.ActivityFile)))


@pytest.mark.usefixtures("keeps_no_files")
def test_an_import_stores_no_file_row_and_no_blob(db, owner, tmp_path, storage):
    [created] = _import(db, owner.id, RUN, tmp_path, storage)

    assert _activity(db, created.id).file_id is None
    assert _file_rows(db) == []
    assert list(storage.list_keys("activity_files", "files/")) == []


@pytest.mark.usefixtures("keeps_no_files")
def test_the_same_file_again_is_still_recognised_and_stores_nothing(db, owner, tmp_path, storage):
    [first] = _import(db, owner.id, RUN, tmp_path, storage)

    [again] = _import(db, owner.id, RUN, tmp_path, storage)

    assert again.id == first.id
    assert [source.file_sha256 is not None for source in _activity(db, first.id).sources] == [True]
    assert _file_rows(db) == []


def test_a_better_source_recomputes_an_activity_whose_file_is_not_kept_and_drops_the_file_it_had(
    db, owner, tmp_path, storage
):
    [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)
    assert _activity(db, tcx.id).file_id is not None
    edit_server_settings(db, activity_file_retention="none")
    db.commit()

    [merged] = _import(db, owner.id, RUN, tmp_path, storage)

    assert merged.id == tcx.id
    assert _activity(db, tcx.id).file_id is None
    assert _file_rows(db) == []
    assert list(storage.list_keys("activity_files", "files/")) == []
