"""Tests that a limit the frontend repeats as a literal stays equal to the backend's.

The retrieve dialogs refuse a range that starts before the earliest day a sync may start before the request is sent;
the backend refuses it too. No response carries that date, so the frontend repeats it, and this test fails when one
side changes alone.
"""

import re
from datetime import date
from pathlib import Path

import core.sync_runner as core_sync_runner

_INTEGRATION_CONSTANTS = Path(__file__).parents[3] / "frontend" / "src" / "features" / "integrations" / "constants.ts"


def _frontend_date_constant(name: str) -> date:
    match = re.search(
        rf"^export const {name} = ['\"](\d{{4}}-\d{{2}}-\d{{2}})['\"]$",
        _INTEGRATION_CONSTANTS.read_text(),
        re.MULTILINE,
    )
    assert match is not None, f"{name} is not a quoted ISO date constant in {_INTEGRATION_CONSTANTS}"
    return date.fromisoformat(match.group(1))


def test_the_frontend_earliest_sync_date_equals_the_backends() -> None:
    assert _frontend_date_constant("EARLIEST_SYNC_DATE") == core_sync_runner.EARLIEST_SYNC_DATE
