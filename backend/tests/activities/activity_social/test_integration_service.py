"""The activity-social surface answers existence and removes the interactions between two users."""

import uuid
from datetime import UTC, datetime, timedelta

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
        "recent_likers": [],
    }
    assert summaries[quiet.id].model_dump() == {
        "like_count": 0,
        "comment_count": 0,
        "viewer_like_id": None,
        "is_like_list_visible": False,
        "recent_likers": [],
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


def _liked_by(db, activity, count):
    """Stage ``count`` likes on the activity, one hour apart, the first oldest; return their users oldest first."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    users = [make_user(db) for _ in range(count)]
    for index, user in enumerate(users):
        make_like(db, activity, user.id, created_at=start + timedelta(hours=index))
    return users


def test_the_three_newest_likers_are_named_newest_first_to_whoever_may_list_them(db):
    owner = make_user(db)
    activity = make_activity(db, owner.id)
    users = _liked_by(db, activity, 5)

    summary = social_integration.social_for_activities([activity], owner.id, db)[activity.id]

    assert [liker.id for liker in summary.recent_likers] == [user.id for user in reversed(users[2:])]
    assert summary.like_count == 5
    assert summary.recent_likers[0].username == users[4].username


def test_nobody_else_is_shown_the_faces_of_the_likers(db):
    owner, follower, pending, stranger = make_user(db), make_user(db), make_user(db), make_user(db)
    make_follow(db, follower.id, owner.id, accepted=True)
    make_follow(db, pending.id, owner.id, accepted=False)
    activity = make_activity(db, owner.id)
    _liked_by(db, activity, 2)

    faces = {
        name: len(social_integration.social_for_activities([activity], user.id, db)[activity.id].recent_likers)
        for name, user in {"owner": owner, "follower": follower, "pending": pending, "stranger": stranger}.items()
    }

    assert faces == {"owner": 2, "follower": 2, "pending": 0, "stranger": 0}


def test_a_liker_whose_account_is_inactive_or_awaiting_approval_is_left_out_but_still_counted(db):
    owner, kept = make_user(db), make_user(db)
    gone, waiting = make_user(db, active=False), make_user(db, pending_admin_approval=True)
    activity = make_activity(db, owner.id)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for index, user in enumerate((kept, gone, waiting)):
        make_like(db, activity, user.id, created_at=start + timedelta(hours=index))

    summary = social_integration.social_for_activities([activity], owner.id, db)[activity.id]

    assert [liker.id for liker in summary.recent_likers] == [kept.id]
    assert summary.like_count == 3


def test_the_recent_likers_of_several_activities_do_not_mix_and_cost_the_same_statements_as_one(db):
    owner = make_user(db)
    activities = [make_activity(db, owner.id) for _ in range(4)]
    likers = {activity.id: _liked_by(db, activity, 4) for activity in activities}
    social_integration.social_for_activities(activities[:1], owner.id, db)

    with support.captured_statements() as one:
        social_integration.social_for_activities(activities[:1], owner.id, db)
    with support.captured_statements() as many:
        summaries = social_integration.social_for_activities(activities, owner.id, db)

    assert len(many) == len(one)
    for activity in activities:
        assert [liker.id for liker in summaries[activity.id].recent_likers] == [
            user.id for user in reversed(likers[activity.id][1:])
        ]


def test_an_activity_nobody_liked_has_no_recent_likers(db):
    owner = make_user(db)
    activity = make_activity(db, owner.id)

    assert social_integration.social_for_activities([activity], owner.id, db)[activity.id].recent_likers == []
