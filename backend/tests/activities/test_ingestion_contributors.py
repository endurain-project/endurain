"""Tests that each ingestion contributor stores the parsed payload it is handed, or refuses it, on PostgreSQL."""

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_climbs.crud as activity_climbs_crud
import modules.activities.activity_climbs.integration_service as activity_climbs_integration
import modules.activities.activity_laps.crud as activity_laps_crud
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_lengths.crud as activity_lengths_crud
import modules.activities.activity_lengths.integration_service as activity_lengths_integration
import modules.activities.activity_sets.contracts as activity_sets_contracts
import modules.activities.activity_sets.crud as activity_sets_crud
import modules.activities.activity_sets.integration_service as activity_sets_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.activity_workout_steps.contracts as activity_workout_steps_contracts
import modules.activities.activity_workout_steps.crud as activity_workout_steps_crud
import modules.activities.activity_workout_steps.integration_service as activity_workout_steps_integration
import modules.activities.contributor_registry as contributor_registry
from tests._factories import activities as activity_factory
from tests._factories import users as user_factory


def _lap_start_times(db: Session, activity: activity_schema.ActivityRead) -> list[Any]:
    return [lap.start_time for lap in activity_laps_crud.get_activity_laps(activity.id, db)]


def _set_durations(db: Session, activity: activity_schema.ActivityRead) -> list[Any]:
    return [row.duration for row in activity_sets_crud.get_activity_sets(activity.id, db)]


def _length_numbers(db: Session, activity: activity_schema.ActivityRead) -> list[Any]:
    return [length.number for length in activity_lengths_crud.get_activity_lengths(activity.id, db)]


def _climb_grades(db: Session, activity: activity_schema.ActivityRead) -> list[Any]:
    return [climb.grade for climb in activity_climbs_crud.get_activity_climbs(activity.id, db)]


def _step_duration_types(db: Session, activity: activity_schema.ActivityRead) -> list[Any]:
    return [step.duration_type for step in activity_workout_steps_crud.get_activity_workout_steps(activity.id, db)]


_SET = activity_sets_contracts.ActivitySetsCreate(
    activity_id="00000000-0000-4000-8000-00000000000a",
    duration=30.0,
    set_type="active",
    start_time="2024-01-01T00:00:00Z",
)
_LENGTH = activity_lengths_contracts.ActivityLengthsCreate(number=1, duration=25.5, strokes=14)
_CLIMB = activity_climbs_contracts.ActivityClimbsCreate(
    start_time="2024-01-01T00:00:00Z", grade_scale="font", grade_code=8
)
_STEP = activity_workout_steps_contracts.ActivityWorkoutStepsCreate(message_index=0, duration_type="time")

# (integration, payload, expected rows read back, how to read them)
_ACTIVITY_CONTRIBUTORS = [
    pytest.param(
        activity_laps_integration,
        [{"start_time": "2024-01-01T00:00:00Z"}],
        1,
        _lap_start_times,
        id="laps",
    ),
    pytest.param(activity_lengths_integration, [_LENGTH], 1, _length_numbers, id="lengths"),
    pytest.param(activity_sets_integration, [_SET], 1, _set_durations, id="sets"),
    pytest.param(activity_climbs_integration, [_CLIMB], 1, _climb_grades, id="climbs"),
    pytest.param(activity_workout_steps_integration, [_STEP], 1, _step_duration_types, id="workout-steps"),
]


class TestActivityComponents:
    @pytest.mark.parametrize(("integration", "payload", "expected_rows", "read_rows"), _ACTIVITY_CONTRIBUTORS)
    def test_a_payload_of_the_childs_shape_is_stored_against_the_activity(
        self, db: Session, integration, payload, expected_rows, read_rows
    ):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)

        integration.ingestion_contributor().persist(payload, activity, db)
        db.flush()

        assert len(read_rows(db, activity)) == expected_rows

    @pytest.mark.parametrize(("integration", "payload", "expected_rows", "read_rows"), _ACTIVITY_CONTRIBUTORS)
    def test_a_payload_of_another_shape_is_refused_before_anything_is_stored(
        self, db: Session, integration, payload, expected_rows, read_rows
    ):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)

        with pytest.raises(ValidationError):
            integration.ingestion_contributor().persist(["not a row"], activity, db)
        db.flush()

        assert read_rows(db, activity) == []

    def test_the_stored_fields_are_the_payloads(self, db: Session):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)

        activity_laps_integration.ingestion_contributor().persist(
            [{"start_time": "2024-01-01T00:00:00Z"}], activity, db
        )
        activity_sets_integration.ingestion_contributor().persist([_SET], activity, db)
        activity_workout_steps_integration.ingestion_contributor().persist([_STEP], activity, db)
        db.flush()

        (lap,) = activity_laps_crud.get_activity_laps(activity.id, db)
        (stored_set,) = activity_sets_crud.get_activity_sets(activity.id, db)
        (step,) = activity_workout_steps_crud.get_activity_workout_steps(activity.id, db)
        assert lap.start_time is not None and lap.start_time.year == 2024
        assert (stored_set.activity_id, stored_set.duration, stored_set.set_type) == (activity.id, 30.0, "active")
        assert (step.activity_id, step.message_index, step.duration_type) == (activity.id, 0, "time")

    def test_sets_are_stored_from_the_raw_rows_the_fit_parser_emits(self, db: Session):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)

        raw_row = [45.0, 8, 20.0, "active", "2024-01-01T00:01:00Z", None, None]

        activity_sets_integration.ingestion_contributor().persist([_SET, raw_row], activity, db)
        db.flush()

        stored = activity_sets_crud.get_activity_sets(activity.id, db)
        assert sorted((row.duration, row.repetitions, row.weight) for row in stored) == [
            (30.0, None, None),
            (45.0, 8, 20.0),
        ]


class TestSamplesComponent:
    def test_a_parsed_samples_payload_is_stored_against_the_activity(self, db: Session):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)
        samples = activity_streams_contracts.ParsedSamples(offsets_ms=[0, 1500], heart_rate=[140, None])

        activity_streams_integration.samples_ingestion_contributor().persist(samples, activity, db)
        db.flush()

        stored = activity_streams_crud.get_activity_samples(activity.id, db)
        assert stored is not None
        assert (stored.offsets_ms, stored.heart_rate, stored.power) == ([0, 1500], [140, None], None)

    def test_a_payload_of_another_shape_is_refused_before_anything_is_stored(self, db: Session):
        activity = activity_factory.make_activity(db, user_factory.make_user(db).id)

        with pytest.raises(ValidationError):
            activity_streams_integration.samples_ingestion_contributor().persist({"offsets_ms": [0]}, activity, db)
        db.flush()

        assert activity_streams_crud.get_activity_samples(activity.id, db) is None

    def test_clear_deletes_the_samples_of_the_activity_only(self, db: Session):
        owner = user_factory.make_user(db).id
        activity = activity_factory.make_activity(db, owner)
        other = activity_factory.make_activity(db, owner, start_time=activity_factory.DEFAULT_START + timedelta(days=1))
        activity_factory.make_samples(db, activity, [0], heart_rate=[1])
        activity_factory.make_samples(db, other, [0], heart_rate=[2])

        activity_streams_integration.samples_ingestion_contributor().clear(activity.id, db)

        assert activity_streams_crud.get_activity_samples(activity.id, db) is None
        assert activity_streams_crud.get_activity_samples(other.id, db) is not None

    def test_only_the_samples_contributor_stores_streams(self):
        keys = [contributor.key for contributor in contributor_registry.activity_ingestion_contributors()]

        assert "samples" in keys
        assert "streams" not in keys
