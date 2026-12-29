"""The OAuth state is per user, carries its application encrypted, expires, is single-use and fails loudly."""

import uuid

import jasil.runtime as platform_runtime
import pytest

import core.attempt_state as core_attempt_state
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.oauth_state_store as strava_oauth_state_store
from tests._factories.strava import CLIENT, CLIENT_SECRET, UnavailableState


@pytest.fixture
def store():
    return strava_oauth_state_store.StravaOAuthStateStore(platform_runtime.get_state())


def test_the_stored_state_gives_its_application_once(store):
    user_id = uuid.uuid4()
    store.begin(user_id, "abc", CLIENT)

    assert store.consume(user_id, "abc") == CLIENT
    assert store.consume(user_id, "abc") is None


def test_a_state_stored_for_one_user_is_useless_to_another(store):
    owner, other = uuid.uuid4(), uuid.uuid4()
    store.begin(owner, "abc", CLIENT)

    assert store.consume(other, "abc") is None
    assert store.consume(owner, "abc") == CLIENT


def test_a_wrong_guess_uses_the_state_up(store):
    user_id = uuid.uuid4()
    store.begin(user_id, "abc", CLIENT)

    assert store.consume(user_id, "abd") is None
    assert store.consume(user_id, "abc") is None


def test_a_new_state_replaces_the_old_one(store):
    user_id = uuid.uuid4()
    store.begin(user_id, "first", CLIENT)
    store.begin(user_id, "second", CLIENT)

    assert store.consume(user_id, "first") is None


def test_the_application_is_stored_encrypted(store):
    user_id = uuid.uuid4()
    store.begin(user_id, "abc", CLIENT)

    stored = platform_runtime.get_state().get(store._key(user_id))
    assert stored is not None
    assert CLIENT_SECRET.encode() not in stored


def test_a_bare_state_the_release_before_stored_is_not_good(store):
    user_id = uuid.uuid4()
    platform_runtime.get_state().set(store._key(user_id), b"abc", ttl_seconds=60)

    assert store.consume(user_id, "abc") is None


def test_nothing_stored_never_matches(store):
    assert store.consume(uuid.uuid4(), "") is None


def test_the_state_expires_after_its_lifetime(store, advance_state_clock):
    user_id = uuid.uuid4()
    store.begin(user_id, "abc", CLIENT)

    advance_state_clock(strava_constants.OAUTH_STATE_TTL_SECONDS + 1)

    assert store.consume(user_id, "abc") is None


@pytest.mark.parametrize("call", [lambda s, user: s.begin(user, "a", CLIENT), lambda s, user: s.consume(user, "a")])
def test_an_unreachable_state_store_is_reported_not_swallowed(call):
    store = strava_oauth_state_store.StravaOAuthStateStore(UnavailableState())

    with pytest.raises(core_attempt_state.StateUnavailableError):
        call(store, uuid.uuid4())
