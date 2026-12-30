"""The streak settings against the real database: the row of a new account and the versioned edit."""

import uuid

import pytest
from sqlalchemy import delete

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.users.users.models as users_models
import modules.users.users_streaks.crud as crud
import modules.users.users_streaks.schema as schema
from tests._factories.users import make_user

_RUN = activity_constants.ActivityType.RUN
_RIDE = activity_constants.ActivityType.RIDE


@pytest.fixture
def user(db):
    return make_user(db)


def _update(days=3, activity_types=()):
    return schema.UserStreakSettingsUpdate(min_active_days_per_week=days, activity_types=list(activity_types))


class TestDefaults:
    def test_a_new_account_needs_one_day_a_week_of_any_type(self, db, user):
        settings = crud.get_by_user_id(user.id, db)

        assert settings is not None
        assert (settings.user_id, settings.min_active_days_per_week, settings.activity_types) == (user.id, 1, [])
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
        updated = crud.edit_settings(user.id, _update(5, [_RIDE, _RUN]), db, if_match='"1"')

        assert updated.min_active_days_per_week == 5
        assert set(updated.activity_types) == {_RUN, _RIDE}
        assert updated.version == 2
        assert crud.get_by_user_id(user.id, db) == updated

    def test_a_stale_version_is_refused_and_nothing_changes(self, db, user):
        crud.edit_settings(user.id, _update(5), db, if_match='"1"')

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.edit_settings(user.id, _update(2), db, if_match='"1"')

        stored = crud.get_by_user_id(user.id, db)
        assert stored is not None
        assert stored.min_active_days_per_week == 5

    def test_a_system_writer_overwrites_any_version(self, db, user):
        crud.edit_settings(user.id, _update(5), db, if_match="*")

        assert crud.edit_settings(user.id, _update(2), db, if_match="*").min_active_days_per_week == 2

    def test_missing_settings_are_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.edit_settings(uuid.uuid4(), _update(), db, if_match="*")
