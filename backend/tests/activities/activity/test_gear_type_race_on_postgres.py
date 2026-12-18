"""An activity's gear stays fitting when its gear or its type changes at the same time as its gear is assigned.

Each test holds one write open, lets the other run until it waits for a lock, then commits the first: the second must
see the committed change, not the state it read before it.
"""

import dataclasses
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.service as activity_service
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.schema as gear_schema
from tests._factories.activities import make_activity
from tests._factories.gears import make_gear
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock


@dataclasses.dataclass(frozen=True)
class _Owner:
    id: uuid.UUID
    shoes: uuid.UUID
    run: uuid.UUID


@pytest.fixture
def owner(arrange) -> _Owner:
    """A user with a pair of shoes and a run."""

    def make(db: Session) -> _Owner:
        user = make_user(db, timezone="UTC")
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        run = make_activity(db, user.id)
        return _Owner(user.id, shoes.id, run.id)

    return arrange(make)


def _gear_ids(factory: sessionmaker[Session], owner: _Owner) -> list[uuid.UUID]:
    with factory() as db:
        activity = activity_crud.get_activity_by_id_from_user_id(owner.run, owner.id, db)
        assert activity is not None
        return activity.gear_ids


def _while_held(
    factory: sessionmaker[Session], hold: Callable[[Session], Any], work: Callable[[Session], Any]
) -> Worker:
    """Stage ``hold`` uncommitted, run ``work`` until it waits for a lock, then commit ``hold`` and let ``work`` end."""

    def write() -> Any:
        with factory() as db:
            result = work(db)
            db.commit()
            return result

    with factory() as holder:
        hold(holder)
        worker = Worker(write)
        wait_until_a_session_waits_for_a_lock(factory)
        holder.commit()
    worker.join()
    return worker


def _shoes_become_a_bike(owner: _Owner) -> Callable[[Session], None]:
    def change(db: Session) -> None:
        gear_crud.lock_gear(owner.shoes, owner.id, db)
        gear_crud.edit_gear(
            owner.shoes, gear_schema.GearUpdate(gear_type=gear_schema.GearType.BIKE), owner.id, db, if_match="*"
        )

    return change


def _shoes_on_the_run(owner: _Owner) -> Callable[[Session], Any]:
    return lambda db: activity_service.assign_gear(owner.id, {owner.run: [owner.shoes]}, db, source="test")


class TestAGearTypeChangeCommittedMeanwhile:
    def test_refuses_an_activity_edit_that_sets_the_gear(self, committed_sessions, owner):
        worker = _while_held(
            committed_sessions,
            _shoes_become_a_bike(owner),
            lambda db: activity_service.edit_activity(
                owner.run, owner.id, activity_schema.ActivityEdit(gear_ids=[owner.shoes]), db, if_match="*"
            ),
        )

        assert isinstance(worker.error, core_exceptions.InvalidInputError)
        assert _gear_ids(committed_sessions, owner) == []

    def test_leaves_the_gear_out_of_a_bulk_assignment(self, committed_sessions, owner):
        worker = _while_held(committed_sessions, _shoes_become_a_bike(owner), _shoes_on_the_run(owner))

        assert (worker.error, worker.result) == (None, 0)
        assert _gear_ids(committed_sessions, owner) == []


class TestAnActivityTypeChangeCommittedMeanwhile:
    def test_leaves_the_gear_out_of_a_bulk_assignment(self, committed_sessions, owner):
        def ride(db: Session) -> None:
            activity_crud.edit_activity(
                owner.id,
                owner.run,
                activity_schema.ActivityEdit(activity_type=activity_constants.ActivityType.RIDE),
                db,
                if_match="*",
            )

        worker = _while_held(committed_sessions, ride, _shoes_on_the_run(owner))

        assert (worker.error, worker.result) == (None, 0)
        assert _gear_ids(committed_sessions, owner) == []


class TestABulkAssignmentCommittedMeanwhile:
    def test_is_dropped_by_an_activity_type_change(self, committed_sessions, owner):
        worker = _while_held(
            committed_sessions,
            _shoes_on_the_run(owner),
            lambda db: activity_service.edit_activity(
                owner.run,
                owner.id,
                activity_schema.ActivityEdit(activity_type=activity_constants.ActivityType.RIDE),
                db,
                if_match="*",
            ),
        )

        assert worker.error is None
        assert _gear_ids(committed_sessions, owner) == []
