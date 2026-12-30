"""How writers of a user's default gear settings lock, on PostgreSQL.

Every writer locks the gear before the settings row, and the settings row before it deletes or adds assignments, so two
writers never each hold a row the other waits for. An edit reads the
types of the gear it assigns under a lock, so a gear type change committed meanwhile is the type it checks.
"""

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.gears.gear.crud as gear_crud
import modules.gears.gear.schema as gear_schema
import modules.gears.gear.service as gear_service
import modules.users.users_default_gear.crud as crud
import modules.users.users_default_gear.models as models
import modules.users.users_default_gear.schema as schema
import modules.users.users_default_gear.service as service
from tests._factories.gears import gear_payload, make_gear
from tests._factories.ingestion import default_gear_of, set_default_gear
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, run_while_held, wait_until_a_session_waits_for_a_lock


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


def _default_gear(factory, user_id):
    with factory() as db:
        return default_gear_of(service.get_default_gear(user_id, db))


def test_a_default_gear_edit_and_the_deletion_of_strava_gear_do_not_deadlock(committed_sessions, monkeypatch):
    with committed_sessions() as db:
        user = make_user(db)
        gear = gear_crud.create_gear(gear_payload("Run", gear_type="shoes", strava_gear_id="s1"), user.id, db)
        set_default_gear(db, user.id, run=[gear.id])
        db.commit()

    def delete(db) -> None:
        gear_service.delete_all_strava_gear_for_user(user.id, db)
        db.commit()

    edit, deletion = run_while_held(
        committed_sessions,
        monkeypatch,
        gear_crud,
        "get_gear_types",
        lambda db: service.edit_default_gear(
            schema.UserDefaultGearUpdate(assignments=[{"activity_type": "walk", "gear_ids": [gear.id]}]),
            user.id,
            db,
            if_match="*",
        ),
        delete,
    )

    assert (edit.error, deletion.error) == (None, None)
    assert _default_gear(committed_sessions, user.id) == {}


def test_filling_the_default_gear_and_deleting_a_gear_do_not_deadlock(committed_sessions, monkeypatch):
    with committed_sessions() as db:
        user = make_user(db)
        gear = make_gear(db, user.id, gear_type="shoes")
        set_default_gear(db, user.id, run=[gear.id])
        db.commit()

    def fill(db) -> None:
        service.stage_default_gear_fill([(activity_constants.ActivityType.WALK, gear.id)], user.id, db)
        db.commit()

    filled, deletion = run_while_held(
        committed_sessions,
        monkeypatch,
        crud,
        "get_user_default_gear_for_update",
        fill,
        lambda db: gear_service.delete_gear(gear.id, user.id, db, if_match="*"),
    )

    assert (filled.error, deletion.error) == (None, None)
    assert _default_gear(committed_sessions, user.id) == {}
