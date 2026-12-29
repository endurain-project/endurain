"""A user's Garmin Connect link against the real database."""

import uuid
from typing import Any

import pytest
from sqlalchemy import delete, select

import core.cryptography as core_cryptography
import core.exceptions as core_exceptions
import modules.integrations.garmin.crud as crud
import modules.integrations.garmin.integration_service as garmin_integration
import modules.integrations.garmin.models as garmin_models
import modules.integrations.garmin.token_utils as garmin_token_utils
import modules.users.users.models as users_models
from tests._factories.users import make_user


@pytest.fixture
def user(db):
    """A user with the empty Garmin Connect link every account starts with."""
    return make_user(db)


def _garmin(label: str = "a") -> dict[str, Any]:
    return {
        "di_token": core_cryptography.encrypt_token_fernet(f"access-{label}"),
        "di_refresh_token": core_cryptography.encrypt_token_fernet(f"refresh-{label}"),
        "client_id": "garmin",
    }


def _key(api_key: str = "personal-key") -> dict[str, Any]:
    return garmin_token_utils.serialize_personal_api_key(api_key, False)


def _read(db, user_id):
    db.flush()
    db.expire_all()
    stored = crud.get_garmin_link(user_id, db)
    assert stored is not None
    return stored


class TestCreateAndRead:
    def test_a_new_account_has_an_unlinked_garmin_connect(self, db, user):
        stored = _read(db, user.id)

        assert (stored.token, stored.sync_gear) == (None, False)
        assert garmin_integration.get_profile_status(user.id, db).is_linked is False

    def test_a_user_without_a_link_row_reads_none_and_is_refused_where_it_is_required(self, db):
        assert crud.get_garmin_link(uuid.uuid4(), db) is None
        with pytest.raises(core_exceptions.NotFoundError):
            garmin_integration.get_profile_status(uuid.uuid4(), db)

    def test_a_second_row_for_a_user_is_a_conflict(self, db, user):
        with pytest.raises(core_exceptions.ConflictError):
            garmin_integration.create_garmin_link(user.id, db)

    def test_deleting_the_user_deletes_the_link(self, db, user):
        db.execute(delete(users_models.Users).where(users_models.Users.id == user.id))

        assert crud.get_garmin_link(user.id, db) is None


class TestLink:
    def test_the_token_is_stored_as_given(self, db, user):
        token = _garmin()

        crud.link_garminconnect_account(user.id, token, db)

        assert _read(db, user.id).token == token
        assert garmin_integration.get_profile_status(user.id, db).is_linked is True

    def test_linking_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.link_garminconnect_account(uuid.uuid4(), _garmin(), db)

    @pytest.mark.parametrize("sync_gear", [True, False])
    def test_the_gear_sync_preference_of_a_linked_account_is_stored(self, db, user, sync_gear):
        crud.link_garminconnect_account(user.id, _garmin(), db)

        assert crud.set_garminconnect_sync_gear_if_linked(user.id, sync_gear, db) is True

        assert _read(db, user.id).sync_gear is sync_gear

    def test_a_link_switches_gear_sync_off_only_when_asked_to(self, db, user):
        crud.link_garminconnect_account(user.id, _garmin(), db)
        crud.set_garminconnect_sync_gear_if_linked(user.id, True, db)

        crud.link_garminconnect_account(user.id, _garmin("b"), db)
        assert _read(db, user.id).sync_gear is True

        key = _key()
        crud.link_garminconnect_account(user.id, key, db, sync_gear=False)
        stored = _read(db, user.id)
        assert (stored.token, stored.sync_gear) == (key, False)

    def test_a_key_linked_account_keeps_gear_sync_off(self, db, user):
        crud.link_garminconnect_account(user.id, _key(), db, sync_gear=False)

        assert crud.set_garminconnect_sync_gear_if_linked(user.id, True, db) is True

        assert _read(db, user.id).sync_gear is False

    def test_an_account_that_is_not_linked_takes_no_gear_sync_preference(self, db, user):
        assert crud.set_garminconnect_sync_gear_if_linked(user.id, True, db) is False

        assert _read(db, user.id).sync_gear is False

    def test_the_gear_sync_preference_of_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.set_garminconnect_sync_gear_if_linked(uuid.uuid4(), True, db)


class TestUnlink:
    def test_an_unlink_clears_the_token_as_sql_null_and_the_gear_sync(self, db, user):
        crud.link_garminconnect_account(user.id, _garmin(), db)
        crud.set_garminconnect_sync_gear_if_linked(user.id, True, db)

        crud.unlink_garminconnect_account(user.id, db)

        stored = _read(db, user.id)
        assert (stored.token, stored.sync_gear) == (None, False)
        stored_null = db.scalar(
            select(garmin_models.GarminLinks.token.is_(None)).where(garmin_models.GarminLinks.user_id == user.id)
        )
        assert stored_null is True

    def test_unlinking_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.unlink_garminconnect_account(uuid.uuid4(), db)

    def test_a_rejected_token_unlinks_while_it_is_the_stored_one(self, db, user):
        token = _garmin()
        crud.link_garminconnect_account(user.id, token, db)
        crud.set_garminconnect_sync_gear_if_linked(user.id, True, db)

        assert crud.unlink_garminconnect_account_if_token(user.id, token, db) is True

        stored = _read(db, user.id)
        assert (stored.token, stored.sync_gear) == (None, False)

    def test_a_token_linked_since_is_kept_and_so_is_a_missing_one(self, db, user):
        crud.link_garminconnect_account(user.id, _garmin("new"), db)

        assert crud.unlink_garminconnect_account_if_token(user.id, _garmin("old"), db) is False
        assert crud.unlink_garminconnect_account_if_token(uuid.uuid4(), _garmin("old"), db) is False
        assert _read(db, user.id).token is not None

    def test_a_token_that_is_not_linked_is_not_unlinked(self, db, user):
        assert crud.unlink_garminconnect_account_if_token(user.id, _garmin(), db) is False

    def test_a_token_with_other_keys_is_not_the_one_read(self, db, user):
        old = _garmin("old")
        crud.link_garminconnect_account(user.id, old, db)

        assert crud.unlink_garminconnect_account_if_token(user.id, {"di_token": old["di_token"]}, db) is False
        assert crud.unlink_garminconnect_account_if_token(user.id, {**old, "client_id": "other"}, db) is False


class TestRefresh:
    def test_the_refresh_replaces_the_token_it_came_from(self, db, user):
        old, new = _garmin("old"), _garmin("new")
        crud.link_garminconnect_account(user.id, old, db)

        assert crud.replace_garminconnect_token_if_token(user.id, old, new, db) is True

        assert _read(db, user.id).token == new

    def test_a_secret_re_encrypted_under_a_new_key_still_matches_what_the_caller_read(self, db, user):
        old = _garmin("old")
        crud.link_garminconnect_account(user.id, old, db)
        reencrypted = {**old, "di_token": core_cryptography.encrypt_token_fernet("access-old")}
        assert reencrypted["di_token"] != old["di_token"]
        crud.link_garminconnect_account(user.id, reencrypted, db)

        assert crud.replace_garminconnect_token_if_token(user.id, old, _garmin("new"), db) is True

    def test_a_personal_api_key_re_encrypted_under_a_new_key_still_matches_what_the_caller_read(self, db, user):
        old = _key()
        crud.link_garminconnect_account(user.id, old, db, sync_gear=False)
        reencrypted = {**old, "api_key": core_cryptography.encrypt_token_fernet("personal-key")}
        assert reencrypted["api_key"] != old["api_key"]
        crud.link_garminconnect_account(user.id, reencrypted, db)

        assert crud.unlink_garminconnect_account_if_token(user.id, old, db) is True

    def test_another_personal_api_key_is_not_the_one_read(self, db, user):
        crud.link_garminconnect_account(user.id, _key("current"), db, sync_gear=False)

        assert crud.unlink_garminconnect_account_if_token(user.id, _key("old"), db) is False
        assert _read(db, user.id).token is not None

    def test_a_refresh_from_a_replaced_token_is_dropped(self, db, user):
        current = _garmin("current")
        crud.link_garminconnect_account(user.id, current, db)

        assert crud.replace_garminconnect_token_if_token(user.id, _garmin("old"), _garmin("late"), db) is False
        assert crud.replace_garminconnect_token_if_token(uuid.uuid4(), _garmin("old"), _garmin("late"), db) is False
        assert _read(db, user.id).token == current


class TestLinkedListing:
    def test_only_linked_users_are_listed_in_id_order_and_paged_by_cursor(self, db):
        linked = sorted(make_user(db).id for _ in range(3))
        for user_id in linked:
            crud.link_garminconnect_account(user_id, _garmin(), db)
        for _ in range(4):
            gone = make_user(db).id
            crud.link_garminconnect_account(gone, _garmin(), db)
            crud.unlink_garminconnect_account(gone, db)
        db.flush()

        everyone = crud.list_user_ids_with_garminconnect_linked(None, 100, db)
        first = crud.list_user_ids_with_garminconnect_linked(None, 2, db)
        rest = crud.list_user_ids_with_garminconnect_linked(first[-1], 2, db)

        assert everyone == linked
        assert first + rest == linked
        assert len(first) == 2
