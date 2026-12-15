"""A user's Strava application and link against the real database."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete

import core.cryptography as core_cryptography
import core.exceptions as core_exceptions
import modules.strava.constants as strava_constants
import modules.strava.crud as crud
import modules.strava.integration_service as strava_integration
import modules.users.users.models as users_models
from tests._factories.users import make_user

_EXPIRES_AT = 1_900_000_000


@pytest.fixture
def user(db):
    """A user with the empty Strava rows every account starts with."""
    return make_user(db)


def _tokens(label: str = "a") -> Any:
    return {"access_token": f"access-{label}", "refresh_token": f"refresh-{label}", "expires_at": _EXPIRES_AT}


def _read(db, user_id):
    return crud.require_strava_integration(user_id, db)


class TestCreateAndRead:
    def test_a_new_account_has_an_unlinked_strava_at_the_first_version(self, db, user):
        stored = _read(db, user.id)

        assert stored.client_version == 1
        assert (stored.access_token, stored.refresh_token, stored.client_id, stored.client_secret) == (
            None,
            None,
            None,
            None,
        )
        assert (stored.sync_gear, stored.revoked_at, stored.token_expires_at) == (False, None, None)

    def test_a_user_without_strava_rows_reads_none_and_is_refused_where_they_are_required(self, db):
        assert crud.get_strava_integration(uuid.uuid4(), db) is None
        with pytest.raises(core_exceptions.NotFoundError):
            crud.require_strava_integration(uuid.uuid4(), db)

    def test_second_rows_for_a_user_are_a_conflict(self, db, user):
        with pytest.raises(core_exceptions.ConflictError):
            strava_integration.create_strava_rows(user.id, db)

    def test_deleting_the_user_deletes_the_strava_rows(self, db, user):
        db.execute(delete(users_models.Users).where(users_models.Users.id == user.id))

        assert crud.get_strava_integration(user.id, db) is None


class TestProfileStatus:
    def test_an_unlinked_user_shows_the_first_client_version_and_no_revocation(self, db, user):
        status = strava_integration.get_profile_status(user.id, db)

        assert (status.is_linked, status.revoked_at, status.data_deletion_at, status.client_version) == (
            False,
            None,
            None,
            1,
        )

    def test_a_revoked_user_shows_when_the_data_is_deleted(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        moment = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)
        crud.unlink_strava_tokens_if_refresh_token(user.id, _read(db, user.id).refresh_token, db, revoked_at=moment)

        status = strava_integration.get_profile_status(user.id, db)

        assert (status.is_linked, status.revoked_at) == (False, moment)
        assert status.data_deletion_at == moment + timedelta(days=strava_constants.REVOKED_DATA_GRACE_DAYS)

    def test_a_linked_user_shows_linked_and_the_version_moves_only_with_the_client(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.set_strava_sync_gear_if_linked(user.id, True, db)
        crud.replace_strava_tokens_if_refresh_token(user.id, _read(db, user.id).refresh_token, _tokens("b"), db)
        db.flush()
        assert strava_integration.get_profile_status(user.id, db).client_version == 1

        crud.set_user_strava_client(user.id, "client", "secret", db, if_match='"1"')

        status = strava_integration.get_profile_status(user.id, db)
        assert (status.is_linked, status.client_version) == (True, 2)

    def test_a_user_without_strava_rows_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            strava_integration.get_profile_status(uuid.uuid4(), db)


class TestStravaLink:
    def test_the_tokens_are_stored_encrypted_with_their_expiry(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)

        stored = _read(db, user.id)
        assert stored.access_token != "access-a"
        assert core_cryptography.decrypt_token_fernet(stored.access_token) == "access-a"
        assert core_cryptography.decrypt_token_fernet(stored.refresh_token) == "refresh-a"
        assert stored.token_expires_at == datetime.fromtimestamp(_EXPIRES_AT, tz=UTC)

    def test_relinking_clears_the_revocation_mark(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.unlink_strava_tokens_if_refresh_token(
            user.id, _read(db, user.id).refresh_token, db, revoked_at=datetime.now(UTC)
        )
        assert _read(db, user.id).revoked_at is not None

        crud.link_strava_account(user.id, _tokens("b"), db)

        assert _read(db, user.id).revoked_at is None

    def test_linking_without_strava_rows_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.link_strava_account(uuid.uuid4(), _tokens(), db)

    def test_the_client_credentials_are_stored_encrypted_under_the_version_the_client_read(self, db, user):
        crud.set_user_strava_client(user.id, "client", "secret", db, if_match='"1"')

        stored = _read(db, user.id)
        assert core_cryptography.decrypt_token_fernet(stored.client_id) == "client"
        assert core_cryptography.decrypt_token_fernet(stored.client_secret) == "secret"
        assert stored.client_version == 2

    def test_a_stale_version_leaves_the_client_credentials_alone(self, db, user):
        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.set_user_strava_client(user.id, "client", "secret", db, if_match='"4"')

        assert _read(db, user.id).client_id is None

    def test_setting_the_client_of_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.set_user_strava_client(uuid.uuid4(), "c", "s", db, if_match="*")

    @pytest.mark.parametrize("sync_gear", [True, False])
    def test_the_gear_sync_preference_of_a_linked_account_is_stored(self, db, user, sync_gear):
        crud.link_strava_account(user.id, _tokens(), db)

        assert crud.set_strava_sync_gear_if_linked(user.id, sync_gear, db) is True

        assert _read(db, user.id).sync_gear is sync_gear

    def test_an_account_that_is_not_linked_takes_no_gear_sync_preference(self, db, user):
        assert crud.set_strava_sync_gear_if_linked(user.id, True, db) is False

        assert _read(db, user.id).sync_gear is False

    def test_the_gear_sync_preference_of_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.set_strava_sync_gear_if_linked(uuid.uuid4(), True, db)


class TestStravaUnlink:
    def test_an_unlink_clears_everything_including_the_client(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.set_user_strava_client(user.id, "client", "secret", db, if_match="*")
        crud.set_strava_sync_gear_if_linked(user.id, True, db)

        crud.unlink_strava_account(user.id, db)

        stored = _read(db, user.id)
        assert (stored.access_token, stored.refresh_token, stored.token_expires_at) == (None, None, None)
        assert (stored.client_id, stored.client_secret, stored.sync_gear) == (None, None, False)

    def test_unlinking_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.unlink_strava_account(uuid.uuid4(), db)

    def test_a_rejected_refresh_token_clears_the_tokens_and_keeps_the_client(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.set_user_strava_client(user.id, "client", "secret", db, if_match="*")
        crud.set_strava_sync_gear_if_linked(user.id, True, db)
        refresh = _read(db, user.id).refresh_token

        cleared = crud.unlink_strava_tokens_if_refresh_token(user.id, refresh, db)
        db.flush()

        stored = _read(db, user.id)
        assert cleared is True
        assert (stored.access_token, stored.refresh_token, stored.sync_gear) == (None, None, False)
        assert stored.client_id is not None
        assert stored.revoked_at is None

    def test_a_revocation_stores_its_time_with_the_cleared_tokens(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        moment = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)

        crud.unlink_strava_tokens_if_refresh_token(user.id, _read(db, user.id).refresh_token, db, revoked_at=moment)
        db.flush()

        assert _read(db, user.id).revoked_at == moment

    def test_a_token_linked_since_is_kept(self, db, user):
        crud.link_strava_account(user.id, _tokens("old"), db)
        old = _read(db, user.id).refresh_token
        crud.link_strava_account(user.id, _tokens("new"), db)

        assert crud.unlink_strava_tokens_if_refresh_token(user.id, old, db) is False
        assert _read(db, user.id).access_token is not None

    def test_a_missing_user_is_not_unlinked(self, db):
        assert crud.unlink_strava_tokens_if_refresh_token(uuid.uuid4(), "x", db) is False

    def test_the_refresh_replaces_the_tokens_while_the_refresh_token_is_the_one_it_came_from(self, db, user):
        crud.link_strava_account(user.id, _tokens("old"), db)
        old = _read(db, user.id).refresh_token

        replaced = crud.replace_strava_tokens_if_refresh_token(user.id, old, _tokens("new"), db)
        db.flush()

        stored = _read(db, user.id)
        assert replaced is True
        assert core_cryptography.decrypt_token_fernet(stored.refresh_token) == "refresh-new"

    def test_a_refresh_from_a_replaced_token_is_dropped(self, db, user):
        crud.link_strava_account(user.id, _tokens("old"), db)
        old = _read(db, user.id).refresh_token
        crud.link_strava_account(user.id, _tokens("new"), db)

        assert crud.replace_strava_tokens_if_refresh_token(user.id, old, _tokens("late"), db) is False
        assert core_cryptography.decrypt_token_fernet(_read(db, user.id).refresh_token) == "refresh-new"

    def test_a_refresh_of_a_missing_user_is_dropped(self, db):
        assert crud.replace_strava_tokens_if_refresh_token(uuid.uuid4(), "x", _tokens(), db) is False


class TestStravaRevocation:
    def test_the_due_users_are_the_unlinked_ones_revoked_before_the_cutoff_in_id_order(self, db):
        now = datetime(2025, 3, 10, tzinfo=UTC)
        due = [make_user(db).id for _ in range(3)]
        recent, relinked, never = make_user(db).id, make_user(db).id, make_user(db).id
        for user_id, age in [(due[0], 40), (due[1], 35), (due[2], 31), (recent, 5)]:
            crud.link_strava_account(user_id, _tokens(), db)
            crud.unlink_strava_tokens_if_refresh_token(
                user_id, _read(db, user_id).refresh_token, db, revoked_at=now - timedelta(days=age)
            )
        crud.link_strava_account(relinked, _tokens(), db)
        db.flush()
        cutoff = now - timedelta(days=30)

        listed = crud.list_user_ids_with_strava_revoked_before(cutoff, None, 100, db)
        first = crud.list_user_ids_with_strava_revoked_before(cutoff, None, 2, db)
        rest = crud.list_user_ids_with_strava_revoked_before(cutoff, first[-1], 2, db)

        assert listed == sorted(due)
        assert first + rest == sorted(due)
        assert recent not in listed and relinked not in listed and never not in listed

    def test_clearing_the_mark_after_the_data_was_deleted(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.unlink_strava_tokens_if_refresh_token(
            user.id, _read(db, user.id).refresh_token, db, revoked_at=datetime.now(UTC)
        )

        crud.clear_strava_revoked_at(user.id, db)

        assert _read(db, user.id).revoked_at is None

    def test_clearing_the_mark_of_a_missing_user_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.clear_strava_revoked_at(uuid.uuid4(), db)

    def test_an_in_app_unlink_clears_the_mark(self, db, user):
        crud.link_strava_account(user.id, _tokens(), db)
        crud.unlink_strava_tokens_if_refresh_token(
            user.id, _read(db, user.id).refresh_token, db, revoked_at=datetime.now(UTC)
        )

        crud.unlink_strava_account(user.id, db)

        assert _read(db, user.id).revoked_at is None


class TestStravaLinkedListing:
    def test_only_users_with_a_token_are_listed_in_id_order_and_paged_by_cursor(self, db):
        linked = [make_user(db).id for _ in range(3)]
        make_user(db)
        for user_id in linked:
            crud.link_strava_account(user_id, _tokens(), db)

        everyone = crud.list_user_ids_with_strava_linked(None, 100, db)
        first = crud.list_user_ids_with_strava_linked(None, 2, db)
        rest = crud.list_user_ids_with_strava_linked(first[-1], 2, db)

        assert everyone == sorted(linked)
        assert first + rest == sorted(linked)
