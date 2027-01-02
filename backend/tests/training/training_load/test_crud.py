"""Storing and reading the training effort of activities, on PostgreSQL."""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as constants
import modules.training.training_load.crud as crud
import modules.training.training_load.models as models
from tests._factories.activities import make_activity, make_samples
from tests._factories.training import make_effort

_EFFORT = activity_streams_contracts.TrainingEffort(
    hr_min_bpm=120, hr_seconds=(10.0, 20.5), normalized_graded_speed=2.5, moving_seconds=28.0
)


def _stamp(db, activity) -> datetime:
    return dict(activity_streams_integration.list_samples_stamps(db))[activity.id]


class TestUpsertEffort:
    def test_stores_the_effort_at_the_current_version(self, db, user):
        activity = make_activity(db, user.id)

        crud.upsert_effort(activity.id, user.id, _EFFORT, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert (
            row.user_id,
            row.hr_min_bpm,
            row.hr_seconds,
            row.normalized_graded_speed,
            row.moving_seconds,
            row.effort_version,
        ) == (user.id, 120, [10.0, 20.5], 2.5, 28.0, constants.EFFORT_VERSION)

    def test_stores_the_stamp_of_the_samples_it_was_computed_from(self, db, user):
        activity = make_activity(db, user.id)
        stamp = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)

        crud.upsert_effort(activity.id, user.id, dataclasses.replace(_EFFORT, samples_stored_at=stamp), db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert row.samples_stored_at == stamp
        assert crud.get_efforts([activity.id], db)[activity.id].samples_stored_at == stamp

    def test_stores_and_reads_the_trim_window_it_was_computed_from(self, db, user):
        activity = make_activity(db, user.id)

        crud.upsert_effort(activity.id, user.id, dataclasses.replace(_EFFORT, trim_window=(30_000, 60_000)), db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert (row.trim_start_ms, row.trim_end_ms) == (30_000, 60_000)
        assert crud.get_efforts([activity.id], db)[activity.id].trim_window == (30_000, 60_000)

    def test_replacing_a_trimmed_effort_clears_its_trim_window(self, db, user):
        activity = make_activity(db, user.id)
        crud.upsert_effort(activity.id, user.id, dataclasses.replace(_EFFORT, trim_window=(30_000, 60_000)), db)

        crud.upsert_effort(activity.id, user.id, _EFFORT, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert (row.trim_start_ms, row.trim_end_ms) == (None, None)
        assert crud.get_efforts([activity.id], db)[activity.id].trim_window is None

    def test_replaces_the_effort_it_already_has(self, db, user):
        activity = make_activity(db, user.id)
        make_effort(db, activity)
        speed_only = activity_streams_contracts.TrainingEffort(
            hr_min_bpm=None, hr_seconds=None, normalized_graded_speed=4.0, moving_seconds=600.0
        )

        crud.upsert_effort(activity.id, user.id, speed_only, db)

        assert crud.get_efforts([activity.id], db) == {activity.id: speed_only}

    def test_stores_the_meters_and_seconds_at_each_heart_rate(self, db, user):
        activity = make_activity(db, user.id)
        paced = dataclasses.replace(_EFFORT, hr_graded_meters=(22.5, 60.25), hr_moving_seconds=(9.0, 20.5))

        crud.upsert_effort(activity.id, user.id, paced, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert (row.hr_graded_meters, row.hr_moving_seconds) == ([22.5, 60.25], [9.0, 20.5])
        assert crud.get_efforts([activity.id], db) == {activity.id: paced}

    def test_replacing_an_effort_clears_the_meters_and_seconds_the_new_one_lacks(self, db, user):
        activity = make_activity(db, user.id)
        make_effort(db, activity, hr_graded_meters=(10800.0,), hr_moving_seconds=(3600.0,))

        crud.upsert_effort(activity.id, user.id, _EFFORT, db)

        assert crud.get_efforts([activity.id], db) == {activity.id: _EFFORT}

    def test_stores_the_recorded_time(self, db, user):
        activity = make_activity(db, user.id)
        recorded = dataclasses.replace(_EFFORT, recorded_seconds=45.5)

        crud.upsert_effort(activity.id, user.id, recorded, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert row.recorded_seconds == 45.5
        assert crud.get_efforts([activity.id], db) == {activity.id: recorded}

    @pytest.mark.parametrize(
        ("speed", "seconds"), [pytest.param(3.0, None, id="speed alone"), pytest.param(None, 600.0, id="time alone")]
    )
    def test_a_speed_and_its_moving_time_are_stored_together_or_not_at_all(self, db, user, speed, seconds):
        activity = make_activity(db, user.id)
        half = dataclasses.replace(_EFFORT, normalized_graded_speed=speed, moving_seconds=seconds)

        with pytest.raises(IntegrityError, match="ck_training_activity_efforts_speed_with_moving_seconds"):
            crud.upsert_effort(activity.id, user.id, half, db)

    def test_a_recorded_time_without_a_histogram_is_refused(self, db, user):
        activity = make_activity(db, user.id)
        recorded_only = dataclasses.replace(_EFFORT, hr_min_bpm=None, hr_seconds=None, recorded_seconds=45.5)

        with pytest.raises(IntegrityError, match="ck_training_activity_efforts_recorded_with_histogram"):
            crud.upsert_effort(activity.id, user.id, recorded_only, db)

    def test_stores_a_rejected_heart_rate(self, db, user):
        activity = make_activity(db, user.id)
        rejected = activity_streams_contracts.TrainingEffort(
            hr_min_bpm=None, hr_seconds=None, normalized_graded_speed=3.0, moving_seconds=600.0, hr_rejected=True
        )

        crud.upsert_effort(activity.id, user.id, rejected, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert row.hr_rejected is True
        assert crud.get_efforts([activity.id], db) == {activity.id: rejected}

    def test_a_rejected_heart_rate_with_a_histogram_is_refused(self, db, user):
        activity = make_activity(db, user.id)

        with pytest.raises(IntegrityError, match="ck_training_activity_efforts_hr_rejected_without_histogram"):
            crud.upsert_effort(activity.id, user.id, dataclasses.replace(_EFFORT, hr_rejected=True), db)


class TestGetEfforts:
    def test_returns_the_effort_of_each_activity_that_has_one(self, db, user):
        with_effort = make_activity(db, user.id)
        without = make_activity(db, user.id)
        crud.upsert_effort(with_effort.id, user.id, _EFFORT, db)

        assert crud.get_efforts([with_effort.id, without.id], db) == {with_effort.id: _EFFORT}

    def test_an_effort_of_version_3_is_read_with_its_histogram_and_no_recorded_time(self, db, user):
        activity = make_activity(db, user.id)
        crud.upsert_effort(activity.id, user.id, _EFFORT, db)
        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        row.effort_version = 3
        db.flush()

        stored = crud.get_efforts([activity.id], db)[activity.id]

        assert (stored.hr_seconds, stored.recorded_seconds) == ((10.0, 20.5), None)

    def test_no_ids_read_nothing(self, db):
        assert crud.get_efforts([], db) == {}


class TestGetCurrentEfforts:
    def test_an_effort_of_an_older_version_is_absent_and_one_of_a_later_version_is_not(self, db, user):
        activity_ids = {}
        for version in (constants.EFFORT_VERSION - 1, constants.EFFORT_VERSION, constants.EFFORT_VERSION + 1):
            activity = make_activity(db, user.id)
            crud.upsert_effort(activity.id, user.id, _EFFORT, db)
            db.get(models.TrainingActivityEffort, activity.id).effort_version = version
            activity_ids[version] = activity.id
        db.flush()

        assert crud.get_current_efforts(activity_ids.values(), db) == {
            activity_ids[constants.EFFORT_VERSION]: _EFFORT,
            activity_ids[constants.EFFORT_VERSION + 1]: _EFFORT,
        }

    def test_no_ids_read_nothing(self, db):
        assert crud.get_current_efforts([], db) == {}


class TestDeleteEffort:
    def test_deletes_the_effort(self, db, user):
        activity = make_activity(db, user.id)
        make_effort(db, activity)

        crud.delete_effort(activity.id, db)

        assert crud.get_efforts([activity.id], db) == {}

    def test_an_activity_without_an_effort_is_left_alone(self, db):
        crud.delete_effort(uuid.uuid4(), db)


class TestListCurrentEffortIds:
    def test_an_effort_of_an_older_version_is_not_current(self, db, user):
        current = make_activity(db, user.id)
        older = make_activity(db, user.id)
        missing = make_activity(db, user.id)
        for activity in (current, older):
            make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])
        stamps = {activity.id: _stamp(db, activity) for activity in (current, older)}
        make_effort(db, current)
        make_effort(db, older)
        row = db.get(models.TrainingActivityEffort, older.id)
        assert row is not None
        row.effort_version = constants.EFFORT_VERSION - 1
        db.flush()

        assert crud.list_current_effort_ids({**stamps, missing.id: _stamp(db, current)}, db) == {current.id}

    # Version 2 has no meters at each heart rate, version 3 no recorded time.
    @pytest.mark.parametrize("version", [2, 3])
    def test_an_effort_of_a_version_that_lacks_a_value_is_not_current(self, db, user, version):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, activity)
        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        row.effort_version = version
        db.flush()

        assert crud.list_current_effort_ids({activity.id: _stamp(db, activity)}, db) == set()

    def test_an_effort_whose_samples_were_replaced_since_is_not_current(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, activity)
        stamps = {activity.id: _stamp(db, activity) + timedelta(seconds=1)}

        assert crud.list_current_effort_ids(stamps, db) == set()

    def test_an_effort_with_the_stamp_of_its_samples_is_current(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, activity)
        stamps = {activity.id: _stamp(db, activity)}

        assert crud.list_current_effort_ids(stamps, db) == {activity.id}

    def test_an_effort_without_a_stamp_is_not_current(self, db, user):
        activity = make_activity(db, user.id)
        make_samples(db, activity, [0, 1000], heart_rate=[120.0, 120.0])
        make_effort(db, activity)
        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        row.samples_stored_at = None
        db.flush()
        stamps = {activity.id: _stamp(db, activity)}

        assert crud.list_current_effort_ids(stamps, db) == set()

    def test_no_stamps_read_nothing(self, db):
        assert crud.list_current_effort_ids({}, db) == set()
