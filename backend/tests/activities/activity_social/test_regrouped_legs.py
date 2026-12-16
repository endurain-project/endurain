"""Likes and comments on activities stored on their own move to the multisport activity that groups them."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.service as activity_service
import modules.activities.activity_social.models as social_models
import modules.activities.activity_social.service as social_service
import modules.activities.contributor_registry as activities_contributor_registry
from tests._factories.activities import DEFAULT_START, make_activity_at, make_comment, make_like, make_parsed_activity
from tests._factories.users import make_user


@pytest.fixture
def owner(db):
    return make_user(db, timezone="UTC")


@pytest.fixture
def legs(db, owner):
    """Two activities of the owner, back to back, stored on their own."""
    return [
        make_activity_at(db, owner.id, DEFAULT_START + timedelta(minutes=20 * index), duration=timedelta(minutes=20))
        for index in range(2)
    ]


def _regroup(db, owner, legs):
    parent = activity_service.regroup_legs(
        make_parsed_activity(owner.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
        [leg.id for leg in legs],
        db,
    )
    assert parent is not None
    db.expire_all()
    return parent


def _rows(db, model, activity_id):
    return list(db.scalars(select(model).where(model.activity_id == activity_id).order_by(model.created_at)))


class TestRegroupingActivitiesStoredOnTheirOwn:
    def test_their_comments_move_to_the_multisport_activity_with_their_ids_and_times(self, db, owner, legs):
        alice, bob = make_user(db), make_user(db)
        first = make_comment(db, legs[0], alice.id, "Strong swim", created_at=DEFAULT_START + timedelta(hours=2))
        second = make_comment(db, legs[1], bob.id, "Fast ride", created_at=DEFAULT_START + timedelta(hours=3))
        again = make_comment(db, legs[1], alice.id, "Again", created_at=DEFAULT_START + timedelta(hours=4))

        parent = _regroup(db, owner, legs)

        moved = _rows(db, social_models.ActivityComment, parent.id)
        assert [(row.id, row.created_at, row.user_id, row.body) for row in moved] == [
            (comment.id, comment.created_at, comment.user_id, comment.body) for comment in (first, second, again)
        ]
        assert {row.activity_owner_id for row in moved} == {owner.id}

    def test_a_person_who_liked_several_of_them_keeps_their_earliest_like_on_the_multisport_activity(
        self, db, owner, legs
    ):
        alice, bob = make_user(db), make_user(db)
        make_like(db, legs[0], alice.id, created_at=DEFAULT_START + timedelta(hours=3))
        earliest = make_like(db, legs[1], alice.id, created_at=DEFAULT_START + timedelta(hours=2))
        only = make_like(db, legs[1], bob.id, created_at=DEFAULT_START + timedelta(hours=4))

        parent = _regroup(db, owner, legs)

        moved = _rows(db, social_models.ActivityLike, parent.id)
        assert [(row.id, row.created_at, row.user_id) for row in moved] == [
            (earliest.id, earliest.created_at, alice.id),
            (only.id, only.created_at, bob.id),
        ]
        assert {row.activity_owner_id for row in moved} == {owner.id}

    def test_the_legs_keep_none(self, db, owner, legs):
        alice = make_user(db)
        for leg in legs:
            make_like(db, leg, alice.id)
            make_comment(db, leg, alice.id)

        _regroup(db, owner, legs)

        for leg in legs:
            assert _rows(db, social_models.ActivityLike, leg.id) == []
            assert _rows(db, social_models.ActivityComment, leg.id) == []

    def test_the_multisport_activitys_summary_counts_them_and_its_lists_show_them(self, db, owner, legs):
        alice, bob = make_user(db), make_user(db)
        make_like(db, legs[0], alice.id)
        make_like(db, legs[1], alice.id)
        make_like(db, legs[1], bob.id)
        make_comment(db, legs[0], alice.id)
        make_comment(db, legs[1], bob.id)

        parent = _regroup(db, owner, legs)

        [summary] = activities_contributor_registry.resolve_social([parent], owner.id, db).values()
        assert (summary.like_count, summary.comment_count) == (2, 2)
        likes = social_service.list_likes(parent.id, owner.id, None, 10, db)
        assert sorted(like.user_id for like in likes.items) == sorted([alice.id, bob.id])
        comments = social_service.list_comments(parent.id, owner.id, None, 10, db)
        assert sorted(comment.user_id for comment in comments.items) == sorted([alice.id, bob.id])

    def test_a_regroup_that_stages_nothing_leaves_them_where_they_were(self, db, owner, legs):
        alice = make_user(db)
        like = make_like(db, legs[0], alice.id)
        comment = make_comment(db, legs[0], alice.id)

        parent = activity_service.regroup_legs(
            make_parsed_activity(owner.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
            [legs[0].id, legs[1].id, uuid.uuid4()],
            db,
        )

        assert parent is None
        assert [row.id for row in _rows(db, social_models.ActivityLike, legs[0].id)] == [like.id]
        assert [row.id for row in _rows(db, social_models.ActivityComment, legs[0].id)] == [comment.id]
