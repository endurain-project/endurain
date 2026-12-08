"""The activity-social surface answers existence and removes the interactions between two users."""

import uuid

import modules.activities.activity_social.integration_service as social_integration
from tests._factories.activities import make_activity, make_comment, make_kudos
from tests._factories.users import make_user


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
