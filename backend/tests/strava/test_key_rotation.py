"""Re-encrypting the stored Strava applications and tokens under the first key, as the scheduled job does it."""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import update

import modules.strava.crud as crud
import modules.strava.models as models
import modules.strava.scheduled_jobs as scheduled_jobs
import modules.strava.service as service
from tests._factories.users import make_user

_NEW_KEY = Fernet.generate_key().decode()
_OLD_KEY = Fernet.generate_key().decode()


def _under(key: str, plaintext: str) -> str:
    return Fernet(key.encode()).encrypt(plaintext.encode()).decode()


def _opens_with(key: str, token: str | None) -> bool:
    try:
        return token is not None and Fernet(key.encode()).decrypt(token.encode()) is not None
    except Exception:
        return False


@pytest.fixture
def keys(monkeypatch):
    """The old key is the only one configured at first; the new key joins in front of it."""
    monkeypatch.setenv("FERNET_KEY", _OLD_KEY)

    def rotate():
        monkeypatch.setenv("FERNET_KEY", f"{_NEW_KEY},{_OLD_KEY}")

    return rotate


def _link_under_old_key(db, user_id):
    db.execute(
        update(models.StravaClients)
        .where(models.StravaClients.user_id == user_id)
        .values(client_id=_under(_OLD_KEY, "client"), client_secret=_under(_OLD_KEY, "secret"))
    )
    db.execute(
        update(models.StravaLinks)
        .where(models.StravaLinks.user_id == user_id)
        .values(access_token=_under(_OLD_KEY, "access"), refresh_token=_under(_OLD_KEY, "refresh"))
    )
    db.expire_all()


def test_every_secret_moves_to_the_first_key_and_keeps_its_value(db, keys):
    user = make_user(db)
    _link_under_old_key(db, user.id)
    keys()

    service.reencrypt_stored_secrets(db)

    stored = crud.require_strava_integration(user.id, db)
    for secret, plain in (
        (stored.client_id, "client"),
        (stored.client_secret, "secret"),
        (stored.access_token, "access"),
        (stored.refresh_token, "refresh"),
    ):
        assert secret is not None
        assert Fernet(_NEW_KEY.encode()).decrypt(secret.encode()).decode() == plain


def test_rotating_the_keys_leaves_the_client_version_alone(db, keys):
    user = make_user(db)
    _link_under_old_key(db, user.id)
    keys()

    service.reencrypt_stored_secrets(db)

    assert crud.require_strava_integration(user.id, db).client_version == 1


def test_nothing_changes_while_one_key_is_configured(db, keys):
    user = make_user(db)
    _link_under_old_key(db, user.id)
    before = crud.require_strava_integration(user.id, db)

    service.reencrypt_stored_secrets(db)

    assert crud.require_strava_integration(user.id, db) == before


def test_a_user_with_nothing_linked_is_untouched(db, keys):
    user = make_user(db)
    keys()

    service.reencrypt_stored_secrets(db)

    stored = crud.require_strava_integration(user.id, db)
    assert (stored.client_id, stored.access_token) == (None, None)


def test_the_scheduled_job_runs_it_in_its_own_session(committed_sessions, keys):
    with committed_sessions() as db:
        user = make_user(db)
        _link_under_old_key(db, user.id)
        db.commit()
    keys()

    scheduled_jobs.reencrypt_stored_secrets()

    with committed_sessions() as db:
        stored = crud.require_strava_integration(user.id, db)
    assert _opens_with(_NEW_KEY, stored.access_token)
    assert _opens_with(_NEW_KEY, stored.client_id)
