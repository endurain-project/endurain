"""Tests that a limit the frontend repeats as a literal stays equal to the backend's.

The retrieve dialogs cap the range a user may pick before the request is sent; the backend refuses a longer one. No
response carries those limits, so the frontend repeats them, and this test fails when one side changes alone.
"""

import re
from pathlib import Path

import pytest

import core.sync_runner as core_sync_runner
import modules.garmin.constants as garmin_constants

_INTEGRATION_CONSTANTS = Path(__file__).parents[3] / "frontend" / "src" / "features" / "integrations" / "constants.ts"


def _frontend_constant(name: str) -> int:
    match = re.search(rf"^export const {name} = (\d+)$", _INTEGRATION_CONSTANTS.read_text(), re.MULTILINE)
    assert match is not None, f"{name} is not a numeric constant in {_INTEGRATION_CONSTANTS}"
    return int(match.group(1))


@pytest.mark.parametrize(
    ("frontend_name", "backend_value"),
    [
        ("MAX_ACTIVITIES_RANGE_DAYS", core_sync_runner.MAX_ACTIVITIES_RANGE_DAYS),
        ("MAX_GARMIN_HEALTH_RANGE_DAYS", garmin_constants.MAX_HEALTH_RANGE_DAYS),
    ],
)
def test_the_frontend_retrieve_range_limit_equals_the_backends(frontend_name: str, backend_value: int) -> None:
    assert _frontend_constant(frontend_name) == backend_value
