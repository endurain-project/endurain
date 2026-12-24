"""The default gear service: ownership and fit of the gears, commits and the profile import's remapping."""

import uuid

import pytest

import core.exceptions as core_exceptions
import modules.users.users_default_gear.crud as crud
import modules.users.users_default_gear.schema as schema
import modules.users.users_default_gear.service as service
from tests._factories.gears import make_gear
from tests._factories.ingestion import default_gear_of


def _update(**gear_ids: list[uuid.UUID]) -> schema.UserDefaultGearUpdate:
    return schema.UserDefaultGearUpdate(
        assignments=[{"activity_type": activity_type, "gear_ids": ids} for activity_type, ids in gear_ids.items()]
    )


def _stored(db, user) -> dict[str, list[uuid.UUID]]:
    db.expire_all()
    stored = crud.get_user_default_gear_by_user_id(user.id, db)
    assert stored is not None
    return default_gear_of(stored)


class TestEditDefaultGear:
    def test_the_users_own_gear_is_assigned(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes")

        result = service.edit_default_gear(_update(run=[shoes.id]), user.id, db, if_match='"1"')

        assert default_gear_of(result) == {"run": [shoes.id]}
        assert crud.get_user_default_gear_by_user_id(user.id, db) == result

    def test_shoes_and_a_treadmill_are_both_the_default_of_a_treadmill_run(self, db, user):
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, user.id, nickname="Treadmill", gear_type="treadmill")

        result = service.edit_default_gear(_update(treadmill_run=[shoes.id, treadmill.id]), user.id, db, if_match="*")

        assert default_gear_of(result) == {"treadmill_run": sorted([shoes.id, treadmill.id])}

    def test_another_users_gear_is_not_found_and_nothing_changes(self, db, user, other):
        foreign = make_gear(db, other.id, gear_type="shoes")

        with pytest.raises(core_exceptions.NotFoundError):
            service.edit_default_gear(_update(run=[foreign.id]), user.id, db, if_match="*")

        assert _stored(db, user) == {}

    @pytest.mark.parametrize(
        ("activity_type", "gear_types"),
        [("run", ["treadmill"]), ("ride", ["shoes"]), ("indoor_ride", ["bike_trainer", "bike_trainer"])],
    )
    def test_gear_that_does_not_fit_the_activity_type_is_refused_and_nothing_changes(
        self, db, user, activity_type, gear_types
    ):
        gears = [make_gear(db, user.id, nickname=f"Gear {n}", gear_type=t) for n, t in enumerate(gear_types)]

        with pytest.raises(core_exceptions.InvalidInputError):
            service.edit_default_gear(
                _update(**{activity_type: [gear.id for gear in gears]}), user.id, db, if_match="*"
            )

        assert _stored(db, user) == {}

    def test_a_stale_version_is_a_precondition_failure(self, db, user):
        shoes = make_gear(db, user.id, gear_type="shoes")

        with pytest.raises(core_exceptions.PreconditionFailedError):
            service.edit_default_gear(_update(run=[shoes.id]), user.id, db, if_match='"9"')

    def test_missing_settings_are_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            service.edit_default_gear(_update(), uuid.uuid4(), db, if_match="*")


class TestRestoreProfileDefaultGear:
    def test_archived_assignments_are_moved_onto_the_restored_gears(self, db, user):
        archived_shoes, archived_treadmill = uuid.uuid4(), uuid.uuid4()
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        treadmill = make_gear(db, user.id, nickname="Treadmill", gear_type="treadmill")
        record = {
            "id": str(uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
            "version": 4,
            "assignments": [
                {"activity_type": "treadmill_run", "gear_ids": [str(archived_shoes), str(archived_treadmill)]},
                {"activity_type": "run", "gear_ids": [str(archived_shoes)]},
            ],
        }

        restored = service.restore_profile_default_gear(
            record, {"gears": {archived_shoes: shoes.id, archived_treadmill: treadmill.id}}, user.id, db
        )

        assert restored is True
        assert _stored(db, user) == {"run": [shoes.id], "treadmill_run": sorted([shoes.id, treadmill.id])}

    def test_a_gear_that_was_not_restored_is_dropped(self, db, user):
        record = {
            "assignments": [
                {"activity_type": "run", "gear_ids": [str(uuid.uuid4())]},
                {"activity_type": "ride", "gear_ids": ["not-a-uuid"]},
                {"activity_type": "walk", "gear_ids": [5]},
            ]
        }

        assert service.restore_profile_default_gear(record, {}, user.id, db) is True

        assert _stored(db, user) == {}

    def test_an_assignment_whose_gear_does_not_fit_its_type_is_dropped(self, db, user):
        archived_shoes, archived_bike = uuid.uuid4(), uuid.uuid4()
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        bike = make_gear(db, user.id, nickname="Bike")
        record = {
            "assignments": [
                {"activity_type": "run", "gear_ids": [str(archived_bike)]},
                {"activity_type": "hike", "gear_ids": [str(archived_shoes)]},
            ]
        }

        restored = service.restore_profile_default_gear(
            record, {"gears": {archived_shoes: shoes.id, archived_bike: bike.id}}, user.id, db
        )

        assert restored is True
        assert _stored(db, user) == {"hike": [shoes.id]}

    def test_the_fitting_gear_of_an_assignment_is_kept_when_another_does_not_fit(self, db, user):
        # The archived treadmill was restored as a bike the account already had under its nickname.
        archived_shoes, archived_treadmill = uuid.uuid4(), uuid.uuid4()
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        bike = make_gear(db, user.id, nickname="Basement")
        record = {
            "assignments": [
                {"activity_type": "treadmill_run", "gear_ids": [str(archived_shoes), str(archived_treadmill)]}
            ]
        }

        restored = service.restore_profile_default_gear(
            record, {"gears": {archived_shoes: shoes.id, archived_treadmill: bike.id}}, user.id, db
        )

        assert restored is True
        assert _stored(db, user) == {"treadmill_run": [shoes.id]}

    def test_the_archives_default_gear_replaces_the_users_own(self, db, user):
        shoes = make_gear(db, user.id, nickname="Shoes", gear_type="shoes")
        service.edit_default_gear(_update(run=[shoes.id]), user.id, db, if_match="*")

        assert service.restore_profile_default_gear({"assignments": []}, {}, user.id, db) is True

        assert _stored(db, user) == {}

    def test_the_settings_are_created_when_the_user_has_none(self, db, user):
        db.execute(crud.users_default_gear_models.UsersDefaultGear.__table__.delete())
        assert crud.get_user_default_gear_by_user_id(user.id, db) is None

        assert service.restore_profile_default_gear({}, {}, user.id, db) is True

        assert crud.get_user_default_gear_by_user_id(user.id, db) is not None

    def test_settings_the_schema_refuses_are_skipped(self, db, user):
        record = {"assignments": [{"activity_type": "unicycle", "gear_ids": []}]}

        assert service.restore_profile_default_gear(record, {}, user.id, db) is False
