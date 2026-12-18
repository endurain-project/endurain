"""Fixtures for the training threshold detection tests."""

import pytest

from tests._factories.users import make_user


@pytest.fixture
def user(db):
    """A user whose day is read in UTC."""
    return make_user(db, timezone="UTC")
