"""Kudos and comments are stored, listed newest first and removed on the real database."""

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
from tests._factories.activities import DEFAULT_START, make_activity, make_comment, make_kudos
from tests._factories.users import make_user


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def activity(db, owner):
    return make_activity(db, owner.id)


@pytest.fixture
def giver(db):
    return make_user(db)


class TestKudos:
    def test_a_kudos_keeps_who_gave_it_to_which_activity_and_the_owner(self, db, owner, activity, giver):
        kudos = make_kudos(db, activity, giver.id)

        row = db.get(social_models.ActivityKudos, kudos.id)
        assert (row.activity_id, row.activity_owner_id, row.user_id) == (activity.id, owner.id, giver.id)
        assert kudos.created_at.tzinfo is not None

    def test_a_second_kudos_from_the_same_user_is_a_conflict_and_the_session_stays_usable(self, db, activity, giver):
        make_kudos(db, activity, giver.id)

        with pytest.raises(core_exceptions.ConflictError, match="Kudos already given"):
            social_crud.create_kudos(activity.id, activity.user_id, giver.id, db)

        assert social_crud.count_for_activities([activity.id], db) == ({activity.id: 1}, {})

    def test_the_owner_cannot_give_kudos_to_their_own_activity(self, db, owner, activity):
        with pytest.raises(IntegrityError, match="ck_activity_kudos_not_owner"):
            social_crud.create_kudos(activity.id, owner.id, owner.id, db)

    def test_a_kudos_is_read_only_through_its_own_activity(self, db, activity, owner, giver):
        kudos = make_kudos(db, activity, giver.id)
        other = make_activity(db, owner.id)

        assert social_crud.get_kudos(activity.id, kudos.id, db) == kudos
        assert social_crud.get_kudos(other.id, kudos.id, db) is None

    def test_only_the_giver_can_delete_a_kudos(self, db, activity, giver, owner):
        kudos = make_kudos(db, activity, giver.id)

        assert social_crud.delete_kudos(activity.id, kudos.id, owner.id, db) is None
        assert social_crud.get_kudos(activity.id, kudos.id, db) is not None
        assert social_crud.delete_kudos(activity.id, kudos.id, giver.id, db) == kudos
        assert social_crud.get_kudos(activity.id, kudos.id, db) is None

    def test_the_giver_can_give_kudos_again_after_taking_it_back(self, db, activity, giver):
        kudos = make_kudos(db, activity, giver.id)
        social_crud.delete_kudos(activity.id, kudos.id, giver.id, db)

        assert make_kudos(db, activity, giver.id).id != kudos.id

    def test_kudos_list_newest_first_and_a_cursor_walks_them_without_a_repeat(self, db, activity):
        kudos = [
            make_kudos(db, activity, make_user(db).id, created_at=DEFAULT_START + timedelta(minutes=minute))
            for minute in (0, 5, 5, 10, 15)
        ]

        walked = []
        after = None
        while page := social_crud.list_kudos_after(activity.id, after, 2, db):
            walked += page
            after = (page[-1].created_at, page[-1].id)

        assert [item.id for item in walked] == [
            item.id for item in sorted(kudos, key=lambda item: (item.created_at, item.id), reverse=True)
        ]
        assert [item.created_at for item in walked] == sorted((item.created_at for item in kudos), reverse=True)

    def test_kudos_list_only_those_of_the_activity(self, db, owner, activity, giver):
        make_kudos(db, activity, giver.id)
        make_kudos(db, make_activity(db, owner.id), giver.id)

        assert len(social_crud.list_kudos_after(activity.id, None, 10, db)) == 1

    def test_the_kudos_a_viewer_gave_are_found_by_activity(self, db, owner, activity, giver):
        other = make_activity(db, owner.id)
        untouched = make_activity(db, owner.id)
        mine = make_kudos(db, activity, giver.id)
        make_kudos(db, activity, make_user(db).id)
        mine_other = make_kudos(db, other, giver.id)

        found = social_crud.viewer_kudos_for_activities([activity.id, other.id, untouched.id], giver.id, db)

        assert found == {activity.id: mine.id, other.id: mine_other.id}

    def test_kudos_exist_until_they_are_deleted(self, db, activity, giver):
        kudos = make_kudos(db, activity, giver.id)

        assert social_crud.kudos_exists(kudos.id, db) is True
        social_crud.delete_kudos(activity.id, kudos.id, giver.id, db)
        assert social_crud.kudos_exists(kudos.id, db) is False
        assert social_crud.kudos_exists(uuid.uuid4(), db) is False


class TestComments:
    def test_a_comment_keeps_its_body_author_and_the_owner(self, db, owner, activity, giver):
        comment = make_comment(db, activity, giver.id, "  Well run \n")

        assert (comment.activity_id, comment.activity_owner_id, comment.user_id) == (activity.id, owner.id, giver.id)
        assert comment.body == "  Well run \n"
        assert social_crud.get_comment(activity.id, comment.id, db) == comment

    def test_one_user_may_comment_many_times(self, db, activity, giver):
        make_comment(db, activity, giver.id)
        make_comment(db, activity, giver.id)

        assert social_crud.count_user_comments(activity.id, giver.id, db) == 2

    def test_a_comment_is_read_only_through_its_own_activity(self, db, owner, activity, giver):
        comment = make_comment(db, activity, giver.id)
        other = make_activity(db, owner.id)

        assert social_crud.get_comment(other.id, comment.id, db) is None
        assert social_crud.delete_comment(other.id, comment.id, db) is None
        assert social_crud.get_comment(activity.id, comment.id, db) is not None

    def test_a_comment_is_deleted_whoever_asks(self, db, activity, giver):
        comment = make_comment(db, activity, giver.id)

        assert social_crud.delete_comment(activity.id, comment.id, db) == comment
        assert social_crud.get_comment(activity.id, comment.id, db) is None
        assert social_crud.delete_comment(activity.id, comment.id, db) is None

    def test_comments_list_newest_first_and_a_cursor_walks_them_without_a_repeat(self, db, activity, giver):
        comments = [
            make_comment(db, activity, giver.id, str(minute), created_at=DEFAULT_START + timedelta(minutes=minute))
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

    def test_comments_exist_until_they_are_deleted(self, db, activity, giver):
        comment = make_comment(db, activity, giver.id)

        assert social_crud.comment_exists(comment.id, db) is True
        social_crud.delete_comment(activity.id, comment.id, db)
        assert social_crud.comment_exists(comment.id, db) is False

    def test_a_user_comment_count_ignores_other_users_and_activities(self, db, owner, activity, giver):
        make_comment(db, activity, giver.id)
        make_comment(db, activity, make_user(db).id)
        make_comment(db, make_activity(db, owner.id), giver.id)

        assert social_crud.count_user_comments(activity.id, giver.id, db) == 1


class TestCounts:
    def test_kudos_and_comments_are_counted_per_activity_and_an_empty_one_has_no_entry(self, db, owner, activity):
        busy, quiet = make_activity(db, owner.id), make_activity(db, owner.id)
        for _ in range(2):
            make_kudos(db, activity, make_user(db).id)
        make_kudos(db, busy, make_user(db).id)
        make_comment(db, busy, make_user(db).id)
        make_comment(db, busy, make_user(db).id)

        kudos, comments = social_crud.count_for_activities([activity.id, busy.id, quiet.id], db)

        assert kudos == {activity.id: 2, busy.id: 1}
        assert comments == {busy.id: 2}

    def test_no_activities_count_nothing(self, db):
        assert social_crud.count_for_activities([], db) == ({}, {})


class TestDeleteBetween:
    def test_the_interactions_in_both_directions_go_and_third_parties_stay(self, db):
        alice, bob, carol = make_user(db), make_user(db), make_user(db)
        alice_run, bob_run = make_activity(db, alice.id), make_activity(db, bob.id)
        make_kudos(db, alice_run, bob.id)
        make_comment(db, alice_run, bob.id)
        make_kudos(db, bob_run, alice.id)
        make_comment(db, bob_run, alice.id)
        kept_kudos = [make_kudos(db, alice_run, carol.id), make_kudos(db, bob_run, carol.id)]
        kept_comments = [make_comment(db, alice_run, carol.id), make_comment(db, bob_run, carol.id)]

        social_crud.delete_between(alice.id, bob.id, db)

        assert set(db.scalars(select(social_models.ActivityKudos.id))) == {kudos.id for kudos in kept_kudos}
        assert set(db.scalars(select(social_models.ActivityComment.id))) == {comment.id for comment in kept_comments}

    def test_a_user_own_comment_on_their_own_activity_is_not_between_two_users(self, db):
        alice, bob = make_user(db), make_user(db)
        own = make_comment(db, make_activity(db, alice.id), alice.id)

        social_crud.delete_between(alice.id, bob.id, db)

        assert social_crud.comment_exists(own.id, db) is True


class TestCascades:
    def test_deleting_an_activity_removes_its_kudos_and_comments(self, db, owner, activity, giver):
        kudos, comment = make_kudos(db, activity, giver.id), make_comment(db, activity, giver.id)

        activity_crud.delete_activity(activity.id, owner.id, db, if_match="*")

        assert social_crud.kudos_exists(kudos.id, db) is False
        assert social_crud.comment_exists(comment.id, db) is False

    def test_deleting_the_giver_removes_what_they_gave(self, db, activity, giver):
        other = make_user(db)
        kudos, comment = make_kudos(db, activity, giver.id), make_comment(db, activity, giver.id)
        kept = make_kudos(db, activity, other.id)

        users_crud.delete_user(giver.id, db)

        assert social_crud.kudos_exists(kudos.id, db) is False
        assert social_crud.comment_exists(comment.id, db) is False
        assert social_crud.kudos_exists(kept.id, db) is True

    def test_deleting_the_owner_removes_everything_on_their_activities(self, db, owner, activity, giver):
        kudos, comment = make_kudos(db, activity, giver.id), make_comment(db, activity, giver.id)

        users_crud.delete_user(owner.id, db)

        assert social_crud.kudos_exists(kudos.id, db) is False
        assert social_crud.comment_exists(comment.id, db) is False
