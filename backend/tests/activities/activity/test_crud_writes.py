"""What storing, editing, deleting and scheduling work on an activity does to its rows, on PostgreSQL."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

import core.exceptions as core_exceptions
import core.sync as core_sync
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity.scheduled_jobs as activity_scheduled_jobs
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.activity_file_storage.models as file_models
from tests._factories.activities import make_activity, make_activity_at, make_multisport
from tests._factories.gears import make_gear
from tests._factories.users import make_user

_NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
_FAR_FUTURE = datetime(2999, 1, 1, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


@pytest.fixture
def other(db):
    return make_user(db, timezone="UTC")


def _stored(db, activity_id: uuid.UUID) -> activity_models.Activity:
    """The row as the database holds it now."""
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    return row


def _stamp(db, activity_id: uuid.UUID, stamp: datetime) -> None:
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(updated_at=stamp)
    )
    db.flush()


def _core(user_id: uuid.UUID, **overrides: object) -> activity_contracts.ActivityCore:
    """The ingestion contract as a parser hands it over: naive UTC strings and the enrichment flags set."""
    values: dict[str, object] = {
        "user_id": user_id,
        "name": "Garmin ride",
        "distance": 42000,
        "activity_type": 4,
        "start_time": "2026-07-28T09:00:00",
        "end_time": "2026-07-28T10:00:00",
        "timezone": "Europe/Lisbon",
        "total_elapsed_time": 3600.0,
        "total_timer_time": 3540.0,
        "visibility": 2,
    }
    values.update({flag: False for flag in activity_schema.ActivityBase.model_fields if flag.startswith("hide_")})
    values.update(overrides)
    return activity_contracts.ActivityCore.model_validate(values)


class TestCreate:
    def test_the_stored_row_is_read_back_with_its_generated_id_and_normalised_times(self, db, owner):
        created = activity_crud.create_activity(
            _core(owner.id, garminconnect_activity_id=23749427619),
            db,
            source=activity_contracts.NewSource("garmin", "23749427619", None, None, 2),
        )

        stored = _stored(db, created.id)
        assert isinstance(created, activity_schema.ActivityRead)
        assert (stored.user_id, stored.name, stored.garminconnect_activity_id) == (owner.id, "Garmin ride", 23749427619)
        assert stored.start_time == datetime(2026, 7, 28, 9, tzinfo=UTC)
        assert created.created_at is not None
        assert created.id.version == 4

    def test_the_contract_the_caller_passed_is_left_untouched(self, db, owner):
        contract = _core(owner.id)

        activity_crud.create_activity(contract, db)

        assert not hasattr(contract, "id")
        assert contract.is_hidden is False

    def test_a_caller_supplied_creation_time_is_kept(self, db, owner):
        created = activity_crud.create_activity(_core(owner.id, created_at="2020-01-01T00:00:00"), db)

        assert _stored(db, created.id).created_at.year == 2020

    def test_the_markdown_fields_are_sanitised_on_the_way_in(self, db, owner):
        created = activity_crud.create_activity(
            _core(owner.id, description="<script>alert(1)</script>**bold**", private_notes="<img src=x onerror=1>ok"),
            db,
        )

        stored = _stored(db, created.id)
        assert "<script" not in stored.description and "**bold**" in stored.description
        assert "onerror" not in stored.private_notes and "ok" in stored.private_notes

    def test_a_missing_timer_time_falls_back_to_the_elapsed_time(self, db, owner):
        created = activity_crud.create_activity(_core(owner.id, total_timer_time=None, total_elapsed_time=120.0), db)

        assert _stored(db, created.id).total_timer_time == 120.0

    def test_the_contract_refuses_an_activity_without_an_owner_or_a_start(self, owner):
        with pytest.raises(ValueError):
            _core(None)
        with pytest.raises(ValueError):
            _core(owner.id, start_time=None)

    def test_an_activity_is_never_hidden_for_starting_with_another(self, db, owner):
        first = activity_crud.create_activity(_core(owner.id), db)
        second = activity_crud.create_activity(_core(owner.id, name="Same start"), db)
        third = activity_crud.create_activity(_core(owner.id, name="Again"), db)

        assert [first.is_hidden, second.is_hidden, third.is_hidden] == [False, False, False]

    def test_a_source_is_stored_with_the_activity_and_read_back_as_its_provider_id(self, db, owner):
        source = activity_contracts.NewSource("strava", "1", None, None, 0)

        created = activity_crud.create_activity(_core(owner.id), db, source=source)

        assert created.strava_activity_id == 1
        assert activity_source_crud.get_activity_id_by_source(owner.id, source, db) == created.id

    def test_a_source_identity_is_found_for_its_owner_only(self, db, owner, other):
        source = activity_contracts.NewSource("strava", "1", None, None, 0)
        activity_crud.create_activity(_core(owner.id), db, source=source)

        assert activity_source_crud.get_activity_id_by_source(other.id, source, db) is None


class TestEdit:
    def test_the_change_is_stored_and_the_version_moves_on(self, db, owner):
        created = make_activity(db, owner.id)

        edited = activity_crud.edit_activity(
            owner.id,
            created.id,
            activity_schema.ActivityEdit(name="Renamed", description="*notes*"),
            db,
            if_match=f'"{created.version}"',
        )

        stored = _stored(db, created.id)
        assert (stored.name, stored.description, stored.version) == ("Renamed", "*notes*", created.version + 1)
        assert edited.version == stored.version

    def test_fields_the_edit_does_not_name_keep_their_value(self, db, owner):
        created = make_activity(db, owner.id, description="before", calories=300)

        activity_crud.edit_activity(
            owner.id, created.id, activity_schema.ActivityEdit(name="New"), db, if_match=f'"{created.version}"'
        )

        stored = _stored(db, created.id)
        assert (stored.description, stored.calories, stored.name) == ("before", 300, "New")

    def test_the_edit_stores_the_visibility_as_its_integer(self, db, owner):
        created = make_activity(db, owner.id)

        activity_crud.edit_activity(
            owner.id,
            created.id,
            activity_schema.ActivityEdit(visibility=activity_constants.ActivityVisibility.PUBLIC),
            db,
            if_match="*",
        )

        assert _stored(db, created.id).visibility == 0

    def test_a_stale_version_is_refused_and_the_row_is_unchanged(self, db, owner):
        created = make_activity(db, owner.id, name="Original")

        with pytest.raises(core_exceptions.PreconditionFailedError):
            activity_crud.edit_activity(
                owner.id, created.id, activity_schema.ActivityEdit(name="Late"), db, if_match='"99"'
            )

        assert _stored(db, created.id).name == "Original"

    def test_a_wildcard_matches_any_version(self, db, owner):
        created = make_activity(db, owner.id)

        activity_crud.edit_activity(owner.id, created.id, activity_schema.ActivityEdit(name="Any"), db, if_match="*")

        assert _stored(db, created.id).name == "Any"

    def test_an_activity_of_another_user_is_not_found(self, db, owner, other):
        theirs = make_activity(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            activity_crud.edit_activity(
                owner.id, theirs.id, activity_schema.ActivityEdit(name="Mine now"), db, if_match="*"
            )

    def test_a_background_thumbnail_write_does_not_change_the_version(self, db, owner):
        created = make_activity(db, owner.id)

        assert activity_crud.set_activity_thumbnail_key(created.id, f"{created.id}.webp", db) is True

        assert _stored(db, created.id).version == created.version

    def test_setting_a_thumbnail_key_on_an_unknown_activity_reports_it(self, db):
        assert activity_crud.set_activity_thumbnail_key(uuid.uuid4(), "x.webp", db) is False

    def test_clearing_a_thumbnail_key_leaves_a_key_stored_in_the_meantime(self, db, owner):
        created = make_activity(db, owner.id)
        activity_crud.set_activity_thumbnail_key(created.id, "new.webp", db)

        assert activity_crud.set_activity_thumbnail_key(created.id, None, db, expected_key="old.webp") is False
        assert activity_crud.set_activity_thumbnail_key(created.id, None, db, expected_key="new.webp") is True
        assert _stored(db, created.id).map_thumbnail_path is None


class TestDelete:
    def test_the_row_goes_and_leaves_a_tombstone_for_its_owner(self, db, owner):
        created = make_activity(db, owner.id)

        activity_crud.delete_activity(created.id, owner.id, db, if_match=f'"{created.version}"')

        assert db.get(activity_models.Activity, created.id) is None
        tombstones = db.scalars(select(activity_models.ActivityDeletion)).all()
        assert [(row.user_id, row.record_id) for row in tombstones] == [(owner.id, created.id)]

    def test_a_stale_version_is_refused_and_the_row_stays(self, db, owner):
        created = make_activity(db, owner.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            activity_crud.delete_activity(created.id, owner.id, db, if_match='"99"')

        assert db.get(activity_models.Activity, created.id) is not None

    def test_another_users_activity_is_not_found_and_stays(self, db, owner, other):
        theirs = make_activity(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            activity_crud.delete_activity(theirs.id, owner.id, db, if_match="*")

        assert db.get(activity_models.Activity, theirs.id) is not None

    def test_the_strava_batch_deletes_the_synced_activities_only_and_records_them(self, db, owner, other):
        synced = [
            make_activity_at(db, owner.id, _NOW + timedelta(days=n), strava_activity_id=100 + n).id for n in (1, 2)
        ]
        kept = make_activity_at(db, owner.id, _NOW + timedelta(days=3)).id
        theirs = make_activity_at(db, other.id, _NOW, strava_activity_id=1).id

        deleted = activity_crud.delete_all_strava_activities_for_user(owner.id, db, limit=10)

        assert sorted(item.id for item in deleted) == sorted(synced)
        assert {kept, theirs} <= set(db.scalars(select(activity_models.Activity.id)).all())
        assert sorted(db.scalars(select(activity_models.ActivityDeletion.record_id)).all()) == sorted(synced)

    def test_a_batch_deletes_no_more_than_its_limit_and_an_empty_one_deletes_nothing(self, db, owner):
        ids = [make_activity_at(db, owner.id, _NOW + timedelta(days=n)).id for n in range(3)]

        first = activity_crud.delete_activities_batch_for_user(owner.id, 2, db)
        second = activity_crud.delete_activities_batch_for_user(owner.id, 2, db)
        third = activity_crud.delete_activities_batch_for_user(owner.id, 2, db)

        assert (len(first), len(second), third) == (2, 1, [])
        assert sorted(item.id for item in first + second) == sorted(ids)
        assert activity_crud.delete_all_strava_activities_for_user(owner.id, db, limit=5) == []

    def test_a_batch_holds_its_limit_when_postgresql_runs_the_lookup_once_per_row(self, db, owner):
        # A plan that runs the locking lookup again for every row it deletes: on a rescan, the lock step skips the
        # rows this statement already deleted, so a lookup inside the DELETE would hand out rows past the limit.
        ids = [make_activity_at(db, owner.id, _NOW + timedelta(days=n)).id for n in range(3)]
        for setting in ("hashjoin", "mergejoin", "hashagg", "sort", "material", "indexscan", "bitmapscan"):
            db.execute(text(f"SET LOCAL enable_{setting} = off"))

        first = activity_crud.delete_activities_batch_for_user(owner.id, 2, db)

        assert (len(first), {item.id for item in first} <= set(ids)) == (2, True)
        assert (
            len(
                db.scalars(
                    select(activity_models.Activity.id).where(activity_models.Activity.user_id == owner.id)
                ).all()
            )
            == 1
        )


def _file_row(db, user_id) -> uuid.UUID:
    """Stage a retained file row for a user and return its id."""
    row = file_models.ActivityFile(
        user_id=user_id,
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        storage_key=f"files/{uuid.uuid4()}.fit",
        extension=".fit",
        size_bytes=1,
        state="attached",
    )
    db.add(row)
    db.flush()
    return row.id


class TestDeleteNamesTheRetainedFile:
    @staticmethod
    def _multisport_with_files(db, owner):
        parent, legs = make_multisport(db, owner.id)
        files = {parent.id: _file_row(db, owner.id), legs[0].id: _file_row(db, owner.id)}
        for activity_id, file_id in files.items():
            db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == activity_id)
                .values(file_id=file_id)
            )
        db.flush()
        db.expire_all()
        return parent, legs, files

    @staticmethod
    def _expected(parent, legs, files):
        return {parent.id: files[parent.id], **{leg.id: files.get(leg.id) for leg in legs}}

    def test_a_deleted_activity_is_returned_with_its_file_and_each_leg_with_its_own(self, db, owner):
        parent, legs, files = self._multisport_with_files(db, owner)

        deleted = activity_crud.delete_activity(parent.id, owner.id, db, if_match="*")

        assert deleted[0] == activity_contracts.DeletedActivity(parent.id, files[parent.id])
        expected = self._expected(parent, legs, files)
        assert {item.id: item.file_id for item in deleted} == expected
        tombstoned = {row.record_id: row.file_id for row in db.scalars(select(activity_models.ActivityDeletion))}
        assert tombstoned == expected

    def test_an_account_delete_returns_each_leg_with_its_own_file(self, db, owner):
        parent, legs, files = self._multisport_with_files(db, owner)

        deleted = activity_crud.delete_activities_batch_for_user(owner.id, 10, db)

        expected = self._expected(parent, legs, files)
        assert {item.id: item.file_id for item in deleted} == expected
        tombstoned = {row.record_id: row.file_id for row in db.scalars(select(activity_models.ActivityDeletion))}
        assert tombstoned == expected

    def test_the_bulk_deletes_return_each_activitys_file(self, db, owner):
        strava = make_activity_at(db, owner.id, _NOW, strava_activity_id=7).id
        plain = make_activity_at(db, owner.id, _NOW + timedelta(days=1)).id
        files = {strava: _file_row(db, owner.id), plain: _file_row(db, owner.id)}
        for activity_id, file_id in files.items():
            db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == activity_id)
                .values(file_id=file_id)
            )
        db.flush()

        from_strava = activity_crud.delete_all_strava_activities_for_user(owner.id, db, limit=10)
        from_account = activity_crud.delete_activities_batch_for_user(owner.id, 10, db)

        assert from_strava == [activity_contracts.DeletedActivity(strava, files[strava])]
        assert from_account == [activity_contracts.DeletedActivity(plain, files[plain])]
        tombstoned = {row.record_id: row.file_id for row in db.scalars(select(activity_models.ActivityDeletion))}
        assert tombstoned == files


class TestDerivedValues:
    def test_a_walk_write_is_refused_for_an_activity_a_recompute_already_brought_to_the_current_version(
        self, db, owner
    ):
        activity = make_activity_at(db, owner.id, _NOW)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity.id)
            .values(analysis_version=5, distance=424242)
        )
        db.flush()
        parsed = _core(owner.id, distance=1)

        refused = activity_crud.update_derived_values(activity.id, parsed, 5, None, db)

        assert refused is False
        assert _stored(db, activity.id).distance == 424242

    def test_a_walk_write_holds_for_an_activity_still_below_the_version(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW)
        parsed = _core(owner.id, distance=1)

        written = activity_crud.update_derived_values(activity.id, parsed, 5, None, db)

        assert written is True
        assert _stored(db, activity.id).analysis_version == 5

    def test_a_reprocess_keeps_a_rating_the_owner_cleared_when_the_file_records_one(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, workout_rpe=None, workout_feeling=None)
        parsed = _core(owner.id, distance=1, workout_rpe=50, workout_feeling=20)

        assert _write_derived("walk", activity.id, parsed, db)

        stored = _stored(db, activity.id)
        assert (stored.workout_rpe, stored.workout_feeling) == (None, None)
        assert stored.distance == 1

    def test_a_reprocess_keeps_a_rating_that_is_set(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, workout_rpe=70, workout_feeling=60)
        parsed = _core(owner.id, workout_rpe=50, workout_feeling=20)

        assert _write_derived("walk", activity.id, parsed, db)

        stored = _stored(db, activity.id)
        assert (stored.workout_rpe, stored.workout_feeling) == (70, 60)

    def test_a_better_source_fills_the_ratings_the_activity_has_not(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, workout_rpe=None, workout_feeling=None)
        parsed = _core(owner.id, workout_rpe=50, workout_feeling=20)

        assert _write_derived("recompute", activity.id, parsed, db)

        stored = _stored(db, activity.id)
        assert (stored.workout_rpe, stored.workout_feeling) == (50, 20)

    def test_a_better_source_fills_the_rating_that_is_empty_and_keeps_the_one_that_is_set(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, workout_rpe=70, workout_feeling=None)
        parsed = _core(owner.id, workout_rpe=50, workout_feeling=20)

        assert _write_derived("recompute", activity.id, parsed, db)

        stored = _stored(db, activity.id)
        assert (stored.workout_rpe, stored.workout_feeling) == (70, 20)

    def test_a_better_source_without_ratings_leaves_the_stored_ones(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, workout_rpe=70, workout_feeling=None)
        parsed = _core(owner.id, distance=1, workout_rpe=None, workout_feeling=None)

        assert _write_derived("recompute", activity.id, parsed, db)

        stored = _stored(db, activity.id)
        assert (stored.workout_rpe, stored.workout_feeling) == (70, None)
        assert stored.distance == 1

    def test_the_other_derived_values_are_written_even_when_the_file_lacks_them(self, db, owner):
        activity = make_activity_at(db, owner.id, _NOW, max_hr=170, average_hr=150)
        parsed = _core(owner.id, max_hr=None, average_hr=None)

        assert _write_derived("recompute", activity.id, parsed, db)

        assert _stored(db, activity.id).max_hr is None
        assert _stored(db, activity.id).average_hr is None


def _write_derived(writer: str, activity_id, parsed, db) -> bool:
    if writer == "walk":
        return activity_crud.update_derived_values(activity_id, parsed, 5, None, db)
    return activity_crud.update_recomputed_values(activity_id, parsed, 5, take_text=False, db=db)


class TestBulkWrites:
    def test_a_visibility_batch_changes_only_the_activities_that_differ_and_moves_their_version(self, db, owner, other):
        public = make_activity_at(db, owner.id, _NOW, visibility=activity_constants.ActivityVisibility.PUBLIC)
        private = make_activity_at(db, owner.id, _NOW + timedelta(days=1))
        theirs = make_activity_at(db, other.id, _NOW)

        changed = activity_crud.edit_user_activities_visibility_batch(owner.id, 0, 10, db)

        assert changed == [private.id]
        assert _stored(db, private.id).visibility == 0
        assert _stored(db, private.id).version == private.version + 1
        assert _stored(db, public.id).version == public.version
        assert _stored(db, theirs.id).visibility == 2
        assert activity_crud.edit_user_activities_visibility_batch(owner.id, 0, 10, db) == []

    def test_a_visibility_batch_stops_at_its_limit(self, db, owner):
        for n in range(3):
            make_activity_at(db, owner.id, _NOW + timedelta(days=n))

        assert len(activity_crud.edit_user_activities_visibility_batch(owner.id, 1, 2, db)) == 2
        assert len(activity_crud.edit_user_activities_visibility_batch(owner.id, 1, 2, db)) == 1

    def test_gear_is_assigned_in_place_of_the_gear_it_replaces_and_other_users_activities_are_left_alone(
        self, db, owner, other
    ):
        old_shoes = make_gear(db, owner.id, nickname="Old shoes", gear_type="shoes")
        new_shoes = make_gear(db, owner.id, nickname="New shoes", gear_type="shoes")
        treadmill = make_gear(db, owner.id, nickname="Treadmill", gear_type="treadmill")
        first = make_activity_at(
            db,
            owner.id,
            _NOW,
            activity_type=activity_constants.ActivityType.TREADMILL_RUN.stored,
            gear_ids=[old_shoes.id, treadmill.id],
        )
        second = make_activity_at(db, owner.id, _NOW + timedelta(days=1))
        theirs = make_activity_at(db, other.id, _NOW)

        updated = activity_crud.assign_gear(
            owner.id,
            {first.id: [new_shoes.id], second.id: [new_shoes.id], theirs.id: [new_shoes.id]},
            {new_shoes.id: [old_shoes.id, new_shoes.id]},
            db,
        )

        assert sorted(updated) == sorted([first.id, second.id])
        assert _stored(db, first.id).gear_ids == sorted([new_shoes.id, treadmill.id])
        assert _stored(db, second.id).gear_ids == [new_shoes.id]
        assert _stored(db, theirs.id).gear_ids == []
        assert _stored(db, second.id).version == second.version + 1
        assert activity_crud.assign_gear(owner.id, {}, {}, db) == []

    def test_clearing_a_gear_unassigns_it_from_up_to_the_limit_of_the_owners_activities(self, db, owner, other):
        gear = make_gear(db, owner.id)
        ids = [make_activity_at(db, owner.id, _NOW + timedelta(days=n), gear_ids=[gear.id]).id for n in range(3)]

        first = activity_crud.clear_gear_from_activities(gear.id, owner.id, 2, db)
        second = activity_crud.clear_gear_from_activities(gear.id, owner.id, 2, db)

        assert (len(first), len(second)) == (2, 1)
        assert sorted(first + second) == sorted(ids)
        assert activity_crud.clear_gear_from_activities(gear.id, owner.id, 2, db) == []
        assert activity_crud.clear_gear_from_activities(gear.id, other.id, 2, db) == []

    def test_the_garmin_gear_refs_page_by_id_and_skip_activities_without_one(self, db, owner):
        with_gear = sorted(
            (
                make_activity_at(db, owner.id, _NOW + timedelta(days=n), garminconnect_gear_ids=[f"g{n}"])
                for n in range(2)
            ),
            key=lambda activity: activity.id,
        )
        make_activity_at(db, owner.id, _NOW + timedelta(days=9))

        first_page = activity_crud.get_garminconnect_gear_activity_refs(owner.id, db, limit=1)
        rest = activity_crud.get_garminconnect_gear_activity_refs(owner.id, db, after_id=first_page[0].id)

        assert [ref.id for ref in first_page + rest] == [activity.id for activity in with_gear]
        assert first_page[0].garminconnect_gear_ids in {("g0",), ("g1",)}


_START = {"start_latitude": 38.7, "start_longitude": -9.1}


class TestLocationLookupSchedule:
    def _ids(self, db, **kwargs):
        return [ref.id for ref in activity_crud.get_activities_missing_location(db, due_at=_NOW, **kwargs)]

    def test_an_unresolved_activity_that_was_never_deferred_is_a_candidate_with_its_start_point(self, db, owner):
        created = make_activity(db, owner.id, **_START)

        [ref] = activity_crud.get_activities_missing_location(db, due_at=_NOW)

        assert (ref.id, ref.latitude, ref.longitude) == (created.id, 38.7, -9.1)

    def test_an_activity_without_a_start_point_is_not_a_candidate(self, db, owner):
        make_activity(db, owner.id)

        assert self._ids(db) == []

    def test_a_resolved_location_is_written_once_and_the_activity_stops_being_a_candidate(self, db, owner):
        created = make_activity(db, owner.id, **_START)

        assert activity_crud.update_activity_location(created.id, "Lisbon", None, "Portugal", db) is True
        assert activity_crud.update_activity_location(created.id, "Porto", None, "Portugal", db) is False

        assert (_stored(db, created.id).city, self._ids(db)) == ("Lisbon", [])

    def test_an_activity_that_already_has_a_place_is_not_overwritten(self, db, owner):
        created = make_activity(db, owner.id, town="Sintra")

        assert activity_crud.update_activity_location(created.id, "Lisbon", None, None, db) is False
        assert activity_crud.update_activity_location(uuid.uuid4(), "Lisbon", None, None, db) is False

    def test_a_deferred_activity_is_skipped_until_it_is_due(self, db, owner):
        later = make_activity_at(db, owner.id, _NOW, **_START)
        earlier = make_activity_at(db, owner.id, _NOW + timedelta(days=1), **_START)
        activity_crud.defer_location_lookups([later.id], _NOW + timedelta(hours=1), db)
        activity_crud.defer_location_lookups([earlier.id], _NOW - timedelta(hours=1), db)
        activity_crud.defer_location_lookups([], _NOW, db)

        assert self._ids(db) == [earlier.id]

    def test_the_candidates_page_after_the_given_id(self, db, owner):
        first, second = sorted(
            (make_activity_at(db, owner.id, _NOW + timedelta(days=n), **_START) for n in range(2)), key=lambda a: a.id
        )

        assert self._ids(db, after_id=first.id) == [second.id]
        assert self._ids(db, limit=1) == [first.id]


class TestThumbnailSchedule:
    def _ids(self, db, **kwargs):
        return [ref.id for ref in activity_crud.get_activities_without_thumbnail(db, due_at=_NOW, **kwargs)]

    def test_an_activity_with_no_thumbnail_is_a_candidate_until_it_gets_one(self, db, owner):
        created = make_activity(db, owner.id, **_START)
        assert self._ids(db) == [created.id]

        activity_crud.set_activity_thumbnail_key(created.id, f"{created.id}.webp", db)

        assert self._ids(db) == []
        assert [ref.id for ref in activity_crud.get_activities_with_thumbnail(db)] == [created.id]

    def test_an_activity_without_a_start_point_has_no_route_and_is_never_a_candidate(self, db, owner):
        make_activity(db, owner.id)

        assert self._ids(db) == []

    def test_the_candidates_page_after_the_given_id(self, db, owner):
        first, second = sorted(
            (make_activity_at(db, owner.id, _NOW + timedelta(days=n), **_START) for n in range(2)), key=lambda a: a.id
        )

        assert self._ids(db, after_id=first.id) == [second.id]
        assert self._ids(db, limit=1) == [first.id]

    def test_a_deferred_activity_is_skipped_until_it_is_due(self, db, owner):
        later = make_activity_at(db, owner.id, _NOW, **_START)
        earlier = make_activity_at(db, owner.id, _NOW + timedelta(days=1), **_START)
        activity_crud.defer_thumbnail_attempts([later.id], _NOW + timedelta(hours=1), db)
        activity_crud.defer_thumbnail_attempts([earlier.id], _NOW - timedelta(hours=1), db)
        activity_crud.defer_thumbnail_attempts([], _NOW, db)

        assert self._ids(db) == [earlier.id]

    def test_clearing_every_key_also_clears_the_deferral(self, db, owner):
        created = make_activity(db, owner.id, **_START)
        activity_crud.set_activity_thumbnail_key(created.id, "old.webp", db)
        activity_crud.defer_thumbnail_attempts([created.id], _NOW + timedelta(days=1), db)

        activity_crud.clear_all_activity_thumbnail_keys(db)

        assert self._ids(db) == [created.id]

    def test_the_keys_page_by_id_and_are_replaced_only_where_the_old_key_still_stands(self, db, owner):
        first, second = sorted(
            (make_activity_at(db, owner.id, _NOW + timedelta(days=n), **_START) for n in range(2)), key=lambda a: a.id
        )
        activity_crud.set_activity_thumbnail_key(first.id, "a.webp", db)
        activity_crud.set_activity_thumbnail_key(second.id, "b.webp", db)

        activity_crud.replace_activity_thumbnail_keys(
            [(first.id, "a.webp", "a2.webp"), (second.id, "stale", "b2.webp")], db
        )

        assert sorted(activity_crud.get_activity_thumbnail_keys(db)) == sorted(
            [(first.id, "a2.webp"), (second.id, "b.webp")]
        )
        assert [ref.id for ref in activity_crud.get_activities_with_thumbnail(db, after_id=first.id)] == [second.id]
        assert [ref.id for ref in activity_crud.get_activities_with_thumbnail(db, limit=1)] == [first.id]


class TestChangeStamps:
    def test_an_insert_is_stamped(self, db, owner):
        created = make_activity(db, owner.id)

        assert _stored(db, created.id).updated_at is not None

    def test_an_orm_edit_restamps_and_moves_the_version(self, db, owner):
        created = make_activity(db, owner.id)
        _stamp(db, created.id, datetime(2020, 1, 1))

        activity_crud.edit_activity(
            owner.id, created.id, activity_schema.ActivityEdit(name="Renamed"), db, if_match="*"
        )

        assert _stored(db, created.id).updated_at.year > 2020

    def test_a_core_update_and_a_touch_restamp_without_bumping_the_version(self, db, owner):
        created = make_activity(db, owner.id)
        _stamp(db, created.id, datetime(2020, 1, 1))
        activity_crud.set_activity_thumbnail_key(created.id, "1.webp", db)
        assert _stored(db, created.id).updated_at.year > 2020
        _stamp(db, created.id, datetime(2020, 1, 1))

        activity_crud.touch_activity(created.id, db)

        row = _stored(db, created.id)
        assert (row.updated_at.year > 2020, row.version) == (True, created.version)

    def test_changed_activities_come_in_stamp_then_id_order_and_belong_to_the_owner(self, db, owner, other):
        tied_a, tied_b, third = (make_activity_at(db, owner.id, _NOW + timedelta(days=n)) for n in range(3))
        theirs = make_activity_at(db, other.id, _NOW)
        first, second = sorted((tied_a.id, tied_b.id))
        for activity_id, day in ((first, 1), (second, 1), (third.id, 2), (theirs.id, 1)):
            _stamp(db, activity_id, datetime(2026, 5, day))

        page = activity_crud.get_changed_activities(owner.id, None, _FAR_FUTURE, 2, db)
        rest = activity_crud.get_changed_activities(owner.id, (page[-1].updated_at, page[-1].id), _FAR_FUTURE, 10, db)

        assert [a.id for a in page] == [first, second]
        assert [a.id for a in rest] == [third.id]

    def test_the_after_position_is_exclusive_and_until_bounds_the_stamp(self, db, owner):
        first, second = (make_activity_at(db, owner.id, _NOW + timedelta(days=n)) for n in range(2))
        _stamp(db, first.id, datetime(2026, 5, 1))
        _stamp(db, second.id, datetime(2026, 5, 3))

        bounded = activity_crud.get_changed_activities(owner.id, None, datetime(2026, 5, 3, tzinfo=UTC), 10, db)
        after = activity_crud.get_changed_activities(
            owner.id, (datetime(2026, 5, 1, tzinfo=UTC), first.id), _FAR_FUTURE, 10, db
        )

        assert [a.id for a in bounded] == [first.id]
        assert [a.id for a in after] == [second.id]

    def test_deletions_page_in_order_and_belong_to_the_owner(self, db, owner, other):
        ids = [make_activity_at(db, owner.id, _NOW + timedelta(days=n)) for n in range(3)]
        theirs = make_activity(db, other.id)
        for index, created in enumerate(ids):
            activity_crud.delete_activity(created.id, owner.id, db, if_match="*")
            db.execute(
                update(activity_models.ActivityDeletion)
                .where(activity_models.ActivityDeletion.record_id == created.id)
                .values(deleted_at=datetime(2026, 5, 1 + index))
            )
        activity_crud.delete_activity(theirs.id, other.id, db, if_match="*")

        page = activity_crud.get_activity_deletions(owner.id, None, _FAR_FUTURE, 2, db)
        rest = activity_crud.get_activity_deletions(owner.id, page[-1].position, _FAR_FUTURE, 10, db)

        assert [d.record_id for d in page] == [ids[0].id, ids[1].id]
        assert [d.record_id for d in rest] == [ids[2].id]
        assert {d.type for d in page + rest} == {activity_constants.SYNC_TYPE}
        assert page[0].position[0] == page[0].deleted_at

    def test_the_prune_job_removes_only_tombstones_past_the_retention(self, db, owner):
        old, recent = uuid.uuid4(), uuid.uuid4()
        now = datetime.now(UTC)
        db.add_all(
            [
                activity_models.ActivityDeletion(
                    user_id=owner.id, record_id=old, deleted_at=now - core_sync.TOMBSTONE_RETENTION - timedelta(days=1)
                ),
                activity_models.ActivityDeletion(
                    user_id=owner.id, record_id=recent, deleted_at=now - timedelta(days=1)
                ),
            ]
        )
        db.flush()

        activity_scheduled_jobs.prune_activity_deletions()

        assert db.scalars(select(activity_models.ActivityDeletion.record_id)).all() == [recent]

    def test_the_prune_job_is_scheduled_daily(self):
        (job,) = activity_scheduled_jobs.recurring_jobs()

        assert job.func is activity_scheduled_jobs.prune_activity_deletions
