"""Likes and comments are stored, listed newest first and removed on the real database."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import core.exceptions as core_exceptions
import modules.activities.activity.crud as activity_crud
import modules.activities.activity_social.crud as social_crud
import modules.activities.activity_social.models as social_models
import modules.users.users.crud as users_crud
from tests._factories.activities import DEFAULT_START, make_activity, make_comment, make_like
from tests._factories.users import make_user


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def activity(db, owner):
    return make_activity(db, owner.id)


@pytest.fixture
def liker(db):
    return make_user(db)


class TestLike:
    def test_a_like_keeps_who_liked_which_activity_and_the_owner(self, db, owner, activity, liker):
        like = make_like(db, activity, liker.id)

        row = db.get(social_models.ActivityLike, like.id)
        assert (row.activity_id, row.activity_owner_id, row.user_id) == (activity.id, owner.id, liker.id)
        assert like.created_at.tzinfo is not None

    def test_a_second_like_from_the_same_user_is_a_conflict_and_the_session_stays_usable(self, db, activity, liker):
        make_like(db, activity, liker.id)

        with pytest.raises(core_exceptions.ConflictError, match="Activity already liked"):
            social_crud.create_like(activity.id, activity.user_id, liker.id, db)

        assert social_crud.count_for_activities([activity.id], db) == ({activity.id: 1}, {})

    def test_the_owner_cannot_add_like_to_their_own_activity(self, db, owner, activity):
        with pytest.raises(IntegrityError, match="ck_activity_likes_not_owner"):
            social_crud.create_like(activity.id, owner.id, owner.id, db)

    def test_a_like_is_read_only_through_its_own_activity(self, db, activity, owner, liker):
        like = make_like(db, activity, liker.id)
        other = make_activity(db, owner.id)

        assert social_crud.get_like(activity.id, like.id, db) == like
        assert social_crud.get_like(other.id, like.id, db) is None

    def test_only_the_liker_can_delete_a_like(self, db, activity, liker, owner):
        like = make_like(db, activity, liker.id)

        assert social_crud.delete_like(activity.id, like.id, owner.id, db) is None
        assert social_crud.get_like(activity.id, like.id, db) is not None
        assert social_crud.delete_like(activity.id, like.id, liker.id, db) == like
        assert social_crud.get_like(activity.id, like.id, db) is None

    def test_the_liker_can_like_again_after_removing_it(self, db, activity, liker):
        like = make_like(db, activity, liker.id)
        social_crud.delete_like(activity.id, like.id, liker.id, db)

        assert make_like(db, activity, liker.id).id != like.id

    def test_like_list_newest_first_and_a_cursor_walks_them_without_a_repeat(self, db, activity):
        likes = [
            make_like(db, activity, make_user(db).id, created_at=DEFAULT_START + timedelta(minutes=minute))
            for minute in (0, 5, 5, 10, 15)
        ]

        walked = []
        after = None
        while page := social_crud.list_likes_after(activity.id, after, 2, db):
            walked += page
            after = (page[-1].created_at, page[-1].id)

        assert [item.id for item in walked] == [
            item.id for item in sorted(likes, key=lambda item: (item.created_at, item.id), reverse=True)
        ]
        assert [item.created_at for item in walked] == sorted((item.created_at for item in likes), reverse=True)

    def test_like_list_only_those_of_the_activity(self, db, owner, activity, liker):
        make_like(db, activity, liker.id)
        make_like(db, make_activity(db, owner.id), liker.id)

        assert len(social_crud.list_likes_after(activity.id, None, 10, db)) == 1

    def test_the_like_a_viewer_gave_are_found_by_activity(self, db, owner, activity, liker):
        other = make_activity(db, owner.id)
        untouched = make_activity(db, owner.id)
        mine = make_like(db, activity, liker.id)
        make_like(db, activity, make_user(db).id)
        mine_other = make_like(db, other, liker.id)

        found = social_crud.viewer_likes_for_activities([activity.id, other.id, untouched.id], liker.id, db)

        assert found == {activity.id: mine.id, other.id: mine_other.id}

    def test_a_like_names_its_activity_until_it_is_deleted(self, db, activity, liker):
        like = make_like(db, activity, liker.id)

        assert social_crud.lock_like_activity_id(like.id, db) == activity.id
        social_crud.delete_like(activity.id, like.id, liker.id, db)
        assert social_crud.lock_like_activity_id(like.id, db) is None
        assert social_crud.lock_like_activity_id(uuid.uuid4(), db) is None


class TestComments:
    def test_a_comment_keeps_its_body_author_and_the_owner(self, db, owner, activity, liker):
        comment = make_comment(db, activity, liker.id, "  Well run \n")

        assert (comment.activity_id, comment.activity_owner_id, comment.user_id) == (activity.id, owner.id, liker.id)
        assert comment.body == "  Well run \n"
        assert social_crud.get_comment(activity.id, comment.id, db) == comment

    def test_one_user_may_comment_many_times(self, db, activity, liker):
        make_comment(db, activity, liker.id)
        make_comment(db, activity, liker.id)

        assert social_crud.count_user_comments(activity.id, liker.id, db) == 2

    def test_a_comment_is_read_only_through_its_own_activity(self, db, owner, activity, liker):
        comment = make_comment(db, activity, liker.id)
        other = make_activity(db, owner.id)

        assert social_crud.get_comment(other.id, comment.id, db) is None
        assert social_crud.delete_comment(other.id, comment.id, db) is None
        assert social_crud.get_comment(activity.id, comment.id, db) is not None

    def test_a_comment_is_deleted_whoever_asks(self, db, activity, liker):
        comment = make_comment(db, activity, liker.id)

        assert social_crud.delete_comment(activity.id, comment.id, db) == comment
        assert social_crud.get_comment(activity.id, comment.id, db) is None
        assert social_crud.delete_comment(activity.id, comment.id, db) is None

    def test_comments_list_newest_first_and_a_cursor_walks_them_without_a_repeat(self, db, activity, liker):
        comments = [
            make_comment(db, activity, liker.id, str(minute), created_at=DEFAULT_START + timedelta(minutes=minute))
            for minute in (0, 5, 5, 10, 15)
        ]

        walked = []
        after = None
        while page := social_crud.list_comments_after(activity.id, after, 2, db):
            walked += page
            after = (page[-1].created_at, page[-1].id)

        assert [item.id for item in walked] == [
            item.id for item in sorted(comments, key=lambda item: (item.created_at, item.id), reverse=True)
        ]

    def test_a_comment_names_its_activity_until_they_are_deleted(self, db, activity, liker):
        comment = make_comment(db, activity, liker.id)

        assert social_crud.lock_comment_activity_id(comment.id, db) == activity.id
        social_crud.delete_comment(activity.id, comment.id, db)
        assert social_crud.lock_comment_activity_id(comment.id, db) is None

    def test_a_user_comment_count_ignores_other_users_and_activities(self, db, owner, activity, liker):
        make_comment(db, activity, liker.id)
        make_comment(db, activity, make_user(db).id)
        make_comment(db, make_activity(db, owner.id), liker.id)

        assert social_crud.count_user_comments(activity.id, liker.id, db) == 1


class TestCounts:
    def test_like_and_comments_are_counted_per_activity_and_an_empty_one_has_no_entry(self, db, owner, activity):
        busy, quiet = make_activity(db, owner.id), make_activity(db, owner.id)
        for _ in range(2):
            make_like(db, activity, make_user(db).id)
        make_like(db, busy, make_user(db).id)
        make_comment(db, busy, make_user(db).id)
        make_comment(db, busy, make_user(db).id)

        likes, comments = social_crud.count_for_activities([activity.id, busy.id, quiet.id], db)

        assert likes == {activity.id: 2, busy.id: 1}
        assert comments == {busy.id: 2}

    def test_no_activities_count_nothing(self, db):
        assert social_crud.count_for_activities([], db) == ({}, {})


class TestDeleteBetween:
    def test_the_interactions_in_both_directions_go_and_third_parties_stay(self, db):
        alice, bob, carol = make_user(db), make_user(db), make_user(db)
        alice_run, bob_run = make_activity(db, alice.id), make_activity(db, bob.id)
        make_like(db, alice_run, bob.id)
        make_comment(db, alice_run, bob.id)
        make_like(db, bob_run, alice.id)
        make_comment(db, bob_run, alice.id)
        kept_likes = [make_like(db, alice_run, carol.id), make_like(db, bob_run, carol.id)]
        kept_comments = [make_comment(db, alice_run, carol.id), make_comment(db, bob_run, carol.id)]

        social_crud.delete_between(alice.id, bob.id, db)

        assert set(db.scalars(select(social_models.ActivityLike.id))) == {like.id for like in kept_likes}
        assert set(db.scalars(select(social_models.ActivityComment.id))) == {comment.id for comment in kept_comments}

    def test_a_user_own_comment_on_their_own_activity_is_not_between_two_users(self, db):
        alice, bob = make_user(db), make_user(db)
        own = make_comment(db, make_activity(db, alice.id), alice.id)

        social_crud.delete_between(alice.id, bob.id, db)

        assert social_crud.lock_comment_activity_id(own.id, db) is not None


class TestCascades:
    def test_deleting_an_activity_removes_its_like_and_comments(self, db, owner, activity, liker):
        like, comment = make_like(db, activity, liker.id), make_comment(db, activity, liker.id)

        activity_crud.delete_activity(activity.id, owner.id, db, if_match="*")

        assert social_crud.lock_like_activity_id(like.id, db) is None
        assert social_crud.lock_comment_activity_id(comment.id, db) is None

    def test_deleting_the_liker_removes_what_they_gave(self, db, activity, liker):
        other = make_user(db)
        like, comment = make_like(db, activity, liker.id), make_comment(db, activity, liker.id)
        kept = make_like(db, activity, other.id)

        users_crud.delete_user(liker.id, db)

        assert social_crud.lock_like_activity_id(like.id, db) is None
        assert social_crud.lock_comment_activity_id(comment.id, db) is None
        assert social_crud.lock_like_activity_id(kept.id, db) is not None

    def test_deleting_the_owner_removes_everything_on_their_activities(self, db, owner, activity, liker):
        like, comment = make_like(db, activity, liker.id), make_comment(db, activity, liker.id)

        users_crud.delete_user(owner.id, db)

        assert social_crud.lock_like_activity_id(like.id, db) is None
        assert social_crud.lock_comment_activity_id(comment.id, db) is None
