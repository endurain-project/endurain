"""Reprocessing one activity in place from its retained file: what it recomputes, what it must never touch."""

import json
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import jasil.publisher as platform_publisher
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_climbs.models as climb_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.files as file_storage_files
import modules.activities.activity_file_storage.integration_service as file_storage
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_ingestion.migration_service as migration_service
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_laps.models as lap_models
import modules.activities.activity_lengths.models as length_models
import modules.activities.activity_sets.models as set_models
import modules.activities.activity_streams.models as stream_models
import modules.activities.activity_workout_steps.models as step_models
import modules.activities.computation as activities_computation
import modules.users.users.models as user_models
from tests._factories.activities import set_activity_trim_window
from tests._factories.ingestion import ConnectionProbe, fit_file, retained_file
from tests._factories.reprocess import (
    BOGUS_DERIVED,
    OLD,
    RUN,
    STRENGTH,
    TREADMILL,
    TRIATHLON,
    degrade,
    import_fixture,
    import_legacy_legs,
)
from tests._factories.users import make_user

#: Written independently of ``activity_constants.DERIVED_FIELDS``, so a column the code forgets shows as a failure.
_DERIVED = (
    "distance",
    "end_time",
    "timezone",
    "total_elapsed_time",
    "total_timer_time",
    "elevation_gain",
    "elevation_loss",
    "pace",
    "average_speed",
    "max_speed",
    "average_power",
    "max_power",
    "normalized_power",
    "average_hr",
    "max_hr",
    "average_cad",
    "max_cad",
    "calories",
    "tracker_manufacturer",
    "tracker_model",
    "heart_rate_source",
    "total_cycles",
    "pool_length",
    "pool_length_unit",
    "length_count",
    "swim_stroke",
    "start_latitude",
    "start_longitude",
)

#: What the owner, a provider or geocoding owns: a reprocess leaves every one as it is.
_OWNED = (
    "name",
    "description",
    "private_notes",
    "activity_type",
    "visibility",
    "is_hidden",
    "gear_ids",
    "hide_start_time",
    "hide_location",
    "hide_map",
    "hide_hr",
    "hide_power",
    "hide_cadence",
    "hide_elevation",
    "hide_speed",
    "hide_pace",
    "hide_laps",
    "hide_workout_sets_steps",
    "hide_gear",
    "city",
    "town",
    "country",
    "strava_activity_id",
    "garminconnect_activity_id",
    "start_time",
    "created_at",
    "user_id",
    "parent_activity_id",
)


@pytest.fixture
def owner(db: Session):
    """A user whose timezone and units the reprocess reads."""
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


@pytest.fixture
def other(db: Session):
    """A second user importing the same files, whose fresh import is the oracle."""
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


@pytest.fixture
def published(monkeypatch) -> MagicMock:
    """A spy on the event facade, so a test can say what was published."""
    spy = MagicMock()
    monkeypatch.setattr(platform_publisher, "publish_on_commit", spy)
    return spy


def _file_rows(db: Session) -> list[file_models.ActivityFile]:
    """Return the retained file rows, read in the test's own session."""
    db.expire_all()
    return list(db.scalars(select(file_models.ActivityFile)).all())


def _retained_ref(db: Session, activity_id: uuid.UUID):
    """Return the file row an activity references."""
    file_id = activity_integration.get_file_ids([activity_id], db)[activity_id]
    return file_storage.resolve_refs([file_id], db)[file_id]


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _values(db: Session, activity_id: uuid.UUID, columns: tuple[str, ...]) -> dict[str, object]:
    row = _row(db, activity_id)
    return {column: getattr(row, column) for column in columns}


def _children(db: Session, activity_id: uuid.UUID) -> dict[str, list[str]]:
    """Every child row of an activity as canonical text, so two activities compare by content.

    The time the samples were stored is left out: it differs between two writes of the same content.
    """
    db.expire_all()
    snapshot: dict[str, list[str]] = {}
    for name, model in (
        ("samples", stream_models.ActivitySamples),
        ("laps", lap_models.ActivityLaps),
        ("lengths", length_models.ActivityLengths),
        ("sets", set_models.ActivitySets),
        ("climbs", climb_models.ActivityClimbs),
        ("steps", step_models.ActivityWorkoutSteps),
    ):
        columns = [
            column.key for column in model.__table__.columns if column.key not in ("id", "activity_id", "stored_at")
        ]
        rows = db.execute(select(model).where(model.activity_id == activity_id)).scalars().all()
        snapshot[name] = sorted(
            json.dumps({column: getattr(row, column) for column in columns}, sort_keys=True, default=str)
            for row in rows
        )
    return snapshot


def _step_names(db: Session, activity_id: uuid.UUID) -> dict[str, int]:
    """Count the activity's workout steps by name, leaving the unnamed ones out."""
    db.expire_all()
    names = db.scalars(
        select(step_models.ActivityWorkoutSteps.name).where(
            step_models.ActivityWorkoutSteps.activity_id == activity_id,
            step_models.ActivityWorkoutSteps.name.is_not(None),
        )
    ).all()
    return {name: names.count(name) for name in names}


def _store_timezone(db: Session, activity_id: uuid.UUID, timezone: str | None) -> None:
    """Set the timezone an older analysis stored for an activity."""
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(timezone=timezone)
    )
    db.commit()


def _logged(caplog, activity_id: uuid.UUID) -> bool:
    """Return whether a record names the activity in its structured fields."""
    return any(str(getattr(record, "activity_id", None)) == str(activity_id) for record in caplog.records)


def _fresh(db: Session, user_id: uuid.UUID, source: Path, tmp_path: Path, storage) -> uuid.UUID:
    """Return the activity a fresh import of the file stores for another user."""
    [activity_id] = import_fixture(db, user_id, source, tmp_path, storage)
    return activity_id


def _below_version(db: Session, *activity_ids: uuid.UUID) -> None:
    """Put activities below the current analysis version, as the walk finds those it reprocesses."""
    db.execute(
        update(activity_models.Activity)
        .where(activity_models.Activity.id.in_(activity_ids))
        .values(analysis_version=activities_computation.ANALYSIS_VERSION - 1)
    )
    db.commit()


class TestReprocessingOneActivity:
    def test_recomputes_what_a_fresh_import_stores(self, db, owner, other, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        expected = _fresh(db, other.id, RUN, tmp_path, storage)
        degrade(db, activity_id)

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.REPROCESSED
        assert _values(db, activity_id, _DERIVED) == _values(db, expected, _DERIVED)
        assert _row(db, activity_id).heart_rate_source == activity_constants.HeartRateSource.WRIST.stored

    def test_replaces_streams_laps_sets_and_steps_exactly_once(self, db, owner, other, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, STRENGTH, tmp_path, storage)
        expected = _children(db, _fresh(db, other.id, STRENGTH, tmp_path, storage))
        assert expected["sets"] and expected["steps"]
        degrade(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _children(db, activity_id) == expected

    def test_replaces_the_children_of_a_run_with_a_track(self, db, owner, other, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        expected = _children(db, _fresh(db, other.id, RUN, tmp_path, storage))
        assert expected["samples"] and expected["laps"]
        degrade(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _children(db, activity_id) == expected

    def test_replaces_the_samples_and_rewrites_the_start_point_of_a_track(
        self, db, owner, other, storage, isolation, tmp_path
    ):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        expected = _children(db, _fresh(db, other.id, RUN, tmp_path, storage))["samples"]
        assert expected
        degrade(db, activity_id)
        assert _values(db, activity_id, ("start_latitude",)) == {"start_latitude": 1.0}

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _children(db, activity_id)["samples"] == expected
        start = _values(db, activity_id, ("start_latitude", "start_longitude"))
        assert start["start_latitude"] != 1.0
        assert None not in start.values()

    def test_clears_the_start_point_of_an_indoor_activity(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, TREADMILL, tmp_path, storage)
        degrade(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _values(db, activity_id, ("start_latitude", "start_longitude")) == {
            "start_latitude": None,
            "start_longitude": None,
        }

    def test_never_writes_what_the_owner_edited(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        edits = {
            "name": "My long run",
            "description": "felt great",
            "private_notes": "knee",
            "activity_type": activity_constants.ActivityType.RIDE.stored,
            "visibility": activity_constants.ActivityVisibility.PRIVATE.stored,
            "is_hidden": True,
            **{field: True for field in _OWNED if field.startswith("hide_")},
        }
        db.execute(update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(**edits))
        db.commit()
        degrade(db, activity_id)
        before = _values(db, activity_id, _OWNED)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _values(db, activity_id, _OWNED) == before
        assert all(_values(db, activity_id, tuple(edits)).get(field) == value for field, value in edits.items())

    def test_keeps_the_version_and_stamps_the_analysis_version_and_updated_at(
        self, db, owner, storage, isolation, tmp_path
    ):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        before = _row(db, activity_id)
        version = before.version
        assert before.analysis_version == 0

        migration_service.reprocess_activity(activity_id, storage, isolation)

        after = _row(db, activity_id)
        assert after.version == version
        assert after.analysis_version == activities_computation.ANALYSIS_VERSION
        assert after.updated_at > OLD

    def test_a_walk_that_read_the_old_file_cannot_overwrite_what_a_recompute_wrote_meanwhile(
        self, db, owner, storage, isolation, tmp_path, monkeypatch
    ):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        old_file = _row(db, activity_id).file_id
        parse = pipeline_service.parse_file

        def parse_while_a_better_source_recomputes(*args, **kwargs):
            parsed = parse(*args, **kwargs)
            staged = file_storage.stage_file(owner.id, "9" * 64, ".fit", b"better", storage)
            with core_database.SessionLocal() as other_session:
                assert activity_integration.replace_file_id(activity_id, old_file, staged.ref.file_id, other_session)
                other_session.execute(
                    update(activity_models.Activity)
                    .where(activity_models.Activity.id == activity_id)
                    .values(distance=424242, analysis_version=activities_computation.ANALYSIS_VERSION)
                )
                other_session.commit()
            return parsed

        monkeypatch.setattr(pipeline_service, "parse_file", parse_while_a_better_source_recomputes)

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.NO_FILE
        row = _row(db, activity_id)
        assert row.distance == 424242, "the walk's values from the old file were not written"
        assert row.file_id != old_file

    def test_is_idempotent(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, STRENGTH, tmp_path, storage)
        degrade(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)
        once = (_values(db, activity_id, _DERIVED), _children(db, activity_id))
        _below_version(db, activity_id)
        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.REPROCESSED
        assert (_values(db, activity_id, _DERIVED), _children(db, activity_id)) == once

    def test_publishes_activity_updated_naming_the_derived_columns_and_the_analysis_version(
        self, db, owner, storage, isolation, tmp_path, published
    ):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        published.reset_mock()
        degrade(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        [call] = published.call_args_list
        assert call.args[0] == activity_events.ACTIVITY_UPDATED
        assert call.kwargs["source"] == "migration:reprocess"
        assert call.args[1]["activity_id"] == str(activity_id)
        assert call.args[1]["user_id"] == str(owner.id)
        assert call.args[1]["changed_fields"] == sorted({*_DERIVED, "calories_method", "analysis_version"})

    @pytest.mark.parametrize(
        ("column", "file_value"), [("workout_rpe", {"workout_rpe": 50}), ("workout_feeling", {"workout_feeling": 20})]
    )
    @pytest.mark.parametrize("stored", [None, 70])
    def test_a_file_with_a_rating_never_changes_the_stored_one(
        self, db, owner, storage, isolation, tmp_path, column, file_value, stored
    ):
        source = tmp_path / "rated.fit"
        source.write_bytes(fit_file(**file_value))
        [activity_id] = import_fixture(db, owner.id, source, tmp_path, storage)
        degrade(db, activity_id)
        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values({column: stored})
        )
        db.commit()

        migration_service.reprocess_activity(activity_id, storage, isolation)

        row = _row(db, activity_id)
        assert getattr(row, column) == stored
        assert row.distance != BOGUS_DERIVED["distance"]

    def test_an_activity_stored_without_a_zone_takes_the_owners_timezone(self, db, storage, isolation, tmp_path):
        tokyo = make_user(db, timezone="Asia/Tokyo")
        db.commit()
        without_a_zone = tmp_path / "no_gps.fit"
        without_a_zone.write_bytes(fit_file(with_gps=False))
        [activity_id] = import_fixture(db, tokyo.id, without_a_zone, tmp_path, storage)
        degrade(db, activity_id)
        _store_timezone(db, activity_id, None)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _row(db, activity_id).timezone == "Asia/Tokyo"

    def test_a_file_without_a_zone_keeps_the_zone_it_was_imported_in_after_the_owner_moves(
        self, db, storage, isolation, tmp_path
    ):
        traveller = make_user(db, timezone="Asia/Tokyo")
        db.commit()
        without_a_zone = tmp_path / "no_gps.fit"
        without_a_zone.write_bytes(fit_file(with_gps=False))
        [activity_id] = import_fixture(db, traveller.id, without_a_zone, tmp_path, storage)
        degrade(db, activity_id)
        # An old row holds the zone it was imported in; the owner moved since.
        _store_timezone(db, activity_id, "Asia/Tokyo")
        db.execute(
            update(user_models.Users).where(user_models.Users.id == traveller.id).values(timezone="Europe/Lisbon")
        )
        db.commit()

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _row(db, activity_id).timezone == "Asia/Tokyo"

    def test_fills_the_step_names_of_the_file(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, STRENGTH, tmp_path, storage)
        named = _step_names(db, activity_id)
        assert named == dict.fromkeys(
            [
                "Bicycle Crunch",
                "Opposite Arm and Leg Balance",
                "Squat",
                "Hip Raise",
                "Squat Jumps In N' Out",
                "Mountain Climber",
                "Push-up",
            ],
            1,
        )
        db.execute(update(step_models.ActivityWorkoutSteps).values(name=None))
        degrade(db, activity_id)
        assert not _step_names(db, activity_id)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _step_names(db, activity_id) == named

    def test_leaves_another_users_activity_alone(self, db, owner, other, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        neighbour = _fresh(db, other.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        degrade(db, neighbour)
        before = (_values(db, neighbour, _DERIVED), _children(db, neighbour), _row(db, neighbour).analysis_version)

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert (
            _values(db, neighbour, _DERIVED),
            _children(db, neighbour),
            _row(db, neighbour).analysis_version,
        ) == before


class TestTheThumbnail:
    def _samples(self, db: Session, activity_id: uuid.UUID) -> stream_models.ActivitySamples:
        db.expire_all()
        return db.execute(
            select(stream_models.ActivitySamples).where(stream_models.ActivitySamples.activity_id == activity_id)
        ).scalar_one()

    def _set_key(self, db: Session, activity_id: uuid.UUID, key: str | None) -> None:
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(map_thumbnail_path=key)
        )
        db.commit()

    def test_is_kept_when_the_track_is_the_same(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        self._set_key(db, activity_id, f"{activity_id}.webp")
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(**BOGUS_DERIVED, analysis_version=0)
        )
        db.commit()

        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _row(db, activity_id).map_thumbnail_path == f"{activity_id}.webp"

    def test_is_cleared_when_the_track_changed(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        self._set_key(db, activity_id, f"{activity_id}.webp")
        samples = self._samples(db, activity_id)
        samples.latitude = [None if lat is None else lat + 1 for lat in samples.latitude]
        db.commit()

        _below_version(db, activity_id)
        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _row(db, activity_id).map_thumbnail_path is None

    def test_is_kept_for_an_activity_with_no_track(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, TREADMILL, tmp_path, storage)
        self._set_key(db, activity_id, f"{activity_id}.webp")

        _below_version(db, activity_id)
        migration_service.reprocess_activity(activity_id, storage, isolation)

        assert _row(db, activity_id).map_thumbnail_path == f"{activity_id}.webp"


class TestWhenNothingCanBeReprocessed:
    def test_an_activity_without_a_retained_file_is_left_as_it_is(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        storage.delete(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, _retained_ref(db, activity_id).storage_key)
        before = (_values(db, activity_id, _DERIVED), _children(db, activity_id))

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.NO_FILE
        assert (_values(db, activity_id, _DERIVED), _children(db, activity_id)) == before
        assert _row(db, activity_id).analysis_version == 0

    def test_an_unknown_activity_has_no_file(self, db, storage, isolation):
        assert (
            migration_service.reprocess_activity(uuid.uuid4(), storage, isolation)
            is migration_service.ReprocessOutcome.NO_FILE
        )

    def test_a_corrupted_file_fails_and_changes_nothing(self, db, owner, storage, isolation, tmp_path, caplog):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        key = _retained_ref(db, activity_id).storage_key
        storage.save(
            file_storage_constants.ACTIVITY_FILE_STORAGE_AREA,
            key,
            file_storage_files.encode_blob(key, b"this is not a fit file at all"),
        )
        before = (_values(db, activity_id, _DERIVED), _children(db, activity_id))

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.FAILED
        assert (_values(db, activity_id, _DERIVED), _children(db, activity_id)) == before
        assert _row(db, activity_id).analysis_version == 0
        assert _logged(caplog, activity_id)

    def test_a_parse_refusal_fails(self, db, owner, storage, isolation, tmp_path, monkeypatch):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)

        def refuse(*_args, **_kwargs):
            raise core_exceptions.InvalidInputError("no")

        monkeypatch.setattr(pipeline_service, "parse_file", refuse)

        assert (
            migration_service.reprocess_activity(activity_id, storage, isolation)
            is migration_service.ReprocessOutcome.FAILED
        )

    def test_a_trimmed_activity_keeps_the_values_its_window_computed(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        set_activity_trim_window(db, activity_id, 60_000, 120_000)
        db.commit()
        before = (_values(db, activity_id, _DERIVED), _children(db, activity_id), _row(db, activity_id).file_id)

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        # The file holds the whole recording; the activity is the stretch an athlete cut out of it, whose values come
        # from its kept samples. Reading the file would write the recording's totals back over the stretch's.
        assert outcome is migration_service.ReprocessOutcome.TRIMMED
        after = _row(db, activity_id)
        assert (_values(db, activity_id, _DERIVED), _children(db, activity_id), after.file_id) == before
        assert (after.trim_start_ms, after.trim_end_ms) == (60_000, 120_000)

    def test_a_file_with_no_session_at_the_start_has_no_session(self, db, owner, storage, isolation, tmp_path, caplog):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(start_time=_row(db, activity_id).start_time + timedelta(hours=1))
        )
        db.commit()
        before = (_values(db, activity_id, _DERIVED), _children(db, activity_id))

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.NO_SESSION
        assert (_values(db, activity_id, _DERIVED), _children(db, activity_id)) == before
        assert _row(db, activity_id).analysis_version == 0
        assert _logged(caplog, activity_id)

    def test_a_start_stored_in_whole_seconds_still_matches(self, db, owner, storage, isolation, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(start_time=_row(db, activity_id).start_time - timedelta(milliseconds=900))
        )
        db.commit()

        outcome = migration_service.reprocess_activity(activity_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.REPROCESSED


class TestAMultiSessionFile:
    def test_a_standalone_activity_whose_file_holds_several_sessions_is_reprocessed_alone_from_its_session(
        self, db, owner, other, storage, isolation, tmp_path, monkeypatch
    ):
        legacy = import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch)
        [parent_id] = import_fixture(db, other.id, TRIATHLON, tmp_path, storage)
        db.expire_all()
        legs = (
            db.execute(
                select(activity_models.Activity.id)
                .where(activity_models.Activity.parent_activity_id == parent_id)
                .order_by(activity_models.Activity.start_time)
            )
            .scalars()
            .all()
        )
        legacy_in_order = (
            db.execute(
                select(activity_models.Activity.id)
                .where(activity_models.Activity.id.in_(legacy))
                .order_by(activity_models.Activity.start_time)
            )
            .scalars()
            .all()
        )
        assert len(legacy_in_order) == len(legs) > 1
        missing = legacy_in_order.pop()
        db.execute(delete(activity_models.Activity).where(activity_models.Activity.id == missing))
        db.commit()
        for activity_id in legacy_in_order:
            degrade(db, activity_id)

        outcomes = [
            migration_service.reprocess_activity(activity_id, storage, isolation) for activity_id in legacy_in_order
        ]

        assert set(outcomes) == {migration_service.ReprocessOutcome.REPROCESSED}
        for activity_id, leg_id in zip(legacy_in_order, legs[:-1], strict=True):
            assert _values(db, activity_id, _DERIVED) == _values(db, leg_id, _DERIVED)
            assert _children(db, activity_id) == _children(db, leg_id)
            assert _row(db, activity_id).parent_activity_id is None
            assert retained_file(activity_id, storage) is not None

    def test_a_multisport_activity_is_reprocessed_with_its_legs(self, db, owner, other, storage, isolation, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        [expected_parent] = import_fixture(db, other.id, TRIATHLON, tmp_path, storage)

        def legs_of(activity_id: uuid.UUID) -> list[uuid.UUID]:
            db.expire_all()
            return list(
                db.execute(
                    select(activity_models.Activity.id)
                    .where(activity_models.Activity.parent_activity_id == activity_id)
                    .order_by(activity_models.Activity.start_time)
                ).scalars()
            )

        legs, expected_legs = legs_of(parent_id), legs_of(expected_parent)
        assert len(legs) == len(expected_legs) > 1
        edited = {"name": "Race day", "visibility": activity_constants.ActivityVisibility.PRIVATE.stored}
        db.execute(update(activity_models.Activity).where(activity_models.Activity.id.in_(legs)).values(**edited))
        for activity_id in (parent_id, *legs):
            degrade(db, activity_id)

        outcome = migration_service.reprocess_activity(parent_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.REPROCESSED
        for activity_id, expected_id in zip((parent_id, *legs), (expected_parent, *expected_legs), strict=True):
            assert _values(db, activity_id, _DERIVED) == _values(db, expected_id, _DERIVED)
            assert _children(db, activity_id) == _children(db, expected_id)
            assert _row(db, activity_id).analysis_version == activities_computation.ANALYSIS_VERSION
        assert {_row(db, leg_id).name for leg_id in legs} == {"Race day"}

    def test_a_leg_without_a_file_of_its_own_has_none_to_reprocess(self, db, owner, storage, isolation, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        leg_id = (
            db.execute(
                select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id == parent_id)
            )
            .scalars()
            .first()
        )
        _below_version(db, leg_id)

        assert (
            migration_service.reprocess_activity(leg_id, storage, isolation)
            is migration_service.ReprocessOutcome.NO_FILE
        )

    def _with_a_leg_of_its_own_file(self, db, owner, other, storage, tmp_path):
        """A triathlon whose first leg is a run the owner stored first, with its own file, as a regroup keeps it."""
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        [run_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        own_leg, *legs = _legs_of(db, parent_id)
        run = _row(db, run_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == own_leg)
            .values(file_id=run.file_id, start_time=run.start_time)
        )
        db.execute(delete(activity_models.Activity).where(activity_models.Activity.id == run_id))
        db.commit()
        [expected_parent] = import_fixture(db, other.id, TRIATHLON, tmp_path, storage)
        [expected_run] = import_fixture(db, other.id, RUN, tmp_path, storage)
        for activity_id in (parent_id, own_leg, *legs):
            degrade(db, activity_id)
        return parent_id, own_leg, legs, expected_parent, expected_run

    @pytest.mark.parametrize("leg_first", [True, False], ids=["leg first", "parent first"])
    def test_a_leg_with_a_file_of_its_own_is_reprocessed_from_it_and_the_parent_leaves_it_out(
        self, db, owner, other, storage, isolation, tmp_path, leg_first
    ):
        parent_id, own_leg, legs, expected_parent, expected_run = self._with_a_leg_of_its_own_file(
            db, owner, other, storage, tmp_path
        )
        order = [own_leg, parent_id] if leg_first else [parent_id, own_leg]

        outcomes = [migration_service.reprocess_activity(activity_id, storage, isolation) for activity_id in order]

        assert outcomes == [migration_service.ReprocessOutcome.REPROCESSED] * 2
        assert _values(db, own_leg, _DERIVED) == _values(db, expected_run, _DERIVED)
        assert _children(db, own_leg) == _children(db, expected_run)
        assert _values(db, parent_id, _DERIVED) == _values(db, expected_parent, _DERIVED)
        for activity_id, expected_id in zip(legs, _legs_of(db, expected_parent)[1:], strict=True):
            assert _values(db, activity_id, _DERIVED) == _values(db, expected_id, _DERIVED)
        assert {_row(db, activity_id).analysis_version for activity_id in (parent_id, own_leg, *legs)} == {
            activities_computation.ANALYSIS_VERSION
        }

    def test_a_group_with_a_leg_the_file_lacks_changes_nothing(self, db, owner, storage, isolation, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        leg_id = (
            db.execute(
                select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id == parent_id)
            )
            .scalars()
            .first()
        )
        degrade(db, parent_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == leg_id)
            .values(start_time=_row(db, leg_id).start_time + timedelta(hours=5))
        )
        db.commit()
        before = (_values(db, parent_id, _DERIVED), _children(db, parent_id))

        outcome = migration_service.reprocess_activity(parent_id, storage, isolation)

        assert outcome is migration_service.ReprocessOutcome.NO_SESSION
        assert (_values(db, parent_id, _DERIVED), _children(db, parent_id)) == before


def _legs_of(db: Session, parent_id: uuid.UUID) -> list[uuid.UUID]:
    """Return a parent's legs in start order."""
    db.expire_all()
    return list(
        db.execute(
            select(activity_models.Activity.id)
            .where(activity_models.Activity.parent_activity_id == parent_id)
            .order_by(activity_models.Activity.start_time)
        ).scalars()
    )


def test_no_database_session_is_open_across_a_storage_call(committed_sessions, storage, isolation, tmp_path):
    with committed_sessions() as db:
        user = make_user(db, timezone="Europe/Lisbon")
        db.commit()
        [activity_id] = import_fixture(db, user.id, RUN, tmp_path, storage)
        degrade(db, activity_id)
    probe = ConnectionProbe(storage, ("get", "save", "delete", "stat"))

    migration_service.reprocess_activity(activity_id, probe, isolation)

    assert probe.open_during_calls
    assert set(probe.open_during_calls) == {0}
