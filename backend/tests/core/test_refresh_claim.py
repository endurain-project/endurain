"""The owner-token claim that lets one process at a time refresh a token."""

import uuid

import jasil.providers as platform_providers
import pytest
from jasil.backends.state_memory import MemoryState

import core.refresh_claim as core_refresh_claim
from tests._factories.state import DownState
from tests._helpers.clock import memory_state, platform_clock

KEY = "endurain:acme:token_refresh:user-1"
TTL = 60


@pytest.fixture
def state() -> MemoryState:
    """A fresh in-memory state."""
    return memory_state()


def test_the_first_caller_gets_an_owner_token_and_a_second_gets_none(state):
    owner = core_refresh_claim.claim(state, KEY, TTL)

    assert isinstance(owner, bytes)
    assert len(owner) == 16
    assert core_refresh_claim.claim(state, KEY, TTL) is None


def test_each_claim_has_its_own_owner_token(state):
    first = core_refresh_claim.claim(state, KEY, TTL)
    second = core_refresh_claim.claim(state, KEY + "-other", TTL)

    assert first is not None
    assert second is not None
    assert first != second


def test_the_stored_value_is_the_owner_token(state):
    owner = core_refresh_claim.claim(state, KEY, TTL)

    assert state.get(KEY) == owner


def test_a_release_by_the_holder_frees_the_claim(state):
    owner = core_refresh_claim.claim(state, KEY, TTL)
    assert owner is not None

    core_refresh_claim.release(state, KEY, owner)

    assert core_refresh_claim.claim(state, KEY, TTL) is not None


def test_a_release_with_another_owner_token_frees_nothing(state):
    core_refresh_claim.claim(state, KEY, TTL)

    core_refresh_claim.release(state, KEY, uuid.uuid4().bytes)

    assert core_refresh_claim.claim(state, KEY, TTL) is None


def test_an_expired_claim_taken_by_another_holder_is_not_freed_by_the_first(state):
    first = core_refresh_claim.claim(state, KEY, TTL)
    assert first is not None
    platform_clock().advance(TTL + 1)
    second = core_refresh_claim.claim(state, KEY, TTL)
    assert second is not None

    core_refresh_claim.release(state, KEY, first)

    assert core_refresh_claim.claim(state, KEY, TTL) is None
    assert state.get(KEY) == second


def test_an_unreleased_claim_expires_on_its_own(state):
    core_refresh_claim.claim(state, KEY, TTL)
    platform_clock().advance(TTL + 1)

    assert core_refresh_claim.claim(state, KEY, TTL) is not None


def test_releasing_the_unrecorded_owner_frees_nothing(state):
    core_refresh_claim.claim(state, KEY, TTL)

    core_refresh_claim.release(state, KEY, core_refresh_claim.UNRECORDED_OWNER)

    assert core_refresh_claim.claim(state, KEY, TTL) is None


def test_an_unreachable_state_is_raised_by_claim_and_release():
    with pytest.raises(platform_providers.StateBackendUnavailableError):
        core_refresh_claim.claim(DownState(), KEY, TTL)
    with pytest.raises(platform_providers.StateBackendUnavailableError):
        core_refresh_claim.release(DownState(), KEY, b"x")
