"""The activity-social surface answers existence and removes the interactions between two users."""

import uuid

import modules.activities.activity_social.integration_service as social_integration
from tests._factories.activities import make_activity, make_comment, make_like
from tests._factories.followers import make_follow
from tests._factories.users import make_user
from tests.performance import _support as support


def test_a_like_names_its_activity_and_a_missing_one_names_none(db):
    owner, liker = make_user(db), make_user(db)
    activity = make_activity(db, owner.id)
    like = make_like(db, activity, liker.id)

    assert social_integration.lock_like_activity_id(like.id, db) == activity.id
    assert social_integration.lock_like_activity_id(uuid.uuid4(), db) is None


def test_a_comment_names_its_activity_and_a_missing_one_names_none(db):
    owner, author = make_user(db), make_user(db)
    activity = make_activity(db, owner.id)
    comment = make_comment(db, activity, author.id)

    assert social_integration.lock_comment_activity_id(comment.id, db) == activity.id
    assert social_integration.lock_comment_activity_id(uuid.uuid4(), db) is None


def test_the_interactions_between_two_users_are_removed_in_both_directions(db):
    alice, bob, carol = make_user(db), make_user(db), make_user(db)
    alice_run, bob_run = make_activity(db, alice.id), make_activity(db, bob.id)
    gone = [make_like(db, alice_run, bob.id).id, make_like(db, bob_run, alice.id).id]
    gone_comments = [make_comment(db, alice_run, bob.id).id, make_comment(db, bob_run, alice.id).id]
    kept = make_like(db, alice_run, carol.id)
    kept_comment = make_comment(db, bob_run, carol.id)

    social_integration.delete_interactions_between(alice.id, bob.id, db)

    assert not any(social_integration.lock_like_activity_id(like_id, db) for like_id in gone)
    assert not any(social_integration.lock_comment_activity_id(comment_id, db) for comment_id in gone_comments)
    assert social_integration.lock_like_activity_id(kept.id, db) is not None
    assert social_integration.lock_comment_activity_id(kept_comment.id, db) is not None


def test_a_summary_has_an_entry_for_every_activity_with_the_counts_and_the_viewers_own_like(db):
    owner, viewer, other = make_user(db), make_user(db), make_user(db)
    reacted, quiet = make_activity(db, owner.id), make_activity(db, owner.id)
    mine = make_like(db, reacted, viewer.id)
    make_like(db, reacted, other.id)
    make_comment(db, reacted, other.id)

    summaries = social_integration.social_for_activities([reacted, quiet], viewer.id, db)

    assert set(summaries) == {reacted.id, quiet.id}
    assert summaries[reacted.id].model_dump() == {
        "like_count": 2,
        "comment_count": 1,
        "viewer_like_id": mine.id,
        "is_like_list_visible": False,
    }
    assert summaries[quiet.id].model_dump() == {
        "like_count": 0,
        "comment_count": 0,
        "viewer_like_id": None,
        "is_like_list_visible": False,
    }


def test_only_the_owner_and_the_owners_accepted_followers_may_list_the_likers(db):
    owner, follower, pending, stranger = make_user(db), make_user(db), make_user(db), make_user(db)
    make_follow(db, follower.id, owner.id, accepted=True)
    make_follow(db, pending.id, owner.id, accepted=False)
    activity = make_activity(db, owner.id)

    visible = {
        name: social_integration.social_for_activities([activity], user.id, db)[activity.id].is_like_list_visible
        for name, user in {"owner": owner, "follower": follower, "pending": pending, "stranger": stranger}.items()
    }

    assert visible == {"owner": True, "follower": True, "pending": False, "stranger": False}


def test_no_activities_are_summarised_without_a_query(db):
    viewer = make_user(db)

    with support.captured_statements() as seen:
        summaries = social_integration.social_for_activities([], viewer.id, db)

    assert summaries == {}
    assert list(seen) == []


def test_the_summary_takes_the_same_number_of_statements_for_one_activity_as_for_many(db):
    owner, viewer = make_user(db), make_user(db)
    make_follow(db, viewer.id, owner.id, accepted=True)
    activities = [make_activity(db, owner.id) for _ in range(6)]
    for activity in activities:
        make_like(db, activity, viewer.id)

    # The session remembers the viewer's followees after the first lookup, so the first call is not compared.
    social_integration.social_for_activities(activities[:1], viewer.id, db)

    with support.captured_statements() as one:
        social_integration.social_for_activities(activities[:1], viewer.id, db)
    with support.captured_statements() as many:
        social_integration.social_for_activities(activities, viewer.id, db)

    assert len(many) == len(one)
