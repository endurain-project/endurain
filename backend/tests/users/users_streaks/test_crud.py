"""The streak settings against the real database: the row of a new account and the versioned edit."""

import uuid

import pytest
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.users.users.models as users_models
import modules.users.users_streaks.constants as constants
import modules.users.users_streaks.crud as crud
import modules.users.users_streaks.models as models
import modules.users.users_streaks.schema as schema
from tests._factories.users import make_user

_RUN = activity_constants.ActivityType.RUN
_RIDE = activity_constants.ActivityType.RIDE
_DAYS = constants.StreakTargetUnit.DAYS
_ACTIVITIES = constants.StreakTargetUnit.ACTIVITIES


@pytest.fixture
def user(db):
    return make_user(db)


def _update(target=3, activity_types=(), *, unit=_DAYS):
    return schema.UserStreakSettingsUpdate(
        enabled=True, target_unit=unit, min_per_week=target, activity_types=list(activity_types)
    )


class TestDefaults:
    def test_a_new_account_keeps_no_streak_and_starts_from_one_day_a_week_of_any_type(self, db, user):
        settings = crud.get_by_user_id(user.id, db)

        assert settings is not None
        assert (settings.user_id, settings.target_unit, settings.min_per_week) == (user.id, _DAYS, 1)
        assert (settings.enabled, settings.activity_types) == (False, [])
        assert settings.version == 1

    def test_a_user_without_settings_reads_none(self, db):
        assert crud.get_by_user_id(uuid.uuid4(), db) is None

    def test_a_second_row_for_a_user_is_a_conflict(self, db, user):
        with pytest.raises(core_exceptions.ConflictError):
            crud.create_settings(user.id, db)

    def test_deleting_the_user_deletes_the_settings(self, db, user):
        db.execute(delete(users_models.Users).where(users_models.Users.id == user.id))

        assert crud.get_by_user_id(user.id, db) is None


class TestEdit:
    def test_the_settings_are_replaced_and_the_version_moves(self, db, user):
        updated = crud.edit_settings(user.id, _update(12, [_RIDE, _RUN], unit=_ACTIVITIES), db, if_match='"1"')

        assert updated.enabled is True
        assert (updated.target_unit, updated.min_per_week) == (_ACTIVITIES, 12)
        assert set(updated.activity_types) == {_RUN, _RIDE}
        assert updated.version == 2
        assert crud.get_by_user_id(user.id, db) == updated

    def test_a_stale_version_is_refused_and_nothing_changes(self, db, user):
        crud.edit_settings(user.id, _update(5), db, if_match='"1"')

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.edit_settings(user.id, _update(2), db, if_match='"1"')

        stored = crud.get_by_user_id(user.id, db)
        assert stored is not None
        assert stored.min_per_week == 5

    def test_a_system_writer_overwrites_any_version(self, db, user):
        crud.edit_settings(user.id, _update(5), db, if_match="*")

        assert crud.edit_settings(user.id, _update(2), db, if_match="*").min_per_week == 2

    def test_missing_settings_are_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.edit_settings(uuid.uuid4(), _update(), db, if_match="*")


@pytest.mark.parametrize(
    ("unit", "target"), [("days", 0), ("days", 8), ("activities", 0), ("activities", 22), ("weeks", 1)]
)
def test_the_database_refuses_a_target_no_unit_allows(db, user, unit, target):
    settings = models.UsersStreakSettings

    with pytest.raises(IntegrityError):
        db.execute(update(settings).where(settings.user_id == user.id).values(target_unit=unit, min_per_week=target))
