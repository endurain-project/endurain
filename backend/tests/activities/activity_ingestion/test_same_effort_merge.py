"""Merging a user's activities of one effort that were stored apart before v0.22 matched recordings at ingestion."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

import core.database as core_database
import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.merge_service as activity_ingestion_merge_service
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.crud as activity_media_crud
import modules.activities.activity_media.models as activity_media_models
import modules.activities.activity_media.service as activity_media_service
from tests._factories.activities import TRIATHLON_LEGS, make_activity_at, make_multisport
from tests._factories.gears import make_gear
from tests._factories.users import audit_rows_of, make_user

_Type = activity_constants.ActivityType
_Visibility = activity_constants.ActivityVisibility
_START = datetime(2026, 12, 5, 19, 15, 25, tzinfo=UTC)
_MEDIA_AREA = activity_media_constants.MEDIA_STORAGE_AREA


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def published(_publish_local_platform) -> dict[str, list]:
    delivered: dict[str, list] = {}
    for event_type in (activity_events.ACTIVITY_UPDATED, activity_events.ACTIVITY_DELETED):
        delivered[event_type] = []
        _publish_local_platform.events.subscribe(event_type, delivered[event_type].append)
    return delivered


def _garmin(external_id: str = "25303695872") -> activity_contracts.NewSource:
    return activity_contracts.NewSource(
        "garmin",
        external_id,
        None,
        _START.replace(second=26),
        activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
        activity_constants.SOURCE_CHANNEL_GARMIN_SYNC,
    )


def _gpx(content_hash: str = "1" * 64) -> activity_contracts.NewSource:
    return activity_contracts.NewSource("file", None, content_hash, _START, 1, activity_constants.SOURCE_CHANNEL_UPLOAD)


def _strava(external_id: str = "9") -> activity_contracts.NewSource:
    return activity_contracts.NewSource(
        "strava", external_id, None, None, 0, activity_constants.SOURCE_CHANNEL_STRAVA_SYNC
    )


def _run(db, owner, source, *, start=_START, minutes=58, **fields):
    return make_activity_at(db, owner.id, start, duration=timedelta(minutes=minutes), source=source, **fields)


def _merge(owner, storage) -> activity_ingestion_migration.MergeCounts:
    return activity_ingestion_migration.merge_same_efforts(owner.id, storage)


def _activities(db: Session, owner) -> dict[uuid.UUID, activity_models.Activity]:
    db.expire_all()
    rows = db.scalars(select(activity_models.Activity).where(activity_models.Activity.user_id == owner.id)).all()
    return {row.id: row for row in rows}


def _sources(row: activity_models.Activity) -> list[tuple[str, str | None]]:
    return sorted((source.kind, source.external_id or source.file_sha256) for source in row.sources)


def _stored_before(db: Session, activity_id: uuid.UUID, created_at: datetime) -> None:
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(created_at=created_at)
    )
    db.flush()


def _set(db: Session, activity_id: uuid.UUID, *, gear_ids: list[uuid.UUID] | None = None, **values: object) -> None:
    db.execute(update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(**values))
    if gear_ids is not None:
        db.get_one(activity_models.Activity, activity_id).gear_ids = gear_ids
    db.flush()


def _photo(db: Session, storage, activity_id: uuid.UUID, suffix: str, data: bytes) -> None:
    key = activity_media_service.media_key(activity_id, suffix)
    storage.save(_MEDIA_AREA, key, data)
    db.add(
        activity_media_models.ActivityMedia(
            activity_id=activity_id, media_path=key, media_type=1, content_hash=hashlib.sha256(data).hexdigest()
        )
    )
    db.flush()


def _photos(db: Session, storage) -> list[tuple[uuid.UUID, bytes]]:
    """List every photo record as its activity and the bytes its key holds, by bytes."""
    db.expire_all()
    rows = db.scalars(select(activity_media_models.ActivityMedia)).all()
    return sorted(((row.activity_id, storage.get(_MEDIA_AREA, row.media_path)) for row in rows), key=lambda r: r[1])


class TestThePairOfOneRun:
    def test_a_garmin_sync_and_a_gpx_upload_of_one_run_become_the_garmin_activity_with_both_sources(
        self, db, owner, storage
    ):
        garmin = _run(db, owner, _garmin(), start=_START + timedelta(seconds=1), minutes=58, name="Ourém 2026")
        gpx = _run(db, owner, _gpx(), minutes=58.5, name="run")

        counts = _merge(owner, storage)

        activities = _activities(db, owner)
        assert list(activities) == [garmin.id]
        assert activities[garmin.id].name == "Ourém 2026"
        assert _sources(activities[garmin.id]) == [("file", "1" * 64), ("garmin", "25303695872")]
        assert (counts.merged, counts.conflicts, counts.unmovable) == (1, 0, 0)
        assert gpx.id not in activities

    def test_the_merged_activity_leaves_a_tombstone_and_its_deletion_is_published(self, db, owner, storage, published):
        _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())

        _merge(owner, storage)

        tombstones = db.scalars(select(activity_models.ActivityDeletion.record_id)).all()
        assert gpx.id in tombstones
        assert [event.payload["activity_id"] for event in published[activity_events.ACTIVITY_DELETED]] == [str(gpx.id)]

    def test_a_second_upload_of_the_merged_file_is_then_the_same_recording(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        _run(db, owner, _gpx())
        _merge(owner, storage)

        row = db.scalars(
            select(activity_models.ActivitySource).where(activity_models.ActivitySource.file_sha256 == "1" * 64)
        ).one()

        assert row.activity_id == garmin.id

    def test_a_second_merge_changes_nothing(self, db, owner, storage):
        _run(db, owner, _garmin())
        _run(db, owner, _gpx())
        _merge(owner, storage)
        before = {activity_id: _sources(row) for activity_id, row in _activities(db, owner).items()}

        counts = _merge(owner, storage)

        assert counts == activity_ingestion_migration.MergeCounts()
        assert {activity_id: _sources(row) for activity_id, row in _activities(db, owner).items()} == before


class TestWhichActivityIsKept:
    def test_the_better_source_is_kept_whichever_was_stored_first(self, db, owner, storage):
        gpx = _run(db, owner, _gpx())
        garmin = _run(db, owner, _garmin())
        _stored_before(db, gpx.id, _START - timedelta(days=1))

        _merge(owner, storage)

        assert list(_activities(db, owner)) == [garmin.id]

    def test_between_equal_sources_a_visible_activity_is_kept_before_a_hidden_one(self, db, owner, storage):
        hidden = _run(db, owner, _gpx("1" * 64), is_hidden=True)
        visible = _run(db, owner, _gpx("2" * 64))
        _stored_before(db, hidden.id, _START - timedelta(days=1))

        _merge(owner, storage)

        assert list(_activities(db, owner)) == [visible.id]

    def test_between_equal_visible_sources_the_one_stored_first_is_kept(self, db, owner, storage):
        later = _run(db, owner, _gpx("1" * 64))
        first = _run(db, owner, _gpx("2" * 64))
        _stored_before(db, first.id, _START - timedelta(days=1))

        _merge(owner, storage)

        assert list(_activities(db, owner)) == [first.id]
        assert later.id not in _activities(db, owner)

    def test_an_effort_recorded_three_times_ends_as_one_activity(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        _run(db, owner, _gpx())
        _run(db, owner, _strava())

        counts = _merge(owner, storage)

        activities = _activities(db, owner)
        assert list(activities) == [garmin.id]
        assert [kind for kind, _ in _sources(activities[garmin.id])] == ["file", "garmin", "strava"]
        assert counts.merged == 2

    def test_the_unknown_source_of_the_merged_activity_goes_with_it(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        unknown = _run(db, owner, None)
        _stored_before(db, garmin.id, _START - timedelta(days=1))

        _merge(owner, storage)

        assert list(_activities(db, owner)) == [garmin.id]
        assert _sources(_activities(db, owner)[garmin.id]) == [("garmin", "25303695872")]
        assert unknown.id not in _activities(db, owner)

    def test_a_kept_activity_of_unknown_origin_keeps_its_unknown_source_beside_the_attached_one(
        self, db, owner, storage
    ):
        garmin = _run(db, owner, _garmin())
        unknown = _run(db, owner, None)
        _stored_before(db, unknown.id, _START - timedelta(days=1))

        _merge(owner, storage)

        assert list(_activities(db, owner)) == [unknown.id]
        assert _sources(_activities(db, owner)[unknown.id]) == [("garmin", "25303695872"), ("unknown", None)]
        assert garmin.id not in _activities(db, owner)


class TestWhatIsNotMerged:
    def test_activities_that_overlap_by_less_than_80_percent_are_left_apart(self, db, owner, storage):
        _run(db, owner, _garmin(), minutes=60)
        _run(db, owner, _gpx(), start=_START + timedelta(minutes=13), minutes=60)

        counts = _merge(owner, storage)

        assert len(_activities(db, owner)) == 2
        assert counts.merged == 0

    def test_sports_that_cannot_be_one_effort_are_left_apart(self, db, owner, storage):
        _run(db, owner, _garmin())
        _run(db, owner, _gpx(), activity_type=_Type.LAP_SWIMMING.stored)

        _merge(owner, storage)

        assert len(_activities(db, owner)) == 2

    def test_a_multisport_activity_and_a_single_activity_inside_it_are_left_apart(self, db, owner, storage):
        parent, _legs = make_multisport(db, owner.id, start=_START)
        _run(db, owner, _gpx(), minutes=20, activity_type=_Type.LAP_SWIMMING.stored)

        counts = _merge(owner, storage)

        assert counts.merged == 0
        assert parent.id in _activities(db, owner)

    def test_two_multisport_activities_of_one_effort_merge_and_the_merged_one_takes_its_legs(
        self, db, owner, storage, published
    ):
        kept, _ = make_multisport(db, owner.id, start=_START)
        merged, merged_legs = make_multisport(db, owner.id, start=_START)
        _stored_before(db, kept.id, _START - timedelta(days=1))

        _merge(owner, storage)

        remaining = _activities(db, owner)
        assert kept.id in remaining
        assert merged.id not in remaining
        assert not {leg.id for leg in merged_legs} & set(remaining)
        deleted = {event.payload["activity_id"] for event in published[activity_events.ACTIVITY_DELETED]}
        assert deleted == {str(activity_id) for activity_id in (merged.id, *(leg.id for leg in merged_legs))}

    @pytest.mark.parametrize("field", ["description", "private_notes"])
    def test_texts_the_owner_wrote_differently_on_each_leave_the_pair_apart(self, db, owner, storage, field):
        _run(db, owner, _garmin(), **{field: "Race day"})
        _run(db, owner, _gpx(), **{field: "Easy run"})

        counts = _merge(owner, storage)

        assert len(_activities(db, owner)) == 2
        assert (counts.merged, counts.conflicts) == (0, 1)

    def test_the_pairs_left_apart_are_one_warning_per_user_with_their_counts(self, db, owner, storage, caplog):
        _run(db, owner, _garmin(), description="Race day")
        _run(db, owner, _gpx(), description="Easy run")

        with caplog.at_level("DEBUG", logger=activity_ingestion_merge_service.logger.name):
            _merge(owner, storage)

        warnings = [record for record in caplog.records if record.levelname == "WARNING"]
        assert len(warnings) == 1
        assert (warnings[0].conflicts, warnings[0].unmovable) == (1, 0)
        assert any(record.levelname == "DEBUG" and "not merged" in record.message for record in caplog.records)

    def test_two_different_gears_leave_the_pair_apart(self, db, owner, storage):
        _run(db, owner, _garmin(), gear_ids=[make_gear(db, owner.id, nickname="Road bike").id])
        _run(db, owner, _gpx(), gear_ids=[make_gear(db, owner.id, nickname="Trail shoes").id])

        counts = _merge(owner, storage)

        assert counts.conflicts == 1
        assert len(_activities(db, owner)) == 2

    def test_the_same_gears_on_both_are_no_conflict(self, db, owner, storage):
        shoes = make_gear(db, owner.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, owner.id, nickname="Treadmill", gear_type="treadmill")
        treadmill_run = activity_constants.ActivityType.TREADMILL_RUN.stored
        _run(db, owner, _garmin(), activity_type=treadmill_run, gear_ids=[shoes.id, treadmill.id])
        _run(db, owner, _gpx(), activity_type=treadmill_run, gear_ids=[treadmill.id, shoes.id])

        counts = _merge(owner, storage)

        assert counts.merged == 1
        [row] = _activities(db, owner).values()
        assert row.gear_ids == sorted([shoes.id, treadmill.id])

    def test_gears_of_which_one_holds_more_leave_the_pair_apart(self, db, owner, storage):
        shoes = make_gear(db, owner.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, owner.id, nickname="Treadmill", gear_type="treadmill")
        treadmill_run = activity_constants.ActivityType.TREADMILL_RUN.stored
        _run(db, owner, _garmin(), activity_type=treadmill_run, gear_ids=[shoes.id])
        _run(db, owner, _gpx(), activity_type=treadmill_run, gear_ids=[shoes.id, treadmill.id])

        counts = _merge(owner, storage)

        assert counts.conflicts == 1
        assert len(_activities(db, owner)) == 2

    def test_the_same_text_on_both_is_no_conflict(self, db, owner, storage):
        _run(db, owner, _garmin(), description="Race day")
        _run(db, owner, _gpx(), description="Race day")

        counts = _merge(owner, storage)

        assert counts.merged == 1

    def test_a_conflicting_pair_does_not_keep_a_third_recording_from_merging(self, db, owner, storage):
        garmin = _run(db, owner, _garmin(), description="Race day")
        gpx = _run(db, owner, _gpx(), description="Easy run")
        strava = _run(db, owner, _strava())

        counts = _merge(owner, storage)

        # The third recording joins one of the two, whichever is paired with it first; the conflicting two stay apart.
        activities = _activities(db, owner)
        assert (counts.merged, counts.conflicts) == (1, 1)
        assert set(activities) == {garmin.id, gpx.id}
        assert strava.id not in activities
        assert sum("strava" in [kind for kind, _ in _sources(row)] for row in activities.values()) == 1

    def test_two_recordings_that_merge_do_so_although_both_conflict_with_a_third(self, db, owner, storage):
        strava = _run(db, owner, _strava(), private_notes="Felt slow")
        garmin = _run(db, owner, _garmin(), start=_START + timedelta(seconds=5), private_notes="Negative split")
        gpx = _run(db, owner, _gpx(), start=_START + timedelta(seconds=10), private_notes="Negative split")

        counts = _merge(owner, storage)

        activities = _activities(db, owner)
        assert set(activities) == {strava.id, garmin.id}
        assert gpx.id not in activities
        assert (counts.merged, counts.conflicts) == (1, 1)

    def test_another_users_activity_of_the_same_time_is_never_merged(self, db, owner, storage):
        other = make_user(db, timezone="UTC")
        _run(db, owner, _garmin())
        _run(db, other, _gpx())

        _merge(owner, storage)

        assert len(_activities(db, owner)) == 1
        assert len(_activities(db, other)) == 1


class TestWhatTheKeptActivityTakes:
    def test_the_fields_the_owner_filled_only_on_the_merged_one_are_carried_over(self, db, owner, storage, published):
        gear = make_gear(db, owner.id)
        garmin = _run(db, owner, _garmin())
        _run(db, owner, _gpx(), description="Race day", private_notes="Felt great", gear_ids=[gear.id])

        _merge(owner, storage)

        row = _activities(db, owner)[garmin.id]
        assert (row.description, row.private_notes, row.gear_ids) == ("Race day", "Felt great", [gear.id])
        [updated] = published[activity_events.ACTIVITY_UPDATED]
        assert set(updated.payload["changed_fields"]) == {"description", "private_notes", "gear_ids"}

    def test_the_kept_activitys_own_fields_stay(self, db, owner, storage):
        garmin = _run(db, owner, _garmin(), description="Race day")
        _run(db, owner, _gpx())

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].description == "Race day"

    def test_the_strictest_privacy_of_the_two_is_kept_and_audited(self, db, owner, storage):
        garmin = _run(db, owner, _garmin(), visibility=_Visibility.PUBLIC)
        _run(db, owner, _gpx(), visibility=_Visibility.PRIVATE, hide_map=True)

        _merge(owner, storage)

        row = _activities(db, owner)[garmin.id]
        assert (row.visibility, row.hide_map) == (_Visibility.PRIVATE.stored, True)
        [audit] = audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id)
        assert (audit.target_id, sorted(audit.details["changed_fields"])) == (
            str(garmin.id),
            ["hide_map", "visibility"],
        )

    def test_the_legs_of_a_kept_multisport_activity_take_its_merged_privacy_with_an_event_and_audit_row_each(
        self, db, owner, storage, published
    ):
        kept, kept_legs = make_multisport(db, owner.id, start=_START, visibility=_Visibility.PUBLIC)
        make_multisport(db, owner.id, start=_START, visibility=_Visibility.PRIVATE, hide_map=True)
        _stored_before(db, kept.id, _START - timedelta(days=1))
        versions = {leg.id: _activities(db, owner)[leg.id].version for leg in kept_legs}

        _merge(owner, storage)

        rows = _activities(db, owner)
        assert all(
            (rows[leg.id].visibility, rows[leg.id].hide_map) == (_Visibility.PRIVATE.stored, True) for leg in kept_legs
        )
        assert all(rows[leg.id].version > versions[leg.id] for leg in kept_legs)
        audited = {
            audit.target_id: sorted(audit.details["changed_fields"])
            for audit in audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id)
        }
        assert audited == {str(activity_id): ["hide_map", "visibility"] for activity_id in (kept.id, *versions)}
        updated = {
            event.payload["activity_id"]: sorted(event.payload["changed_fields"])
            for event in published[activity_events.ACTIVITY_UPDATED]
        }
        assert {str(leg.id) for leg in kept_legs} <= set(updated)
        assert all(updated[str(leg.id)] == ["hide_map", "visibility"] for leg in kept_legs)

    def test_a_hidden_duplicate_does_not_hide_the_activity_it_merges_into(self, db, owner, storage):
        # v0.21 stored an activity hidden when another of the owner's already started at the same instant.
        garmin = _run(db, owner, _garmin())
        _stored_before(db, garmin.id, _START)
        _run(db, owner, _gpx(), is_hidden=True)

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].is_hidden is False

    def test_a_kept_activity_hidden_as_a_duplicate_is_not_hidden_by_the_merge(self, db, owner, storage):
        gpx = _run(db, owner, _gpx())
        _stored_before(db, gpx.id, _START)
        garmin = _run(db, owner, _garmin(), is_hidden=True)

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].is_hidden is False

    def test_a_kept_activity_its_owner_hid_stays_hidden(self, db, owner, storage):
        garmin = _run(db, owner, _garmin(), start=_START + timedelta(seconds=1), is_hidden=True)
        _run(db, owner, _gpx())

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].is_hidden is True

    def test_a_merged_activity_its_owner_hid_hides_the_activity_it_merges_into(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        _run(db, owner, _gpx(), start=_START + timedelta(seconds=1), is_hidden=True)

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].is_hidden is True

    def test_two_hidden_activities_stay_hidden(self, db, owner, storage):
        garmin = _run(db, owner, _garmin(), is_hidden=True)
        _run(db, owner, _gpx(), is_hidden=True)

        _merge(owner, storage)

        assert _activities(db, owner)[garmin.id].is_hidden is True

    def test_a_merge_that_changes_no_field_publishes_no_update_and_keeps_the_version(
        self, db, owner, storage, published
    ):
        garmin = _run(db, owner, _garmin())
        _run(db, owner, _gpx())
        version = _activities(db, owner)[garmin.id].version

        _merge(owner, storage)

        assert published[activity_events.ACTIVITY_UPDATED] == []
        assert _activities(db, owner)[garmin.id].version == version


class TestTheMediaOfTheMergedActivity:
    def _photo(self, db, storage, activity, content: bytes, content_hash: str | None = None):
        key = activity_media_service.media_key(activity.id, f"{uuid.uuid4()}.jpg")
        storage.save(_MEDIA_AREA, key, content)
        return activity_media_crud.create_activity_media(activity.id, key, db, content_hash=content_hash)

    def _media(self, db, activity_id):
        db.expire_all()
        return db.scalars(
            select(activity_media_models.ActivityMedia).where(
                activity_media_models.ActivityMedia.activity_id == activity_id
            )
        ).all()

    def test_a_photo_moves_to_the_kept_activity_under_its_own_key(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())
        photo = self._photo(db, storage, gpx, b"jpeg bytes")

        _merge(owner, storage)

        [moved] = self._media(db, garmin.id)
        assert moved.id == photo.id
        assert moved.media_path.startswith(f"{garmin.id}_")
        assert storage.get(_MEDIA_AREA, moved.media_path) == b"jpeg bytes"

    def test_a_photo_the_kept_activity_already_has_is_not_duplicated(self, db, owner, storage):
        garmin = _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())
        self._photo(db, storage, garmin, b"same", "a" * 64)
        self._photo(db, storage, gpx, b"same", "a" * 64)

        _merge(owner, storage)

        assert len(self._media(db, garmin.id)) == 1

    def test_a_photo_whose_key_cannot_be_moved_leaves_the_pair_apart(self, db, owner, storage):
        _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())
        activity_media_crud.create_activity_media(gpx.id, "legacy/photo.jpg", db)

        counts = _merge(owner, storage)

        assert (counts.merged, counts.unmovable) == (0, 1)
        assert len(_activities(db, owner)) == 2


class TestAPairThatChangesWhileItMerges:
    def _owner_adds_photos(self, monkeypatch, storage, activity_id, times: int) -> None:
        """Make the owner add a photo to an activity while the merge copies its media, the first ``times`` times."""
        real_copy = activity_ingestion_merge_service.activity_media_integration.copy_media_blobs
        added: list[int] = []

        def copy_while_the_owner_adds_a_photo(moves, storage_):
            real_copy(moves, storage_)
            if len(added) < times:
                added.append(1)
                with core_database.SessionLocal() as other:
                    _photo(other, storage, activity_id, f"late-{len(added)}.jpg", f"photo {len(added)}".encode())
                    other.commit()

        monkeypatch.setattr(
            activity_ingestion_merge_service.activity_media_integration,
            "copy_media_blobs",
            copy_while_the_owner_adds_a_photo,
        )

    def test_it_is_planned_again_and_merged_with_what_changed(self, db, owner, storage, monkeypatch):
        garmin = _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())
        self._owner_adds_photos(monkeypatch, storage, gpx.id, times=1)

        counts = _merge(owner, storage)

        assert list(_activities(db, owner)) == [garmin.id]
        assert _photos(db, storage) == [(garmin.id, b"photo 1")]
        assert (counts.merged, counts.changed) == (1, 0)

    def test_one_that_keeps_changing_is_left_apart_counted_and_logged(self, db, owner, storage, monkeypatch, caplog):
        _run(db, owner, _garmin())
        gpx = _run(db, owner, _gpx())
        self._owner_adds_photos(monkeypatch, storage, gpx.id, times=100)

        with caplog.at_level("DEBUG", logger=activity_ingestion_merge_service.logger.name):
            counts = _merge(owner, storage)

        assert len(_activities(db, owner)) == 2
        assert (counts.merged, counts.conflicts, counts.unmovable, counts.changed) == (0, 0, 0, 1)
        [warning] = [record for record in caplog.records if record.levelname == "WARNING"]
        assert warning.changed == 1
        assert any(record.levelname == "DEBUG" and "changed" in record.message for record in caplog.records)


class TestTheLegsOfTwoMultisportActivities:
    """What the owner put on a leg that goes with its multisport activity stays, on the leg it is a recording of."""

    @pytest.fixture
    def pair(self, db, owner):
        kept, kept_legs = make_multisport(db, owner.id, start=_START)
        merged, merged_legs = make_multisport(db, owner.id, start=_START)
        _stored_before(db, kept.id, _START - timedelta(days=1))
        return kept, kept_legs, merged, merged_legs

    def test_a_leg_takes_the_fields_it_lacks_in_one_event(self, db, owner, storage, published, pair):
        kept, kept_legs, _, merged_legs = pair
        gear = make_gear(db, owner.id)
        _set(db, merged_legs[0].id, description="Choppy", private_notes="Cold water", gear_ids=[gear.id])
        version = _activities(db, owner)[kept_legs[0].id].version

        counts = _merge(owner, storage)

        rows = _activities(db, owner)
        leg = rows[kept_legs[0].id]
        assert counts.merged == 1
        assert set(rows) == {kept.id, *(leg.id for leg in kept_legs)}
        assert (leg.description, leg.private_notes, leg.gear_ids) == ("Choppy", "Cold water", [gear.id])
        assert leg.version > version
        [updated] = published[activity_events.ACTIVITY_UPDATED]
        assert updated.payload["activity_id"] == str(leg.id)
        assert set(updated.payload["changed_fields"]) == {"description", "private_notes", "gear_ids"}

    def test_different_texts_are_both_kept_and_the_kept_leg_keeps_its_gear(self, db, owner, storage, pair):
        _, kept_legs, _, merged_legs = pair
        own, other = make_gear(db, owner.id, nickname="Shoes X"), make_gear(db, owner.id, nickname="Shoes Y")
        _set(db, kept_legs[0].id, description="Same", private_notes="First", gear_ids=[own.id])
        _set(db, merged_legs[0].id, description="Same", private_notes="Second", gear_ids=[other.id])

        _merge(owner, storage)

        leg = _activities(db, owner)[kept_legs[0].id]
        assert (leg.description, leg.private_notes, leg.gear_ids) == ("Same", "First\n\nSecond", [own.id])

    def test_the_photos_of_a_leg_move_and_one_the_kept_leg_has_is_not_doubled(self, db, owner, storage, pair):
        _, kept_legs, _, merged_legs = pair
        _photo(db, storage, kept_legs[0].id, "a.jpg", b"same")
        _photo(db, storage, merged_legs[0].id, "b.jpg", b"same")
        _photo(db, storage, merged_legs[0].id, "c.jpg", b"new")

        _merge(owner, storage)

        assert _photos(db, storage) == [(kept_legs[0].id, b"new"), (kept_legs[0].id, b"same")]

    def test_photos_of_one_file_name_all_stay(self, db, owner, storage, pair):
        _, kept_legs, _, merged_legs = pair
        _photo(db, storage, kept_legs[0].id, "a.jpg", b"one")
        _photo(db, storage, merged_legs[0].id, "a.jpg", b"two")

        _merge(owner, storage)

        assert _photos(db, storage) == [(kept_legs[0].id, b"one"), (kept_legs[0].id, b"two")]

    def test_legs_the_kept_activity_does_not_have_leave_texts_and_photos_to_it_but_no_gear(self, db, owner, storage):
        kept, kept_legs = make_multisport(db, owner.id, start=_START, legs=TRIATHLON_LEGS[:1])
        gear = make_gear(db, owner.id)
        merged, merged_legs = make_multisport(db, owner.id, start=_START)
        _stored_before(db, kept.id, _START - timedelta(days=1))
        _set(db, merged.id, private_notes="Race")
        _set(db, merged_legs[1].id, private_notes="Windy", gear_ids=[gear.id])
        _set(db, merged_legs[2].id, private_notes="Cramps")
        _photo(db, storage, merged_legs[1].id, "a.jpg", b"one")
        _photo(db, storage, merged_legs[2].id, "a.jpg", b"two")

        counts = _merge(owner, storage)

        rows = _activities(db, owner)
        assert counts.merged == 1
        assert set(rows) == {kept.id, kept_legs[0].id}
        assert (rows[kept.id].private_notes, rows[kept.id].gear_ids) == ("Race\n\nWindy\n\nCramps", [])
        assert _photos(db, storage) == [(kept.id, b"one"), (kept.id, b"two")]

    def test_texts_too_long_to_keep_together_leave_the_pair_apart(self, db, owner, storage, pair):
        _, kept_legs, _, merged_legs = pair
        _set(db, kept_legs[0].id, private_notes="a" * 2000)
        _set(db, merged_legs[0].id, private_notes="b" * 2000)

        counts = _merge(owner, storage)

        rows = _activities(db, owner)
        assert (counts.merged, counts.conflicts) == (0, 1)
        assert rows[kept_legs[0].id].private_notes == "a" * 2000
        assert rows[merged_legs[0].id].private_notes == "b" * 2000

    def test_the_description_of_a_live_strava_leg_stays_out_of_a_leg_others_may_see(self, db, owner, storage, pair):
        _, kept_legs, _, merged_legs = pair
        _set(db, merged_legs[0].id, description="From Strava", private_notes="Mine")
        db.execute(
            delete(activity_models.ActivitySource).where(
                activity_models.ActivitySource.activity_id == merged_legs[0].id
            )
        )
        db.add(
            activity_models.ActivitySource(
                activity_id=merged_legs[0].id,
                user_id=owner.id,
                kind="strava",
                external_id="77",
                precedence=0,
                channel=activity_constants.SOURCE_CHANNEL_STRAVA_SYNC,
            )
        )
        db.flush()

        _merge(owner, storage)

        leg = _activities(db, owner)[kept_legs[0].id]
        assert (leg.description, leg.private_notes) == (None, "Mine")
