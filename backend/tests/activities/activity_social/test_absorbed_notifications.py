"""Like and comment notifications follow the activity that absorbs the one they name, in a regroup or a merge."""

from datetime import timedelta

import pytest
from sqlalchemy import select

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.service as activity_service
import modules.notifications.constants as notifications_constants
import modules.notifications.models as notifications_models
from tests._factories.activities import DEFAULT_START, make_activity_at, make_parsed_activity
from tests._factories.notifications import make_notification_of
from tests._factories.users import make_user
from tests.activities.activity_social.test_merged_activities import _merge, _stage_pair

_LIKE = notifications_constants.NotificationType.ACTIVITY_LIKE
_COMMENT = notifications_constants.NotificationType.ACTIVITY_COMMENT
_NEW_ACTIVITY = notifications_constants.NotificationType.NEW_ACTIVITY


def _notify(db, owner_id, notification_type, actor_id, activity_id, hours=0):
    return make_notification_of(
        db,
        owner_id,
        notification_type,
        {"user_id": str(actor_id), "user_name": "Alice", "user_username": "alice", "activity_id": str(activity_id)},
        created_at=DEFAULT_START + timedelta(hours=hours),
    )


def _stored(db, owner_id):
    """The owner's notifications as ``{id: (type, activity)}``."""
    rows = db.scalars(
        select(notifications_models.Notification).where(notifications_models.Notification.user_id == owner_id)
    ).all()
    return {row.id: (row.type, (row.options or {}).get("activity_id")) for row in rows}


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


def _regroup(db, owner, legs):
    parent = activity_service.regroup_legs(
        make_parsed_activity(owner.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
        [leg.id for leg in legs],
        db,
    )
    assert parent is not None
    return parent


def _absorb_by_regroup(db, owner):
    legs = [
        make_activity_at(db, owner.id, DEFAULT_START + timedelta(minutes=20 * index), duration=timedelta(minutes=20))
        for index in range(2)
    ]
    return [leg.id for leg in legs], lambda: _regroup(db, owner, legs).id


def _absorb_by_merge(db, owner):
    kept, merged = _stage_pair(db, owner.id)
    return [merged.id, kept.id], lambda: (_merge(owner.id)(db), kept.id)[1]


@pytest.fixture(params=[_absorb_by_regroup, _absorb_by_merge], ids=["regroup", "merge"])
def absorption(request, db, owner):
    """The two activities that end up as one, the first of them absorbed, and the function that does it.

    The function returns the surviving activity's id.
    """
    return request.param(db, owner)


class TestNotificationsOfAbsorbedActivities:
    def test_like_and_comment_notifications_name_the_surviving_activity(self, db, owner, absorption):
        (absorbed, other), absorb = absorption
        alice, bob = make_user(db), make_user(db)
        notified = [
            _notify(db, owner.id, _LIKE, alice.id, absorbed),
            _notify(db, owner.id, _COMMENT, alice.id, absorbed, hours=1),
            _notify(db, owner.id, _COMMENT, alice.id, absorbed, hours=2),
            _notify(db, owner.id, _COMMENT, bob.id, other, hours=3),
        ]

        survivor = absorb()

        stored = _stored(db, owner.id)
        assert {stored[n.id] for n in notified} == {
            (_LIKE.stored, str(survivor)),
            (_COMMENT.stored, str(survivor)),
        }
        assert len(stored) == 4

    def test_a_person_who_liked_both_keeps_only_their_earliest_like_notification(self, db, owner, absorption):
        (absorbed, other), absorb = absorption
        alice, bob = make_user(db), make_user(db)
        _notify(db, owner.id, _LIKE, alice.id, absorbed, hours=3)
        earliest = _notify(db, owner.id, _LIKE, alice.id, other, hours=1)
        bobs = _notify(db, owner.id, _LIKE, bob.id, absorbed, hours=2)

        survivor = absorb()

        assert _stored(db, owner.id) == {
            earliest.id: (_LIKE.stored, str(survivor)),
            bobs.id: (_LIKE.stored, str(survivor)),
        }

    def test_other_types_and_other_activities_stay(self, db, owner, absorption):
        (absorbed, _other), absorb = absorption
        alice = make_user(db)
        new_activity = _notify(db, owner.id, _NEW_ACTIVITY, alice.id, absorbed)
        unrelated_id = make_activity_at(db, owner.id, DEFAULT_START + timedelta(days=3)).id
        unrelated = _notify(db, owner.id, _LIKE, alice.id, unrelated_id)

        absorb()

        assert _stored(db, owner.id) == {
            new_activity.id: (_NEW_ACTIVITY.stored, str(absorbed)),
            unrelated.id: (_LIKE.stored, str(unrelated_id)),
        }
