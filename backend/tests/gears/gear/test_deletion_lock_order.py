"""Deleting a gear and changing the activities that carry it lock in one order, on PostgreSQL.

Every writer locks the activities before the gear, so an edit or an assignment and a deletion wait for each other
instead of deadlocking, and gear assigned while a deletion runs is unassigned with a new version, never silently.
"""

import pytest

import modules.activities.activity.crud as activity_crud
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.service as activity_service
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.service as gear_service
from tests._factories.activities import make_activity
from tests._factories.gears import make_gear
from tests._factories.users import make_user
from tests._helpers.concurrency import run_while_held

_RUN, _WALK = 1, 11


@pytest.fixture
def owner(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
    return created


@pytest.fixture
def shoes(committed_sessions, owner):
    with committed_sessions() as db:
        created = make_gear(db, owner.id, gear_type="shoes")
        db.commit()
    return created


def _activity(factory, owner, *gear_ids):
    with factory() as db:
        created = make_activity(db, owner.id, activity_type=_RUN, gear_ids=list(gear_ids))
        db.commit()
    return created


def _read(factory, owner, activity):
    with factory() as db:
        return activity_crud.get_activity_by_id_from_user_id(activity.id, owner.id, db)


def test_a_type_edit_and_a_gear_deletion_do_not_deadlock(committed_sessions, monkeypatch, owner, shoes):
    activity = _activity(committed_sessions, owner, shoes.id)

    edit, deletion = run_while_held(
        committed_sessions,
        monkeypatch,
        activity_crud,
        "lock_activities",
        lambda db: activity_service.edit_activity(
            activity.id, owner.id, activity_schema.ActivityEdit(activity_type="walk"), db, if_match="*"
        ),
        lambda db: gear_service.delete_gear(shoes.id, owner.id, db, if_match="*"),
    )

    assert (edit.error, deletion.error) == (None, None)
    stored = _read(committed_sessions, owner, activity)
    assert (stored.activity_type.value, stored.gear_ids) == ("walk", [])


def test_an_assignment_and_a_gear_deletion_do_not_deadlock(committed_sessions, monkeypatch, owner, shoes):
    activity = _activity(committed_sessions, owner, shoes.id)
    with committed_sessions() as db:
        other = make_gear(db, owner.id, nickname="Other shoes", gear_type="shoes")
        db.commit()

    def assign(db) -> None:
        activity_integration.assign_activities_gear(owner.id, {activity.id: [other.id]}, db)
        db.commit()

    assignment, deletion = run_while_held(
        committed_sessions,
        monkeypatch,
        activity_crud,
        "lock_activities",
        assign,
        lambda db: gear_service.delete_gear(shoes.id, owner.id, db, if_match="*"),
    )

    assert (assignment.error, deletion.error) == (None, None)
    assert _read(committed_sessions, owner, activity).gear_ids == [other.id]


def test_gear_assigned_while_its_deletion_runs_is_unassigned_with_a_new_version(
    committed_sessions, monkeypatch, owner, shoes
):
    activity = _activity(committed_sessions, owner)

    def assign(db) -> None:
        activity_integration.assign_activities_gear(owner.id, {activity.id: [shoes.id]}, db)
        db.commit()

    deletion, assignment = run_while_held(
        committed_sessions,
        monkeypatch,
        activity_crud,
        "clear_gear_from_activities",
        lambda db: gear_service.delete_gear(shoes.id, owner.id, db, if_match="*"),
        assign,
    )

    assert (deletion.error, assignment.error) == (None, None)
    with committed_sessions() as db:
        assert gear_crud.get_gear_user_by_id(owner.id, shoes.id, db) is None
    stored = _read(committed_sessions, owner, activity)
    # One move for the assignment and one for the deletion that took it back.
    assert (stored.gear_ids, stored.version) == ([], activity.version + 2)
