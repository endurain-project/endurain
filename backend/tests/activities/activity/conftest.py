"""Fixtures shared by the activity tests: committed users, a signed-in client and a way to arrange committed rows."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest

import modules.activities.activity.bulk_edit_constants as bulk_edit_constants
import modules.activities.activity.bulk_edit_job_service as bulk_edit_job_service
import modules.activities.activity.events as activity_events
import tests._factories.activities as activity_factories
from tests._factories.users import make_user
from tests._helpers.pools import DrainedPool


@pytest.fixture
def bulk_edit_pool(committed_sessions, monkeypatch) -> Iterator[DrainedPool]:
    """The bulk edit pool replaced by one a test can drain, shut down before the database is reset."""
    drained = DrainedPool(
        "test-bulk-edit",
        workers=bulk_edit_constants.BULK_EDIT_POOL_WORKERS,
        max_pending=bulk_edit_constants.BULK_EDIT_POOL_MAX_PENDING,
    )
    monkeypatch.setattr(bulk_edit_job_service, "_pool", drained)
    yield drained
    drained.shutdown(wait=True)


@pytest.fixture
def arrange(committed_sessions) -> Callable[[Callable[[Any], Any]], Any]:
    """Return a function that runs an arranging step in a session it commits, and returns the step's result."""

    def run(step: Callable[[Any], Any]) -> Any:
        with committed_sessions() as db:
            result = step(db)
            db.commit()
        return result

    return run


@pytest.fixture
def owner(arrange):
    """A committed user in UTC."""
    return arrange(lambda db: make_user(db, timezone="UTC"))


@pytest.fixture
def other(arrange):
    """A second committed user in UTC."""
    return arrange(lambda db: make_user(db, timezone="UTC"))


@pytest.fixture
def me(sign_in, owner):
    """The owner, signed in to the production application."""
    return sign_in(owner)


@pytest.fixture
def make_committed_activity(arrange):
    """Return a function that commits an activity for a user and returns it."""

    def make(user, **overrides):
        return arrange(lambda db: activity_factories.make_activity(db, user.id, **overrides))

    return make


@pytest.fixture
def published(_publish_local_platform) -> dict[str, list]:
    """The activity events the bus delivered so far, by event type (best-effort delivery runs inline on commit)."""
    delivered: dict[str, list] = {}
    for event_type in (
        activity_events.ACTIVITY_CREATED,
        activity_events.ACTIVITY_UPDATED,
        activity_events.ACTIVITY_SPORT_CHANGED,
        activity_events.ACTIVITY_HIDDEN_CHANGED,
        activity_events.ACTIVITY_THRESHOLD_USE_CHANGED,
        activity_events.ACTIVITY_RACE_CHANGED,
        activity_events.ACTIVITY_DELETED,
    ):
        delivered[event_type] = []
        _publish_local_platform.events.subscribe(event_type, delivered[event_type].append)
    return delivered
