"""What other modules read from and write to the default gear settings."""

import uuid

import pytest
from sqlalchemy import delete

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.users.users_default_gear.integration_service as integration
import modules.users.users_default_gear.models as users_default_gear_models
from tests._factories.gears import make_gear
from tests._factories.ingestion import default_gear_of, set_default_gear

_RUN = 1
_RIDE = 4
_UNMAPPED = 999
_TYPE = activity_constants.ActivityType


class TestGetDefaultGearForActivityType:
    def test_the_gear_assigned_to_the_type_is_returned(self, db, user):
        gear = make_gear(db, user.id, gear_type="shoes")
        set_default_gear(db, user.id, run=[gear.id])

        assert integration.get_default_gear_for_activity_type(user.id, _RUN, db) == [gear.id]

    def test_an_unassigned_type_has_no_gear(self, db, user):
        assert integration.get_default_gear_for_activity_type(user.id, _RIDE, db) == []

    def test_an_unknown_type_has_no_gear(self, db, user):
        assert integration.get_default_gear_for_activity_type(user.id, _UNMAPPED, db) == []

    def test_a_user_without_settings_has_no_gear(self, db):
        assert integration.get_default_gear_for_activity_type(uuid.uuid4(), _RUN, db) == []


class TestClearDefaultGears:
    def test_the_gear_is_unassigned(self, db, user):
        gear = make_gear(db, user.id, gear_type="shoes")
        set_default_gear(db, user.id, run=[gear.id])

        integration.clear_default_gears([gear.id], user.id, db)
        db.expire_all()

        stored = integration.get_default_gear(user.id, db)
        assert stored is not None
        assert default_gear_of(stored) == {}


def test_creating_the_settings_twice_is_a_conflict(db, user):
    with pytest.raises(core_exceptions.ConflictError):
        integration.create_default_gear(user.id, db)


class TestFillDefaultGear:
    def _version(self, db, user):
        db.expire_all()
        settings = integration.get_default_gear(user.id, db)
        assert settings is not None
        return settings.version

    def test_an_empty_type_gets_the_gear_and_the_version_moves(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes", nickname="Shoes")
        before = self._version(db, user)

        added = integration.fill_default_gear([(_TYPE.RUN, shoes.id)], user.id, db)

        assert added == 1
        assert integration.get_default_gear_for_activity_type(user.id, _RUN, db) == [shoes.id]
        assert self._version(db, user) == before + 1

    def test_a_type_that_has_gear_of_that_gear_type_keeps_it_and_the_version_stays(self, db, user):
        old = make_gear(db, user.id, gear_type="shoes", nickname="Old")
        new = make_gear(db, user.id, gear_type="shoes", nickname="New")
        set_default_gear(db, user.id, run=[old.id])
        before = self._version(db, user)

        added = integration.fill_default_gear([(_TYPE.RUN, new.id)], user.id, db)

        assert added == 0
        assert integration.get_default_gear_for_activity_type(user.id, _RUN, db) == [old.id]
        assert self._version(db, user) == before

    def test_a_type_that_has_gear_of_another_gear_type_takes_this_one_too(self, db, user):
        bike = make_gear(db, user.id, gear_type="bike", nickname="Bike")
        trainer = make_gear(db, user.id, gear_type="bike_trainer", nickname="Trainer")
        set_default_gear(db, user.id, virtual_ride=[bike.id])

        added = integration.fill_default_gear([(_TYPE.VIRTUAL_RIDE, trainer.id)], user.id, db)

        assert added == 1
        assert set(integration.get_default_gear_for_activity_type(user.id, 7, db)) == {bike.id, trainer.id}

    def test_a_gear_type_the_activity_type_does_not_take_is_ignored(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes", nickname="Shoes")
        before = self._version(db, user)

        added = integration.fill_default_gear([(_TYPE.RIDE, shoes.id)], user.id, db)

        assert added == 0
        assert integration.get_default_gear_for_activity_type(user.id, _RIDE, db) == []
        assert self._version(db, user) == before

    def test_another_users_gear_is_ignored(self, db, user, other):
        theirs = make_gear(db, other.id, gear_type="bike", nickname="Theirs")
        before = self._version(db, user)

        added = integration.fill_default_gear([(_TYPE.RIDE, theirs.id)], user.id, db)

        assert added == 0
        assert integration.get_default_gear_for_activity_type(user.id, _RIDE, db) == []
        assert self._version(db, user) == before

    def test_two_gears_of_one_gear_type_for_one_activity_type_add_only_the_first(self, db, user):
        first = make_gear(db, user.id, gear_type="bike", nickname="First")
        second = make_gear(db, user.id, gear_type="bike", nickname="Second")

        added = integration.fill_default_gear([(_TYPE.RIDE, first.id), (_TYPE.RIDE, second.id)], user.id, db)

        assert added == 1
        assert integration.get_default_gear_for_activity_type(user.id, _RIDE, db) == [first.id]

    def test_the_settings_are_created_when_the_user_has_none(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes", nickname="Shoes")
        db.execute(
            delete(users_default_gear_models.UsersDefaultGear).where(
                users_default_gear_models.UsersDefaultGear.user_id == user.id
            )
        )
        db.flush()
        db.expire_all()
        assert integration.get_default_gear(user.id, db) is None

        added = integration.fill_default_gear([(_TYPE.RUN, shoes.id)], user.id, db)

        assert added == 1
        assert integration.get_default_gear_for_activity_type(user.id, _RUN, db) == [shoes.id]

    def test_nothing_proposed_adds_nothing(self, db, user):
        assert integration.fill_default_gear([], user.id, db) == 0
