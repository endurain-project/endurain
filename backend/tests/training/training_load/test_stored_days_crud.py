"""The stored daily loads of a user and the counter that says whether they are current."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

import modules.activities.activity.constants as activity_constants
import modules.training.training_load.crud as crud
import modules.training.training_load.models as models
from tests._factories.users import make_user

_TYPE = activity_constants.ActivityType
_DAY = date(2025, 3, 10)
_NEXT_DAY = _DAY + timedelta(days=1)


def _computation(db, user_id):
    return db.get(models.TrainingLoadComputation, user_id)


class TestComputation:
    def test_a_new_user_has_nothing_to_compute(self, db, user):
        computation = crud.get_computation(user.id, db)

        assert computation is not None
        assert (computation.requested_version, computation.computed_version) == (1, 1)
        assert not computation.pending

    def test_a_request_makes_the_stored_days_pending(self, db, user):
        crud.request_recompute(user.id, db)
        crud.request_recompute(user.id, db)

        computation = crud.get_computation(user.id, db)
        assert computation is not None
        assert (computation.requested_version, computation.computed_version, computation.pending) == (3, 1, True)

    def test_a_request_for_a_user_without_a_row_stages_nothing(self, db, user):
        db.delete(_computation(db, user.id))
        db.flush()

        crud.request_recompute(user.id, db)

        assert crud.get_computation(user.id, db) is None

    def test_marking_a_version_computed_clears_the_request_it_covers(self, db, user):
        crud.request_recompute(user.id, db)

        assert crud.mark_computed(user.id, 2, db) is True

        computation = crud.get_computation(user.id, db)
        assert computation is not None
        assert (computation.computed_version, computation.pending) == (2, False)
        assert computation.computed_at is not None

    def test_a_later_request_stays_pending_after_an_earlier_one_is_computed(self, db, user):
        crud.request_recompute(user.id, db)
        crud.request_recompute(user.id, db)

        crud.mark_computed(user.id, 2, db)

        computation = crud.get_computation(user.id, db)
        assert computation is not None
        assert computation.pending

    def test_an_older_version_is_not_marked_over_a_newer_one(self, db, user):
        crud.request_recompute(user.id, db)
        crud.mark_computed(user.id, 2, db)

        assert crud.mark_computed(user.id, 1, db) is False
        computation = crud.get_computation(user.id, db)
        assert computation is not None
        assert computation.computed_version == 2

    def test_the_same_version_is_marked_again_by_a_refresh(self, db, user):
        assert crud.mark_computed(user.id, 1, db) is True

    def test_a_user_without_a_row_has_no_computation(self, db, user):
        db.delete(_computation(db, user.id))
        db.flush()

        assert crud.get_computation(user.id, db) is None


class TestDays:
    def test_it_stores_the_days_given(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0, _DAY + timedelta(days=1): 80.5}, {}, db)

        assert crud.get_daily_loads(user.id, _DAY + timedelta(days=1), db) == {
            _DAY: 50.0,
            _DAY + timedelta(days=1): 80.5,
        }

    def test_it_replaces_changed_days_and_drops_the_ones_not_given(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0, _DAY + timedelta(days=1): 80.5}, {}, db)

        crud.replace_days(user.id, {_DAY: 60.0, _DAY + timedelta(days=2): 10.0}, {}, db)

        assert crud.get_daily_loads(user.id, _DAY + timedelta(days=2), db) == {
            _DAY: 60.0,
            _DAY + timedelta(days=2): 10.0,
        }

    def test_the_days_after_the_end_are_not_read(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0, _DAY + timedelta(days=1): 80.5}, {}, db)

        assert crud.get_daily_loads(user.id, _DAY, db) == {_DAY: 50.0}

    def test_the_days_of_another_user_are_untouched(self, db, user, other):
        crud.replace_days(other.id, {_DAY: 30.0}, {}, db)

        crud.replace_days(user.id, {}, {}, db)

        assert crud.get_daily_loads(other.id, _DAY, db) == {_DAY: 30.0}


class TestDayTypes:
    """The load of each activity type of the stored days."""

    @staticmethod
    def _rows(db):
        """Where each stored row is: writing a row, even with the values it has, moves it."""
        return [
            db.execute(text("SELECT id, ctid::text FROM training_load_days ORDER BY id")).all(),
            db.execute(text("SELECT id, ctid::text FROM training_load_day_types ORDER BY id")).all(),
        ]

    def test_it_stores_the_load_of_each_type_of_a_day(self, db, user):
        by_type = {_DAY: {_TYPE.RUN: 20.25, _TYPE.RIDE: 30.0}, _NEXT_DAY: {_TYPE.STRENGTH_TRAINING: 0.1 + 0.2}}

        crud.replace_days(user.id, {_DAY: 50.25, _NEXT_DAY: 0.1 + 0.2}, by_type, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == by_type

    def test_a_stored_day_whose_load_does_not_change_gets_its_types(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0}, {}, db)

        crud.replace_days(user.id, {_DAY: 50.0}, {_DAY: {_TYPE.RUN: 50.0}}, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == {_DAY: {_TYPE.RUN: 50.0}}

    def test_a_type_whose_load_changes_is_replaced_and_the_others_stay(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0}, {_DAY: {_TYPE.RUN: 20.0, _TYPE.RIDE: 30.0}}, db)

        crud.replace_days(user.id, {_DAY: 55.0}, {_DAY: {_TYPE.RUN: 25.0, _TYPE.RIDE: 30.0}}, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == {_DAY: {_TYPE.RUN: 25.0, _TYPE.RIDE: 30.0}}

    def test_a_type_a_day_no_longer_has_is_dropped(self, db, user):
        crud.replace_days(user.id, {_DAY: 50.0}, {_DAY: {_TYPE.RUN: 20.0, _TYPE.RIDE: 30.0}}, db)

        crud.replace_days(user.id, {_DAY: 30.0}, {_DAY: {_TYPE.RIDE: 30.0}}, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == {_DAY: {_TYPE.RIDE: 30.0}}

    def test_a_type_dropped_from_one_day_stays_on_the_others(self, db, user):
        both = {_TYPE.RUN: 20.0, _TYPE.RIDE: 30.0}
        crud.replace_days(user.id, {_DAY: 50.0, _NEXT_DAY: 50.0}, {_DAY: both, _NEXT_DAY: both}, db)
        by_type = {_DAY: {_TYPE.RIDE: 30.0}, _NEXT_DAY: {_TYPE.RUN: 20.0}}

        crud.replace_days(user.id, {_DAY: 30.0, _NEXT_DAY: 20.0}, by_type, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == by_type

    def test_the_types_of_a_day_go_with_the_day(self, db, user):
        by_type = {_DAY: {_TYPE.RUN: 50.0}, _NEXT_DAY: {_TYPE.RUN: 80.0}}
        crud.replace_days(user.id, {_DAY: 50.0, _NEXT_DAY: 80.0}, by_type, db)

        crud.replace_days(user.id, {_NEXT_DAY: 80.0}, {_NEXT_DAY: {_TYPE.RUN: 80.0}}, db)

        assert crud.get_loads_by_type(user.id, None, None, db) == {_NEXT_DAY: {_TYPE.RUN: 80.0}}

    def test_the_same_days_again_write_nothing(self, db, user):
        loads = {_DAY: 50.0, _NEXT_DAY: 80.0}
        by_type = {_DAY: {_TYPE.RUN: 20.0, _TYPE.RIDE: 30.0}, _NEXT_DAY: {_TYPE.RUN: 80.0}}
        crud.replace_days(user.id, loads, by_type, db)
        before = self._rows(db)

        crud.replace_days(user.id, loads, by_type, db)

        assert self._rows(db) == before
        assert [len(rows) for rows in before] == [2, 3]

    def test_only_the_days_between_the_bounds_are_read(self, db, user):
        days = [_DAY + timedelta(days=n) for n in range(4)]
        by_type = {day: {_TYPE.RUN: 50.0} for day in days}
        crud.replace_days(user.id, dict.fromkeys(days, 50.0), by_type, db)

        assert set(crud.get_loads_by_type(user.id, days[1], days[2], db)) == {days[1], days[2]}

    def test_the_types_of_another_user_are_untouched(self, db, user, other):
        crud.replace_days(other.id, {_DAY: 30.0}, {_DAY: {_TYPE.RUN: 30.0}}, db)
        crud.replace_days(user.id, {_DAY: 50.0}, {_DAY: {_TYPE.RUN: 50.0}}, db)

        crud.replace_days(user.id, {}, {}, db)

        assert crud.get_loads_by_type(other.id, None, None, db) == {_DAY: {_TYPE.RUN: 30.0}}
        assert crud.get_loads_by_type(user.id, None, None, db) == {}


class TestDueUsers:
    @pytest.fixture
    def now(self):
        return datetime(2026, 12, 21, 12, tzinfo=UTC)

    def _fresh(self, db, user_id, now):
        _computation(db, user_id).computed_at = now
        db.flush()

    def test_it_lists_pending_and_stale_users_and_not_fresh_ones(self, db, now):
        pending, stale, fresh, never = (make_user(db) for _ in range(4))
        for computed in (pending, stale, fresh, never):
            self._fresh(db, computed.id, now)
        crud.request_recompute(pending.id, db)
        _computation(db, stale.id).computed_at = now - timedelta(days=2)
        row = _computation(db, never.id)
        row.computed_version, row.computed_at = None, None
        db.flush()

        due = crud.list_due_user_ids(now - timedelta(days=1), 10, db)

        assert set(due) >= {pending.id, stale.id, never.id}
        assert fresh.id not in due

    def test_the_pending_users_come_first(self, db, now):
        stale, pending = make_user(db), make_user(db)
        self._fresh(db, pending.id, now)
        _computation(db, stale.id).computed_at = now - timedelta(days=30)
        db.flush()
        crud.request_recompute(pending.id, db)

        due = crud.list_due_user_ids(now - timedelta(days=1), 10, db)

        assert due.index(pending.id) < due.index(stale.id)

    def test_it_lists_at_most_the_limit(self, db, now):
        for _ in range(3):
            crud.request_recompute(make_user(db).id, db)

        assert len(crud.list_due_user_ids(now, 2, db)) == 2
