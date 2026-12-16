"""How writers of a user's default gear settings lock, on PostgreSQL.

An edit of the default gear locks the settings row before it deletes or adds assignments, so every writer of the
assignments takes the settings row first and two writers never each hold a row the other waits for. An edit reads the
types of the gear it assigns under a lock, so a gear type change committed meanwhile is the type it checks.
"""

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

import core.exceptions as core_exceptions
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.schema as gear_schema
import modules.users.users_default_gear.crud as crud
import modules.users.users_default_gear.models as models
import modules.users.users_default_gear.schema as schema
import modules.users.users_default_gear.service as service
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


def test_a_default_gear_edit_sees_a_gear_type_change_committed_meanwhile(committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        shoes = make_gear(db, user.id, gear_type="shoes")
        db.commit()

    def edit() -> None:
        with committed_sessions() as db:
            service.edit_default_gear(
                schema.UserDefaultGearUpdate(assignments=[{"activity_type": "run", "gear_ids": [shoes.id]}]),
                user.id,
                db,
                if_match="*",
            )

    with committed_sessions() as holder:
        gear_crud.lock_gear(shoes.id, user.id, holder)
        gear_crud.edit_gear(
            shoes.id, gear_schema.GearUpdate(gear_type=gear_schema.GearType.BIKE), user.id, holder, if_match="*"
        )
        worker = Worker(edit)
        wait_until_a_session_waits_for_a_lock(committed_sessions)
        holder.commit()
    worker.join()

    assert isinstance(worker.error, core_exceptions.InvalidInputError)
