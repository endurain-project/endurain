"""Re-encrypting the secrets in the stored Garmin Connect tokens under the first key, as the scheduled job does it."""

import pytest
from cryptography.fernet import Fernet

import modules.integrations.garmin.crud as crud
import modules.integrations.garmin.scheduled_jobs as scheduled_jobs
import modules.integrations.garmin.service as service
from tests._factories.users import make_user

_NEW_KEY = Fernet.generate_key().decode()
_OLD_KEY = Fernet.generate_key().decode()
_STRANGER_KEY = Fernet.generate_key().decode()


def _under(key: str, plaintext: str) -> str:
    return Fernet(key.encode()).encrypt(plaintext.encode()).decode()


def _opens_with(key: str, token: str) -> bool:
    try:
        return Fernet(key.encode()).decrypt(token.encode()) is not None
    except Exception:
        return False


@pytest.fixture
def keys(monkeypatch):
    """The old key is the only one configured at first; the new key joins in front of it."""
    monkeypatch.setenv("FERNET_KEY", _OLD_KEY)

    def rotate():
        monkeypatch.setenv("FERNET_KEY", f"{_NEW_KEY},{_OLD_KEY}")

    return rotate


def _token(db, user_id):
    db.flush()
    db.expire_all()
    stored = crud.get_garmin_link(user_id, db)
    assert stored is not None
    return stored.token


def _link_under_old_key(db, user_id):
    token = {"di_token": _under(_OLD_KEY, "g-access"), "di_refresh_token": _under(_OLD_KEY, "g-refresh"), "n": 1}
    crud.link_garminconnect_account(user_id, token, db)
    db.flush()


def test_every_secret_moves_to_the_first_key_and_the_other_keys_stay(db, keys):
    user = make_user(db)
    _link_under_old_key(db, user.id)
    keys()

    service.reencrypt_stored_secrets(db)

    token = _token(db, user.id)
    assert Fernet(_NEW_KEY.encode()).decrypt(token["di_token"].encode()) == b"g-access"
    assert Fernet(_NEW_KEY.encode()).decrypt(token["di_refresh_token"].encode()) == b"g-refresh"
    assert token["n"] == 1


def test_a_personal_api_key_moves_to_the_first_key_and_the_rest_of_the_token_stays(db, keys):
    user = make_user(db)
    token = {"method": "personal_api_key", "api_key": _under(_OLD_KEY, "personal-key"), "is_cn": True}
    crud.link_garminconnect_account(user.id, token, db, sync_gear=False)
    keys()

    service.reencrypt_stored_secrets(db)

    stored = _token(db, user.id)
    assert Fernet(_NEW_KEY.encode()).decrypt(stored["api_key"].encode()) == b"personal-key"
    assert (stored["method"], stored["is_cn"]) == ("personal_api_key", True)


def test_nothing_changes_while_one_key_is_configured(db, keys):
    user = make_user(db)
    _link_under_old_key(db, user.id)
    before = _token(db, user.id)

    service.reencrypt_stored_secrets(db)

    assert _token(db, user.id) == before


def test_a_secret_no_configured_key_opens_is_left_as_it_is(db, keys):
    user = make_user(db)
    stranger_token = {"di_token": _under(_STRANGER_KEY, "x"), "di_refresh_token": _under(_OLD_KEY, "y")}
    crud.link_garminconnect_account(user.id, stranger_token, db)
    keys()

    service.reencrypt_stored_secrets(db)

    token = _token(db, user.id)
    assert token["di_token"] == stranger_token["di_token"]
    assert _opens_with(_NEW_KEY, token["di_refresh_token"])


def test_a_user_with_nothing_linked_is_untouched(db, keys):
    user = make_user(db)
    keys()

    service.reencrypt_stored_secrets(db)

    assert _token(db, user.id) is None


def test_the_scheduled_job_runs_it_in_its_own_session(committed_sessions, keys):
    with committed_sessions() as db:
        user = make_user(db)
        _link_under_old_key(db, user.id)
        db.commit()
    keys()

    scheduled_jobs.reencrypt_stored_secrets()

    with committed_sessions() as db:
        token = crud.get_garmin_link(user.id, db).token
    assert _opens_with(_NEW_KEY, token["di_token"])


def test_a_token_with_no_secrets_and_a_secret_already_under_the_first_key_are_left_as_they_are(db, keys):
    bare, current = make_user(db), make_user(db)
    crud.link_garminconnect_account(bare.id, {"client_id": "garmin"}, db)
    already = {"di_token": _under(_NEW_KEY, "g-access"), "di_refresh_token": _under(_NEW_KEY, "g-refresh")}
    crud.link_garminconnect_account(current.id, already, db)
    keys()

    service.reencrypt_stored_secrets(db)

    assert _token(db, bare.id) == {"client_id": "garmin"}
    assert _token(db, current.id) == already
