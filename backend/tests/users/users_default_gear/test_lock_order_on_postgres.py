"""The order in which writers lock a user's default gear settings and their assignments, on PostgreSQL.

An edit of the default gear locks the settings row before it deletes or adds assignments, so every writer of the
assignments takes the settings row first and two writers never each hold a row the other waits for.
"""

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

import modules.users.users_default_gear.crud as crud
import modules.users.users_default_gear.models as models
from tests._factories.gears import make_gear
from tests._factories.ingestion import set_default_gear
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock


def _assignment_is_free(factory, gear_id) -> bool:
    with factory() as probe:
        try:
            probe.execute(
                select(models.UsersDefaultGearAssignment.gear_id)
                .where(models.UsersDefaultGearAssignment.gear_id == gear_id)
                .with_for_update(nowait=True)
            )
        except OperationalError:
            return False
        return True


def test_clearing_a_gear_locks_the_settings_before_its_assignments(committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        shoes = make_gear(db, user.id, gear_type="shoes")
        set_default_gear(db, user.id, run=[shoes.id])
        db.commit()

    with committed_sessions() as holder:
        holder.execute(
            select(models.UsersDefaultGear.id).where(models.UsersDefaultGear.user_id == user.id).with_for_update()
        )

        def clear() -> None:
            with committed_sessions() as db:
                crud.clear_gears([shoes.id], user.id, db)
                db.commit()

        worker = Worker(clear)
        wait_until_a_session_waits_for_a_lock(committed_sessions)
        assignment_free = _assignment_is_free(committed_sessions, shoes.id)
        holder.rollback()
    worker.join()

    assert worker.error is None
    assert assignment_free is True
