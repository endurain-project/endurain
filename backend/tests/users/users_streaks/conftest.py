"""Fixtures shared by the weekly streak tests."""

from datetime import UTC, datetime

import pytest

from tests._helpers.clock import platform_clock

#: Wednesday noon UTC; the week runs Monday 10th to Sunday 16th.
NOW = datetime(2025, 3, 12, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clock():
    platform_clock().moment = NOW
