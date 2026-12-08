"""An owner and the people around them, and the owner's activities, for the kudos and comments tests."""

from collections.abc import Callable
from types import SimpleNamespace

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
from tests._factories.activities import make_activity
from tests._factories.followers import make_block, make_follow
from tests._factories.users import make_user


@pytest.fixture
def people(committed_sessions):
    """An owner, an accepted and a pending follower, a stranger, a user the owner blocked and one who blocked them."""
    with committed_sessions() as db:
        owner = make_user(db, timezone="UTC")
        follower = make_user(db, timezone="UTC")
        pending = make_user(db, timezone="UTC")
        stranger = make_user(db, timezone="UTC")
        blocked = make_user(db, timezone="UTC")
        blocker = make_user(db, timezone="UTC")
        make_follow(db, follower.id, owner.id, accepted=True)
        make_follow(db, pending.id, owner.id, accepted=False)
        make_block(db, owner.id, blocked.id)
        make_block(db, blocker.id, owner.id)
        db.commit()
    return SimpleNamespace(
        owner=owner, follower=follower, pending=pending, stranger=stranger, blocked=blocked, blocker=blocker
    )


@pytest.fixture
def make_owned_activity(committed_sessions, people) -> Callable[..., activity_schema.ActivityRead]:
    """Return a function that commits one of the owner's activities."""

    def make(
        visibility: activity_constants.ActivityVisibility = activity_constants.ActivityVisibility.PRIVATE,
        **overrides: object,
    ) -> activity_schema.ActivityRead:
        with committed_sessions() as db:
            activity = make_activity(db, people.owner.id, visibility=visibility, **overrides)
            db.commit()
        return activity

    return make
