"""The order in which writers lock a user's activities, on PostgreSQL.

Every writer that locks more than one activity takes the top-level activities first and the legs after them, each in
id order, so two writers never each hold a row the other waits for. Each test holds one row the writer needs and lets
the writer run until it waits for it, then checks which of the other rows the writer already holds: none that comes
after the held row in that order. Activity ids are random, so each test arranges rows until their ids are in the order
it needs.
"""

import itertools
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import jasil.runtime as platform_runtime
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity.service as activity_service
import modules.activities.activity_ingestion.migration_service as activity_ingestion_migration
from tests._factories.activities import make_activity_at, make_multisport
from tests._factories.gears import make_gear
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

_START = datetime(2026, 3, 1, 8, tzinfo=UTC)
_RUN_LEG = {"activity_type": activity_constants.ActivityType.RUN.stored, "distance": 10000, "minutes": 60}


def _arranged_until[T](arrange: Callable[[Callable[[Session], T]], T], step: Callable[[Session], T], wanted) -> T:
    """Run an arranging step, each time with new rows, until its result is what ``wanted`` asks."""
    for _ in range(50):
        result = arrange(step)
        if wanted(result):
            return result
    raise AssertionError("the activity ids never came out in the order the test needs")


def _is_free(factory: sessionmaker[Session], activity_id: uuid.UUID) -> bool:
    with factory() as probe:
        try:
            probe.execute(
                select(activity_models.Activity.id)
                .where(activity_models.Activity.id == activity_id)
                .with_for_update(nowait=True)
            )
        except OperationalError:
            return False
        return True


def _held_by_the_writer(
    factory: sessionmaker[Session],
    held: uuid.UUID,
    work: Callable[[Session], Any],
    probed: Sequence[uuid.UUID],
) -> set[uuid.UUID]:
    """Hold ``held`` while ``work`` runs until it waits for it, and return the rows of ``probed`` it holds by then."""
    with factory() as holder:
        holder.execute(select(activity_models.Activity.id).where(activity_models.Activity.id == held).with_for_update())

        def write() -> None:
            with factory() as db:
                work(db)
                db.commit()

        worker = Worker(write)
        wait_until_a_session_waits_for_a_lock(factory)
        holding = {activity_id for activity_id in probed if not _is_free(factory, activity_id)}
        holder.rollback()
    worker.join()
    assert worker.error is None
    return holding


def _set_gear(db: Session, activity_ids: Sequence[uuid.UUID], gear_id: uuid.UUID) -> None:
    db.add_all(activity_models.ActivityGear(activity_id=activity_id, gear_id=gear_id) for activity_id in activity_ids)


class TestAWriterLocksTopLevelActivitiesBeforeLegs:
    def _multisport_with_a_leg_below_it(self, arrange, owner):
        return _arranged_until(
            arrange,
            lambda db: make_multisport(db, owner.id, start=_START),
            lambda made: any(leg.id < made[0].id for leg in made[1]),
        )

    def test_a_gear_assignment_waits_for_a_multisport_activity_before_locking_its_leg(
        self, committed_sessions, arrange, owner
    ):
        parent, legs = self._multisport_with_a_leg_below_it(arrange, owner)
        leg = min(legs, key=lambda leg: leg.id)
        gear = arrange(lambda db: make_gear(db, owner.id))

        holding = _held_by_the_writer(
            committed_sessions,
            parent.id,
            lambda db: activity_crud.assign_gear(owner.id, {parent.id: [gear.id], leg.id: [gear.id]}, {}, db),
            [leg.id],
        )

        assert holding == set()

    def test_clearing_a_gear_waits_for_a_multisport_activity_before_locking_its_leg(
        self, committed_sessions, arrange, owner
    ):
        parent, legs = self._multisport_with_a_leg_below_it(arrange, owner)
        leg = min(legs, key=lambda leg: leg.id)
        gear = arrange(lambda db: make_gear(db, owner.id))
        arrange(lambda db: _set_gear(db, [parent.id, leg.id], gear.id))

        holding = _held_by_the_writer(
            committed_sessions,
            parent.id,
            lambda db: activity_crud.clear_gear_from_activities(gear.id, owner.id, 10, db),
            [leg.id],
        )

        assert holding == set()

    def test_a_strava_delete_waits_for_a_stand_alone_activity_before_locking_a_leg(
        self, committed_sessions, arrange, owner
    ):
        standalone = arrange(lambda db: make_activity_at(db, owner.id, _START, strava_activity_id=1000))
        strava_ids = itertools.count(2000)
        _, (leg,) = _arranged_until(
            arrange,
            lambda db: make_multisport(
                db,
                owner.id,
                start=_START + timedelta(days=1),
                legs=[{**_RUN_LEG, "strava_activity_id": next(strava_ids)}],
            ),
            lambda made: made[1][0].id < standalone.id,
        )

        holding = _held_by_the_writer(
            committed_sessions,
            standalone.id,
            lambda db: activity_crud.delete_all_strava_activities_for_user(owner.id, db, limit=100),
            [leg.id],
        )

        assert holding == set()


class TestAWriterLocksLegsInIdOrder:
    def test_a_merge_of_two_multisport_activities_locks_the_legs_of_both_in_id_order(
        self, committed_sessions, arrange, owner
    ):
        first = arrange(lambda db: make_multisport(db, owner.id, start=_START))
        second = arrange(lambda db: make_multisport(db, owner.id, start=_START))
        # The kept activity is the one stored first: make it the one with the lowest leg, which the merge locks
        # first, so a merge that locks the merged activity's legs before it is caught holding them.
        (kept, kept_legs), (_, merged_legs) = sorted((first, second), key=lambda made: min(leg.id for leg in made[1]))
        arrange(
            lambda db: db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == kept.id)
                .values(created_at=_START - timedelta(days=1))
            )
        )
        storage = platform_runtime.get_active_platform().storage

        holding = _held_by_the_writer(
            committed_sessions,
            min(leg.id for leg in kept_legs),
            lambda _db: activity_ingestion_migration.merge_same_efforts(owner.id, storage),
            [leg.id for leg in merged_legs],
        )

        assert holding == set()

    def test_the_lock_for_a_recompute_takes_the_legs_in_id_order(self, committed_sessions, arrange, owner):
        parent, legs = _arranged_until(
            arrange,
            lambda db: make_multisport(db, owner.id, start=_START),
            lambda made: min(made[1], key=lambda leg: leg.id) != made[1][0],
        )
        lowest = min(legs, key=lambda leg: leg.id)

        holding = _held_by_the_writer(
            committed_sessions,
            lowest.id,
            lambda db: activity_service.lock_for_recompute(parent.id, None, 0, db),
            [leg.id for leg in legs if leg.id != lowest.id],
        )

        assert holding == set()

    def test_filling_the_heart_rate_source_locks_the_legs_in_id_order(self, committed_sessions, arrange, owner):
        parent, legs = _arranged_until(
            arrange,
            lambda db: make_multisport(db, owner.id, start=_START),
            lambda made: min(made[1], key=lambda leg: leg.id) != made[1][0],
        )
        lowest = min(legs, key=lambda leg: leg.id)

        holding = _held_by_the_writer(
            committed_sessions,
            lowest.id,
            lambda db: activity_crud.fill_heart_rate_source(
                parent.id, uuid.uuid4(), activity_constants.HeartRateSource.WRIST, db
            ),
            [leg.id for leg in legs if leg.id != lowest.id],
        )

        assert holding == set()
