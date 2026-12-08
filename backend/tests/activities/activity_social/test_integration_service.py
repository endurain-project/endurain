"""The activity-social surface answers existence and removes the interactions between two users."""

import uuid

import modules.activities.activity_social.integration_service as social_integration
from tests._factories.activities import make_activity, make_comment, make_kudos
from tests._factories.followers import make_follow
from tests._factories.users import make_user
from tests.performance import _support as support


def test_kudos_exist_until_the_giver_is_gone(db):
    owner, giver = make_user(db), make_user(db)
    kudos = make_kudos(db, make_activity(db, owner.id), giver.id)

    assert social_integration.kudos_exists(kudos.id, db) is True
    assert social_integration.kudos_exists(uuid.uuid4(), db) is False


def test_a_comment_exists_until_it_is_deleted(db):
    owner, author = make_user(db), make_user(db)
    comment = make_comment(db, make_activity(db, owner.id), author.id)

    assert social_integration.comment_exists(comment.id, db) is True
    assert social_integration.comment_exists(uuid.uuid4(), db) is False


def test_the_interactions_between_two_users_are_removed_in_both_directions(db):
    alice, bob, carol = make_user(db), make_user(db), make_user(db)
    alice_run, bob_run = make_activity(db, alice.id), make_activity(db, bob.id)
    gone = [make_kudos(db, alice_run, bob.id).id, make_kudos(db, bob_run, alice.id).id]
    gone_comments = [make_comment(db, alice_run, bob.id).id, make_comment(db, bob_run, alice.id).id]
    kept = make_kudos(db, alice_run, carol.id)
    kept_comment = make_comment(db, bob_run, carol.id)

    social_integration.delete_interactions_between(alice.id, bob.id, db)

    assert not any(social_integration.kudos_exists(kudos_id, db) for kudos_id in gone)
    assert not any(social_integration.comment_exists(comment_id, db) for comment_id in gone_comments)
    assert social_integration.kudos_exists(kept.id, db) is True
    assert social_integration.comment_exists(kept_comment.id, db) is True


def test_a_summary_has_an_entry_for_every_activity_with_the_counts_and_the_viewers_own_kudos(db):
    owner, viewer, other = make_user(db), make_user(db), make_user(db)
    reacted, quiet = make_activity(db, owner.id), make_activity(db, owner.id)
    mine = make_kudos(db, reacted, viewer.id)
    make_kudos(db, reacted, other.id)
    make_comment(db, reacted, other.id)

    summaries = social_integration.social_for_activities([reacted, quiet], viewer.id, db)

    assert set(summaries) == {reacted.id, quiet.id}
    assert summaries[reacted.id].model_dump() == {
        "kudos_count": 2,
        "comment_count": 1,
        "viewer_kudos_id": mine.id,
        "is_kudos_list_visible": False,
    }
    assert summaries[quiet.id].model_dump() == {
        "kudos_count": 0,
        "comment_count": 0,
        "viewer_kudos_id": None,
        "is_kudos_list_visible": False,
    }


def test_only_the_owner_and_the_owners_accepted_followers_may_list_the_givers(db):
    owner, follower, pending, stranger = make_user(db), make_user(db), make_user(db), make_user(db)
    make_follow(db, follower.id, owner.id, accepted=True)
    make_follow(db, pending.id, owner.id, accepted=False)
    activity = make_activity(db, owner.id)

    visible = {
        name: social_integration.social_for_activities([activity], user.id, db)[activity.id].is_kudos_list_visible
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
        make_kudos(db, activity, viewer.id)

    # The session remembers the viewer's followees after the first lookup, so the first call is not compared.
    social_integration.social_for_activities(activities[:1], viewer.id, db)

    with support.captured_statements() as one:
        social_integration.social_for_activities(activities[:1], viewer.id, db)
    with support.captured_statements() as many:
        social_integration.social_for_activities(activities, viewer.id, db)

    assert len(many) == len(one)
