"""An owner, the viewers around them, the owner's activities with stored best efforts, and the reads of the routes."""

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from itertools import count
from types import SimpleNamespace

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import DEFAULT_START, make_activity, make_best_efforts
from tests._factories.followers import make_follow
from tests._factories.users import make_user


def activity_url(activity_id: uuid.UUID | str) -> str:
    """Return the URL of an activity."""
    return f"{core_config.ROOT_PATH}/activities/{activity_id}"


def user_url(user_id: uuid.UUID | str) -> str:
    """Return the URL of a user."""
    return f"{core_config.ROOT_PATH}/users/{user_id}"


@pytest.fixture
def people(committed_sessions):
    """An owner, an accepted follower, a follower still waiting to be accepted and a stranger, committed."""
    with committed_sessions() as db:
        owner = make_user(db, timezone="UTC")
        follower = make_user(db, timezone="UTC")
        pending = make_user(db, timezone="UTC")
        stranger = make_user(db, timezone="UTC")
        make_follow(db, follower.id, owner.id, accepted=True)
        make_follow(db, pending.id, owner.id, accepted=False)
        db.commit()
    return SimpleNamespace(owner=owner, follower=follower, pending=pending, stranger=stranger)


@pytest.fixture
def stored(committed_sessions, people) -> Callable[..., activity_schema.ActivityRead]:
    """Return a function that commits one of the owner's activities with best efforts of chosen values.

    Each activity starts a day after the one before it unless ``start`` says otherwise, and is public unless
    ``visibility`` says otherwise.
    """
    days = count()

    def make(
        efforts: Mapping[EffortKind, float] | None = None,
        *,
        start: datetime | None = None,
        visibility: activity_constants.ActivityVisibility = activity_constants.ActivityVisibility.PUBLIC,
        **overrides: object,
    ) -> activity_schema.ActivityRead:
        day = next(days)
        start = start or DEFAULT_START + timedelta(days=day)
        with committed_sessions() as db:
            activity = make_activity(
                db,
                people.owner.id,
                visibility=visibility,
                start_time=start,
                end_time=start + timedelta(hours=1),
                **overrides,
            )
            if efforts:
                make_best_efforts(db, activity, efforts)
            db.commit()
        return activity

    return make


@pytest.fixture
def read(sign_in, people):
    """Return the reads of the best efforts routes, each as one of the people, signed in once."""
    clients: dict[str, object] = {}

    def client(viewer: str):
        if viewer not in clients:
            clients[viewer] = sign_in(getattr(people, viewer)).client
        return clients[viewer]

    def activity(viewer: str, activity_id: uuid.UUID, **params: object):
        return client(viewer).get(f"{activity_url(activity_id)}/best-efforts", params=params)

    def detail(viewer: str, activity_id: uuid.UUID):
        return client(viewer).get(f"{activity_url(activity_id)}/detail")

    def records(viewer: str, sport: str = "run", *, user_id: uuid.UUID | None = None):
        return client(viewer).get(f"{user_url(user_id or people.owner.id)}/records", params={"sport": sport})

    def history(viewer: str, record_type: str, *, user_id: uuid.UUID | None = None, **params: object):
        return client(viewer).get(
            f"{user_url(user_id or people.owner.id)}/best-efforts", params={"record_type": record_type, **params}
        )

    def feed(viewer: str, scope: str = "following") -> dict[str, list[dict[str, object]]]:
        """The records of each activity on a feed, by activity id, in the feed's order."""
        response = client(viewer).get(f"{core_config.ROOT_PATH}/activities/feed", params={"scope": scope})
        assert response.status_code == 200, response.text
        return {item["id"]: item["records"] for item in response.json()["items"]}

    def rows(viewer: str, activity_id: uuid.UUID) -> dict[str, dict[str, object]]:
        """The rows of an activity's page, by record type."""
        response = activity(viewer, activity_id)
        assert response.status_code == 200, response.text
        return {row["record_type"]: row for row in response.json()["items"]}

    def top(viewer: str, sport: str = "run") -> dict[str, list[dict[str, object]]]:
        """The efforts of a sport's records, by record type."""
        response = records(viewer, sport)
        assert response.status_code == 200, response.text
        return {record["record_type"]: record["efforts"] for record in response.json()["records"]}

    def listed(viewer: str, record_type: str) -> list[str]:
        """The activity ids of a record type's history, newest first."""
        response = history(viewer, record_type)
        assert response.status_code == 200, response.text
        return [item["activity_id"] for item in response.json()["items"]]

    return SimpleNamespace(
        client=client,
        activity=activity,
        detail=detail,
        records=records,
        history=history,
        feed=feed,
        rows=rows,
        top=top,
        listed=listed,
    )
