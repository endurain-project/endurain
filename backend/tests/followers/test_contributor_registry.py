"""The store of the block clean-ups composition installs for the followers module."""

import pytest

import modules.followers.contributor_registry as registry
import modules.followers.contributors as followers_contributors


def _noop(*_args) -> None:
    return None


@pytest.fixture(autouse=True)
def _clean_followers_registry():
    registry.clear()
    yield
    registry.clear()


def test_nothing_is_cleaned_until_composition_installs_the_cleaners():
    with pytest.raises(RuntimeError, match="configure_followers_contributors"):
        registry.cleaners()


def test_registering_installs_the_cleaners_and_clear_removes_them():
    installed = followers_contributors.BlockCleaners(interactions=_noop, interaction_notifications=_noop)

    registry.register(installed)
    assert registry.cleaners() is installed

    registry.clear()

    with pytest.raises(RuntimeError):
        registry.cleaners()
