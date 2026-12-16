"""Storing and reading the training effort of activities, on PostgreSQL."""

import uuid

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.training.training_load.constants as constants
import modules.training.training_load.crud as crud
import modules.training.training_load.models as models
from tests._factories.activities import make_activity
from tests._factories.training import make_effort

_EFFORT = activity_streams_contracts.TrainingEffort(hr_min_bpm=120, hr_seconds=(10.0, 20.5), graded_speed=2.5)


class TestUpsertEffort:
    def test_stores_the_effort_at_the_current_version(self, db, user):
        activity = make_activity(db, user.id)

        crud.upsert_effort(activity.id, user.id, _EFFORT, db)

        row = db.get(models.TrainingActivityEffort, activity.id)
        assert row is not None
        assert (row.user_id, row.hr_min_bpm, row.hr_seconds, row.graded_speed, row.effort_version) == (
            user.id,
            120,
            [10.0, 20.5],
            2.5,
            constants.EFFORT_VERSION,
        )

    def test_replaces_the_effort_it_already_has(self, db, user):
        activity = make_activity(db, user.id)
        make_effort(db, activity)
        speed_only = activity_streams_contracts.TrainingEffort(hr_min_bpm=None, hr_seconds=None, graded_speed=4.0)

        crud.upsert_effort(activity.id, user.id, speed_only, db)

        assert crud.get_efforts([activity.id], db) == {activity.id: speed_only}


class TestGetEfforts:
    def test_returns_the_effort_of_each_activity_that_has_one(self, db, user):
        with_effort = make_activity(db, user.id)
        without = make_activity(db, user.id)
        crud.upsert_effort(with_effort.id, user.id, _EFFORT, db)

        assert crud.get_efforts([with_effort.id, without.id], db) == {with_effort.id: _EFFORT}

    def test_no_ids_read_nothing(self, db):
        assert crud.get_efforts([], db) == {}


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
        make_effort(db, current)
        make_effort(db, older)
        row = db.get(models.TrainingActivityEffort, older.id)
        assert row is not None
        row.effort_version = constants.EFFORT_VERSION - 1
        db.flush()

        assert crud.list_current_effort_ids([current.id, older.id, missing.id], db) == {current.id}

    def test_no_ids_read_nothing(self, db):
        assert crud.list_current_effort_ids([], db) == set()
