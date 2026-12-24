"""An importer's linked sources: identities the recording also has, stored on the activity it ends in."""

import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
from tests._factories.activities import DEFAULT_START, make_activity_at, make_parsed_activity
from tests._factories.reprocess import FIXTURES, RUN, TRIATHLON
from tests._factories.users import make_user

_RUN_TCX = FIXTURES / "outdoor_run" / "activity_24273515840.tcx"
_RIDE_GPX = FIXTURES / "outdoor_ride" / "activity_15234112254.gpx"
_STRAVA_BULK = ("strava", "123", None, None, 0, "bulk_import")


@dataclass(frozen=True)
class _ListedSource(ingestion_contracts.BulkImportSource):
    """A bulk import whose manifest lists every file under one Strava activity."""

    strava_activity_id: str | None = "123"

    def metadata_for(
        self, file_base_name: str, activity: activity_contracts.ActivityCore
    ) -> ingestion_contracts.BulkImportMetadata:
        return ingestion_contracts.BulkImportMetadata(strava_activity_id=self.strava_activity_id)


@dataclass(frozen=True)
class _GarminListedSource(ingestion_contracts.BulkImportSource):
    """A bulk import whose manifest lists every activity under one Garmin Connect activity, and records the starts."""

    garmin_activity_id: str = "4242"
    starts: list[datetime] = field(default_factory=list)

    def metadata_for(
        self, file_base_name: str, activity: activity_contracts.ActivityCore
    ) -> ingestion_contracts.BulkImportMetadata:
        self.starts.append(activity.start_time)
        return ingestion_contracts.BulkImportMetadata(garmin_activity_id=self.garmin_activity_id)


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="UTC")
    db.commit()
    return user


def _import(db: Session, user_id: uuid.UUID, path: Path, tmp_path: Path, storage, source=None):
    staged = tmp_path / f"{uuid.uuid4().hex}{path.suffix}"
    shutil.copyfile(path, staged)
    created = pipeline_service.validate_prepare_and_store_file(
        user_id,
        str(staged),
        db,
        source=source or _ListedSource(),
        storage=storage,
        isolation=platform_runtime.get_active_platform().isolation,
    )
    db.commit()
    assert created
    return created.activities


def _sources(db: Session, activity_id: uuid.UUID) -> list[tuple]:
    db.expire_all()
    rows = db.scalars(
        select(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == activity_id)
    )
    return sorted(
        ((row.kind, row.external_id, row.file_sha256, row.session_start, row.precedence, row.channel) for row in rows),
        key=str,
    )


def _strava(db: Session, activity_id: uuid.UUID) -> list[tuple]:
    return [source for source in _sources(db, activity_id) if source[0] == "strava"]


def _garmin(db: Session, activity_id: uuid.UUID) -> list[tuple]:
    return [source for source in _sources(db, activity_id) if source[0] == "garmin"]


def _count(db: Session) -> int:
    return len(db.scalars(select(activity_models.Activity.id)).all())


class TestAFileOfALinkedImport:
    def test_a_new_activity_stores_the_linked_source_beside_its_file_source(self, db, owner, tmp_path, storage):
        [created] = _import(db, owner.id, RUN, tmp_path, storage)

        sources = _sources(db, created.id)

        assert [source[0] for source in sources] == ["file", "strava"]
        assert _strava(db, created.id) == [_STRAVA_BULK]
        assert db.get(activity_models.Activity, created.id).strava_activity_id == 123

    def test_an_import_without_a_linked_identity_stores_only_its_file(self, db, owner, tmp_path, storage):
        [created] = _import(db, owner.id, RUN, tmp_path, storage, source=_ListedSource(strava_activity_id=None))

        assert [source[0] for source in _sources(db, created.id)] == ["file"]

    def test_a_recording_attached_to_an_existing_activity_gives_it_the_linked_source(
        self, db, owner, tmp_path, storage
    ):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage, source=ingestion_contracts.UploadSource())
        assert _strava(db, fit.id) == []

        [merged] = _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        assert merged.id == fit.id
        assert _count(db) == 1
        assert _strava(db, fit.id) == [_STRAVA_BULK]
        assert [source[0] for source in _sources(db, fit.id)] == ["file", "file", "strava"]

    def test_an_activity_a_strava_sync_stored_takes_the_file_and_the_linked_source_beside_its_own(
        self, db, owner, tmp_path, storage
    ):
        other = make_user(db, timezone="UTC")
        db.commit()
        [expected] = _import(db, other.id, RUN, tmp_path, storage)
        synced = ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                strava_activity_id=55,
                start=expected.start_time,
                end_time=expected.end_time,
                activity_type=expected.activity_type.stored,
                source=activity_contracts.ImportSource(
                    channel=activity_constants.SOURCE_CHANNEL_STRAVA_SYNC,
                    precedence=activity_constants.SOURCE_PRECEDENCE_API,
                ),
            ),
            db,
        ).activity
        db.commit()

        [merged] = _import(db, owner.id, RUN, tmp_path, storage)

        assert merged.id == synced.id
        assert _count(db) == 2
        assert _strava(db, synced.id) == [
            ("strava", "123", None, None, 0, "bulk_import"),
            ("strava", "55", None, None, 0, "strava_sync"),
        ]
        assert [source[0] for source in _sources(db, synced.id)].count("file") == 1
        assert not activity_integration.is_live_strava_activity(synced.id, db), "its file keeps it yours"

    def test_a_better_source_that_recomputes_the_activity_leaves_the_linked_source_on_it(
        self, db, owner, tmp_path, storage
    ):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage, source=_ListedSource(strava_activity_id=None))

        [recomputed] = _import(db, owner.id, RUN, tmp_path, storage)

        assert recomputed.id == tcx.id
        assert _count(db) == 1
        assert [source[0] for source in _sources(db, tcx.id)] == ["file", "file", "strava"]
        assert _strava(db, tcx.id) == [_STRAVA_BULK]

    def test_the_activity_a_recording_ends_in_is_stamped_updated_when_a_source_is_added(
        self, db, owner, tmp_path, storage
    ):
        [fit] = _import(db, owner.id, RUN, tmp_path, storage, source=ingestion_contracts.UploadSource())
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == fit.id)
            .values(updated_at=DEFAULT_START)
        )
        db.commit()

        _import(db, owner.id, _RUN_TCX, tmp_path, storage)

        row = db.get(activity_models.Activity, fit.id)
        db.refresh(row)
        assert row.updated_at > DEFAULT_START
        assert row.version == 1

    def test_an_identity_the_user_holds_is_left_where_it_is(self, db, owner, tmp_path, storage):
        [first] = _import(db, owner.id, RUN, tmp_path, storage)

        [other] = _import(db, owner.id, _RIDE_GPX, tmp_path, storage)

        assert other.id != first.id
        assert _count(db) == 2
        assert _strava(db, first.id) == [_STRAVA_BULK]
        assert _strava(db, other.id) == []

    def test_the_same_file_again_is_a_no_op(self, db, owner, tmp_path, storage):
        [first] = _import(db, owner.id, RUN, tmp_path, storage)

        [again] = _import(db, owner.id, RUN, tmp_path, storage)

        assert again.id == first.id
        assert [source[0] for source in _sources(db, first.id)] == ["file", "strava"]

    def test_another_users_identity_is_a_different_source(self, db, owner, tmp_path, storage):
        other = make_user(db, timezone="UTC")
        db.commit()
        [mine] = _import(db, owner.id, RUN, tmp_path, storage)

        [theirs] = _import(db, other.id, RUN, tmp_path, storage)

        assert _strava(db, mine.id) == [_STRAVA_BULK]
        assert _strava(db, theirs.id) == [_STRAVA_BULK]

    def test_a_multisport_file_links_the_source_to_the_parent_only(self, db, owner, tmp_path, storage):
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage)

        assert _strava(db, parent.id) == [_STRAVA_BULK]
        legs = db.scalars(
            select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id == parent.id)
        ).all()
        assert legs
        assert all(_strava(db, leg_id) == [] for leg_id in legs)

    def test_a_multisport_file_imported_again_adds_its_new_linked_identity_to_the_parent(
        self, db, owner, tmp_path, storage
    ):
        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage, source=_ListedSource(strava_activity_id="9"))

        [again] = _import(db, owner.id, TRIATHLON, tmp_path, storage, source=_ListedSource(strava_activity_id="10"))

        assert again.id == parent.id
        assert [source[3:] for source in _strava(db, parent.id)] == [(None, 0, "bulk_import")] * 2
        assert sorted(source[1] for source in _strava(db, parent.id)) == ["10", "9"]


class TestAGarminIdOfALinkedImport:
    def test_the_manifest_is_asked_about_each_activity_with_its_start(self, db, owner, tmp_path, storage):
        source = _GarminListedSource()

        [created] = _import(db, owner.id, RUN, tmp_path, storage, source=source)

        assert source.starts == [created.start_time]

    def test_it_is_stored_at_the_recordings_start_in_whole_seconds_as_a_garmin_sync_stores_it(
        self, db, owner, tmp_path, storage
    ):
        [created] = _import(db, owner.id, RUN, tmp_path, storage, source=_GarminListedSource())

        assert _garmin(db, created.id) == [
            ("garmin", "4242", None, created.start_time.replace(microsecond=0), 2, "bulk_import")
        ]
        assert db.get(activity_models.Activity, created.id).garminconnect_activity_id == 4242

    def test_a_garmin_sync_of_the_same_activity_finds_the_activity_it_imported(self, db, owner, tmp_path, storage):
        [created] = _import(db, owner.id, RUN, tmp_path, storage, source=_GarminListedSource())

        synced = ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                garminconnect_activity_id=4242,
                start=created.start_time,
                end_time=created.end_time,
                activity_type=created.activity_type.stored,
                source=activity_contracts.ImportSource(channel=activity_constants.SOURCE_CHANNEL_GARMIN_SYNC),
            ),
            db,
        )
        db.commit()

        assert synced.outcome is activity_contracts.IngestOutcome.EXISTING
        assert synced.activity.id == created.id
        assert _count(db) == 1
        assert len(_garmin(db, created.id)) == 1

    def test_it_ranks_with_the_file_it_names_so_a_better_file_later_still_recomputes_the_activity(
        self, db, owner, tmp_path, storage
    ):
        [tcx] = _import(db, owner.id, _RUN_TCX, tmp_path, storage, source=_GarminListedSource())

        assert [source[4] for source in _garmin(db, tcx.id)] == [1]
        assert activity_source_crud.best_precedence(tcx.id, db) == 1

    def test_a_multisport_file_links_it_to_the_parent_as_the_whole_file(self, db, owner, tmp_path, storage):
        source = _GarminListedSource()

        [parent] = _import(db, owner.id, TRIATHLON, tmp_path, storage, source=source)

        assert source.starts == [parent.start_time], "the parent is asked about, not its legs"
        assert _garmin(db, parent.id) == [("garmin", "4242", None, None, 2, "bulk_import")]
        legs = db.scalars(
            select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id == parent.id)
        ).all()
        assert legs
        assert all(_garmin(db, leg_id) == [] for leg_id in legs)


class TestTheCore:
    def test_a_recording_that_ends_in_several_stored_activities_has_no_one_to_link_to(self, db, owner):
        first = make_activity_at(db, owner.id, DEFAULT_START)
        second = make_activity_at(db, owner.id, DEFAULT_START)
        linked = activity_contracts.NewSource(
            kind="strava",
            external_id="77",
            file_sha256=None,
            session_start=None,
            precedence=0,
            channel="bulk_import",
        )
        parsed = make_parsed_activity(
            owner.id, source=activity_contracts.ImportSource(channel="bulk_import", linked_sources=(linked,))
        )
        result = activity_contracts.IngestResult([first, second], activity_contracts.IngestOutcome.EXISTING)

        ingestion_service.stage_linked_sources(parsed, result, db)

        assert _strava(db, first.id) == [] and _strava(db, second.id) == []

    def test_an_outcome_stores_the_linked_sources_of_a_recording_with_no_file_hash(self, db, owner):
        linked = activity_contracts.NewSource(
            kind="strava",
            external_id="78",
            file_sha256=None,
            session_start=None,
            precedence=0,
            channel="bulk_import",
        )

        result = ingestion_service.ingest(
            make_parsed_activity(
                owner.id,
                source=activity_contracts.ImportSource(
                    channel="bulk_import", content_hash="a" * 64, linked_sources=(linked,)
                ),
            ),
            db,
        )

        assert result.outcome is activity_contracts.IngestOutcome.CREATED
        assert [source[:2] for source in _strava(db, result.activity.id)] == [("strava", "78")]
