"""Training thresholds against the real database: the value in force on a date, and the one-value-per-slot rule."""

import uuid
from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

import core.database as core_database
import core.exceptions as core_exceptions
import modules.training.training_thresholds.contracts as contracts
import modules.training.training_thresholds.crud as crud
import modules.training.training_thresholds.schema as schema
from tests._factories.activities import make_activity
from tests._factories.training import make_detected_threshold, make_threshold


class TestCreate:
    def test_a_created_value_is_entered_and_names_no_activity(self, db, user):
        row = make_threshold(db, user.id)

        assert (row.source, row.activity_id) == ("entered", None)

    @pytest.mark.parametrize("sport", [None, "bike"])
    def test_a_second_value_for_the_same_slot_is_a_conflict(self, db, user, sport):
        make_threshold(db, user.id, sport=sport)

        with pytest.raises(core_exceptions.ConflictError):
            make_threshold(db, user.id, sport=sport, value=185)

    def test_the_same_date_for_another_sport_is_accepted(self, db, user):
        make_threshold(db, user.id)

        assert make_threshold(db, user.id, sport="bike").sport == "bike"


class TestListing:
    def test_the_page_and_the_count_follow_the_metric_filter(self, db, user, other):
        make_threshold(db, user.id)
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)
        make_threshold(db, other.id)

        everything = crud.get_thresholds_page(user.id, db, limit=10, offset=0)
        only_ftp = crud.get_thresholds_page(user.id, db, "ftp", limit=10, offset=0)

        assert (len(everything), crud.count_thresholds(user.id, db)) == (2, 2)
        assert ([t.metric for t in only_ftp], crud.count_thresholds(user.id, db, "ftp")) == (["ftp"], 1)
        assert len(crud.list_thresholds(user.id, db)) == 2


class TestWrites:
    def test_a_partial_update_changes_only_the_sent_fields(self, db, user):
        row = make_threshold(db, user.id, value=190)

        updated = crud.update_threshold(user.id, row.id, schema.TrainingThresholdUpdate(value=195), db, if_match='"1"')

        assert (updated.value, updated.effective_from, updated.version) == (195, row.effective_from, 2)

    def test_a_stale_if_match_is_refused(self, db, user):
        row = make_threshold(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.delete_threshold(user.id, row.id, db, if_match='"9"')

    def test_a_delete_removes_the_row(self, db, user):
        row = make_threshold(db, user.id)

        crud.delete_threshold(user.id, row.id, db, if_match='"1"')

        assert not crud.threshold_exists(user.id, row.id, db)

    def test_another_users_row_is_not_found(self, db, user, other):
        row = make_threshold(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            crud.get_threshold(user.id, row.id, db)


def _wanted(activity_id, **overrides):
    values = {
        "metric": "threshold_hr",
        "sport": "run",
        "value": 170,
        "effective_from": date(2025, 3, 1),
        "activity_id": activity_id,
    }
    values.update(overrides)
    return contracts.DetectedThreshold(**values)


def _detected(db, user_id):
    return [row for row in crud.list_thresholds(user_id, db) if row.source == "detected"]


class TestListEntered:
    def test_only_the_users_entered_values_are_listed(self, db, user, other):
        entered = make_threshold(db, user.id)
        make_detected_threshold(db, user.id)
        make_threshold(db, other.id)

        assert crud.list_entered_thresholds(user.id, db) == [entered]


class TestReplaceDetected:
    def test_new_values_are_inserted_as_detected_with_their_activity(self, db, user):
        activity = make_activity(db, user.id)

        changed = crud.replace_detected(user.id, [_wanted(activity.id)], db)

        stored = _detected(db, user.id)
        assert changed == 1
        assert [(row.metric, row.sport, row.value, row.activity_id, row.version) for row in stored] == [
            ("threshold_hr", "run", 170, activity.id, 1)
        ]

    def test_a_value_that_differs_is_updated_and_its_version_is_bumped(self, db, user):
        first = make_activity(db, user.id)
        second = make_activity(db, user.id)
        crud.replace_detected(user.id, [_wanted(first.id)], db)

        changed = crud.replace_detected(user.id, [_wanted(second.id, value=175)], db)

        stored = _detected(db, user.id)
        assert changed == 1
        assert [(row.value, row.activity_id, row.version) for row in stored] == [(175, second.id, 2)]

    def test_a_value_that_names_another_activity_is_updated(self, db, user):
        first = make_activity(db, user.id)
        second = make_activity(db, user.id)
        crud.replace_detected(user.id, [_wanted(first.id)], db)

        changed = crud.replace_detected(user.id, [_wanted(second.id)], db)

        assert changed == 1
        assert [row.activity_id for row in _detected(db, user.id)] == [second.id]

    def test_a_stored_value_that_is_not_wanted_is_deleted(self, db, user):
        kept = make_activity(db, user.id)
        dropped = make_activity(db, user.id)
        crud.replace_detected(
            user.id,
            [_wanted(kept.id), _wanted(dropped.id, effective_from=date(2025, 4, 1), value=175)],
            db,
        )

        changed = crud.replace_detected(user.id, [_wanted(kept.id)], db)

        assert changed == 1
        assert [row.effective_from for row in _detected(db, user.id)] == [date(2025, 3, 1)]

    def test_nothing_is_written_when_nothing_differs(self, db, user):
        activity = make_activity(db, user.id)
        crud.replace_detected(user.id, [_wanted(activity.id)], db)

        changed = crud.replace_detected(user.id, [_wanted(activity.id)], db)

        assert changed == 0
        assert [row.version for row in _detected(db, user.id)] == [1]

    def test_an_empty_list_deletes_every_detected_value_of_the_user(self, db, user):
        make_detected_threshold(db, user.id)

        assert crud.replace_detected(user.id, [], db) == 1
        assert _detected(db, user.id) == []

    def test_entered_values_and_other_users_values_are_left_alone(self, db, user, other):
        entered = make_threshold(db, user.id, metric="threshold_hr", sport="run", value=160)
        theirs = make_detected_threshold(db, other.id)

        crud.replace_detected(user.id, [], db)

        assert crud.list_thresholds(user.id, db) == [entered]
        assert crud.list_thresholds(other.id, db) == [theirs]

    def test_a_wanted_value_on_a_date_the_user_entered_is_a_conflict(self, db, user):
        make_threshold(db, user.id, metric="threshold_hr", sport="run", value=160, effective_from=date(2025, 3, 1))
        activity = make_activity(db, user.id)

        with pytest.raises(core_exceptions.ConflictError):
            crud.replace_detected(user.id, [_wanted(activity.id)], db)

    def test_a_value_from_an_activity_that_no_longer_exists_is_not_reported_as_a_duplicate(self, db, user):
        with pytest.raises(IntegrityError) as raised:
            crud.replace_detected(user.id, [_wanted(uuid.uuid4())], db)

        assert core_database.violated_constraint(raised.value) == "training_thresholds_activity_id_fkey"


class TestDeleteDetectedFrom:
    def test_the_values_of_the_sport_on_or_after_the_date_go_and_the_earlier_stay(self, db, user):
        early = make_detected_threshold(db, user.id, effective_from=date(2025, 1, 1), value=160)
        make_detected_threshold(db, user.id, effective_from=date(2025, 3, 1), value=165)
        make_detected_threshold(db, user.id, effective_from=date(2025, 5, 1), value=170)

        deleted = crud.delete_detected_from(user.id, "threshold_hr", "run", date(2025, 3, 1), db)

        assert deleted == 2
        assert _detected(db, user.id) == [early]

    def test_another_sport_metric_and_user_are_left_alone(self, db, user, other):
        bike = make_detected_threshold(db, user.id, sport="bike", effective_from=date(2025, 5, 1))
        ftp = make_detected_threshold(
            db, user.id, metric="ftp", sport="run", value=300, effective_from=date(2025, 5, 1)
        )
        theirs = make_detected_threshold(db, other.id, effective_from=date(2025, 5, 1))
        make_detected_threshold(db, user.id, effective_from=date(2025, 5, 1))

        crud.delete_detected_from(user.id, "threshold_hr", "run", date(2025, 1, 1), db)

        assert sorted(row.id for row in crud.list_thresholds(user.id, db)) == sorted([bike.id, ftp.id])
        assert crud.list_thresholds(other.id, db) == [theirs]

    def test_without_a_sport_the_values_of_every_sport_and_of_all_sports_go(self, db, user):
        make_detected_threshold(db, user.id, metric="max_hr", sport=None, value=190, effective_from=date(2025, 5, 1))
        make_detected_threshold(db, user.id, metric="max_hr", sport="run", value=185, effective_from=date(2025, 5, 1))
        before = make_detected_threshold(
            db, user.id, metric="max_hr", sport=None, value=180, effective_from=date(2025, 1, 1)
        )

        deleted = crud.delete_detected_from(user.id, "max_hr", None, date(2025, 3, 1), db)

        assert deleted == 2
        assert _detected(db, user.id) == [before]

    def test_entered_values_are_never_deleted(self, db, user):
        entered = make_threshold(db, user.id, metric="threshold_hr", sport="run", effective_from=date(2025, 5, 1))

        assert crud.delete_detected_from(user.id, "threshold_hr", "run", date(2025, 1, 1), db) == 0
        assert crud.list_thresholds(user.id, db) == [entered]
