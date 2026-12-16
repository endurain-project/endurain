"""Fixtures for the training thresholds tests."""

import pytest

from tests._factories.users import make_user


@pytest.fixture
def user(db):
    """A user whose day is read in UTC."""
    return make_user(db, timezone="UTC")


@pytest.fixture
def other(db):
    """Another user."""
    return make_user(db, timezone="UTC")
