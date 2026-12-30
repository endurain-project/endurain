"""Default gear settings against the real database: one row per user, edits, and clearing deleted gears."""

import uuid

import pytest
from sqlalchemy import delete

import core.exceptions as core_exceptions
import modules.gears.gear.models as gear_models
import modules.users.users.models as users_models
import modules.users.users_default_gear.crud as crud
import modules.users.users_default_gear.schema as schema
from tests._factories.gears import make_gear
from tests._factories.ingestion import default_gear_of, set_default_gear
from tests._factories.users import make_user

_RUN = 1
_TREADMILL_RUN = 40


def _update(**gear_ids: list[uuid.UUID]) -> schema.UserDefaultGearUpdate:
    return schema.UserDefaultGearUpdate(
        assignments=[{"activity_type": activity_type, "gear_ids": ids} for activity_type, ids in gear_ids.items()]
    )


def _stored(db, user) -> schema.UserDefaultGearRead:
    db.expire_all()
    stored = crud.get_user_default_gear_by_user_id(user.id, db)
    assert stored is not None
    return stored


class TestReadAndCreate:
    def test_a_new_account_starts_with_empty_settings(self, db, user):
        settings = _stored(db, user)

        assert (settings.user_id, settings.version, settings.assignments) == (user.id, 1, [])

    def test_a_user_without_settings_reads_none(self, db):
        assert crud.get_user_default_gear_by_user_id(uuid.uuid4(), db) is None

    def test_a_second_row_for_a_user_is_a_conflict(self, db, user):
        with pytest.raises(core_exceptions.ConflictError):
            crud.create_user_default_gear(user.id, db)


class TestDefaultGearIds:
    def test_the_gear_of_one_activity_type_is_answered_in_id_order(self, db, user):
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, user.id, nickname="Treadmill", gear_type="treadmill")
        set_default_gear(db, user.id, treadmill_run=[treadmill.id, shoes.id], run=[shoes.id])

        assert crud.get_default_gear_ids(user.id, _TREADMILL_RUN, db) == sorted([shoes.id, treadmill.id])
        assert crud.get_default_gear_ids(user.id, _RUN, db) == [shoes.id]

    def test_a_type_without_default_gear_and_a_user_without_settings_answer_none(self, db, user):
        assert crud.get_default_gear_ids(user.id, _RUN, db) == []
        assert crud.get_default_gear_ids(uuid.uuid4(), _RUN, db) == []


class TestEdit:
    def test_the_listed_types_are_stored_and_the_version_moves(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes")

        updated = crud.edit_user_default_gear(_update(run=[shoes.id]), user.id, db, if_match='"1"')

        assert (default_gear_of(updated), updated.version) == ({"run": [shoes.id]}, 2)
        assert default_gear_of(_stored(db, user)) == {"run": [shoes.id]}

    def test_a_type_that_is_not_listed_keeps_its_gear_and_an_empty_list_clears_one(self, db, user):
        shoes, bike = make_gear(db, user.id, gear_type="shoes"), make_gear(db, user.id, nickname="Bike")
        crud.edit_user_default_gear(_update(run=[shoes.id], ride=[bike.id]), user.id, db, if_match="*")

        updated = crud.edit_user_default_gear(_update(ride=[]), user.id, db, if_match="*")

        assert default_gear_of(updated) == {"run": [shoes.id]}

    def test_a_listed_type_takes_exactly_the_listed_gear(self, db, user):
        old, new = make_gear(db, user.id, gear_type="shoes"), make_gear(db, user.id, nickname="New", gear_type="shoes")
        treadmill = make_gear(db, user.id, nickname="Treadmill", gear_type="treadmill")
        crud.edit_user_default_gear(_update(treadmill_run=[old.id, treadmill.id]), user.id, db, if_match="*")

        updated = crud.edit_user_default_gear(_update(treadmill_run=[new.id, treadmill.id]), user.id, db, if_match="*")

        assert default_gear_of(updated) == {"treadmill_run": sorted([new.id, treadmill.id])}

    def test_an_edit_that_changes_nothing_keeps_the_version(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes")
        before = crud.edit_user_default_gear(_update(run=[shoes.id]), user.id, db, if_match="*")

        after = crud.edit_user_default_gear(_update(run=[shoes.id], ride=[]), user.id, db, if_match="*")

        assert after == before

    def test_a_user_without_settings_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.edit_user_default_gear(_update(), uuid.uuid4(), db, if_match="*")

    def test_a_stale_version_is_refused(self, db, user):
        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.edit_user_default_gear(_update(), user.id, db, if_match='"7"')


class TestClearGears:
    def test_every_assignment_naming_a_gear_is_removed_and_the_version_bumped_once(self, db, user):
        gear = make_gear(db, user.id, gear_type="shoes")
        other_gear = make_gear(db, user.id, nickname="Other")
        crud.edit_user_default_gear(
            _update(run=[gear.id], trail_run=[gear.id], ride=[other_gear.id]), user.id, db, if_match="*"
        )
        before = _stored(db, user)

        crud.clear_gears([gear.id], user.id, db)

        after = _stored(db, user)
        assert default_gear_of(after) == {"ride": [other_gear.id]}
        assert after.version == before.version + 1

    def test_gears_no_assignment_names_change_nothing(self, db, user):
        stranger = make_gear(db, user.id)
        before = _stored(db, user)

        crud.clear_gears([stranger.id], user.id, db)
        crud.clear_gears([], user.id, db)

        assert _stored(db, user) == before

    def test_a_user_without_settings_has_nothing_to_clear(self, db, user):
        gear = make_gear(db, user.id)

        crud.clear_gears([gear.id], uuid.uuid4(), db)

        assert _stored(db, user).version == 1

    def test_another_users_settings_are_left_alone(self, db, user, other):
        gear = make_gear(db, user.id, gear_type="shoes")
        crud.edit_user_default_gear(_update(run=[gear.id]), user.id, db, if_match="*")
        before = _stored(db, user)

        crud.clear_gears([gear.id], other.id, db)

        assert _stored(db, user) == before


class TestForeignKeys:
    def test_deleting_the_user_deletes_the_settings(self, db):
        doomed = make_user(db)

        db.execute(delete(users_models.Users).where(users_models.Users.id == doomed.id))

        assert crud.get_user_default_gear_by_user_id(doomed.id, db) is None

    def test_deleting_a_gear_unassigns_it_without_touching_the_version(self, db, user):
        gear = make_gear(db, user.id, gear_type="shoes")
        crud.edit_user_default_gear(_update(run=[gear.id]), user.id, db, if_match="*")
        before = _stored(db, user)

        db.execute(delete(gear_models.Gear).where(gear_models.Gear.id == gear.id))

        after = _stored(db, user)
        assert (after.assignments, after.version) == ([], before.version)
