"""Likes and comments written by several sessions at once, on PostgreSQL: the comment cap, blocks, deletes and regroups.

One write is held right after a step while another session acts, so each test shows what the locks keep apart, which
one shared transaction never can.
"""

import pytest
from sqlalchemy import select

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.service as activity_service
import modules.activities.activity_social.audit_actions as social_audit_actions
import modules.activities.activity_social.constants as social_constants
import modules.activities.activity_social.crud as social_crud
import modules.activities.activity_social.models as social_models
import modules.activities.activity_social.service as social_service
import modules.activities.contributor_registry as activities_contributor_registry
import modules.followers.crud as followers_crud
import modules.followers.service as followers_service
from tests._factories.activities import make_comment, make_parsed_activity
from tests._factories.users import audit_rows_of
from tests._helpers.concurrency import run_while_held

_PUBLIC = activity_constants.ActivityVisibility.PUBLIC


def _rows_by(committed_sessions, model, activity_id, user_id) -> list:
    with committed_sessions() as db:
        return list(db.scalars(select(model.id).where(model.activity_id == activity_id, model.user_id == user_id)))


class TestTheCommentCap:
    def test_concurrent_comments_by_the_owner_cannot_exceed_it(
        self, committed_sessions, monkeypatch, people, make_owned_activity
    ):
        monkeypatch.setattr(social_constants, "MAX_COMMENTS_PER_USER_PER_ACTIVITY", 1)
        activity = make_owned_activity()

        def comment(db):
            return social_service.post_comment(activity.id, people.owner.id, "Felt strong", db)

        first, second = run_while_held(committed_sessions, monkeypatch, social_crud, "create_comment", comment, comment)

        assert first.error is None
        assert isinstance(second.error, core_exceptions.ConflictError)
        assert len(_rows_by(committed_sessions, social_models.ActivityComment, activity.id, people.owner.id)) == 1


class TestBlocksRacingInteractions:
    """A block and a like or comment between the same two users take turns, so none survives next to a block."""

    def test_the_commenter_blocking_the_owner_during_their_comment_leaves_no_comment(
        self, committed_sessions, monkeypatch, people, make_owned_activity
    ):
        activity = make_owned_activity(_PUBLIC)

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            social_crud,
            "create_comment",
            lambda db: social_service.post_comment(activity.id, people.stranger.id, "Nice run", db),
            lambda db: followers_service.block_user(people.stranger.id, people.owner.id, db),
        )

        assert (first.error, second.error) == (None, None)
        assert _rows_by(committed_sessions, social_models.ActivityComment, activity.id, people.stranger.id) == []
        with committed_sessions() as db:
            assert followers_crud.is_blocked(people.stranger.id, people.owner.id, db)

    def test_the_owner_blocking_a_liker_during_their_like_leaves_no_like(
        self, committed_sessions, monkeypatch, people, make_owned_activity
    ):
        activity = make_owned_activity(_PUBLIC)

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            social_crud,
            "create_like",
            lambda db: social_service.add_like(activity.id, people.stranger.id, db),
            lambda db: followers_service.block_user(people.owner.id, people.stranger.id, db),
        )

        assert (first.error, second.error) == (None, None)
        assert _rows_by(committed_sessions, social_models.ActivityLike, activity.id, people.stranger.id) == []
        with committed_sessions() as db:
            assert followers_crud.is_blocked(people.owner.id, people.stranger.id, db)


class TestConcurrentCommentDeletes:
    def test_two_owner_deletes_of_one_comment_delete_and_audit_it_once(
        self, committed_sessions, monkeypatch, people, make_owned_activity
    ):
        activity = make_owned_activity(_PUBLIC)
        with committed_sessions() as db:
            comment = make_comment(db, activity, people.stranger.id)
            db.commit()

        def delete(db):
            return social_service.delete_comment(activity.id, comment.id, people.owner.id, db)

        first, second = run_while_held(committed_sessions, monkeypatch, social_crud, "delete_comment", delete, delete)

        assert first.error is None
        assert isinstance(second.error, core_exceptions.NotFoundError)
        with committed_sessions() as db:
            audited = [row.target_id for row in audit_rows_of(db, social_audit_actions.COMMENT_MODERATE.id)]
        assert audited == [str(comment.id)]


def _regroup(owner_id, leg_ids):
    """Return work that groups the activities into a new multisport activity and commits it."""

    def regroup(db):
        parent = activity_service.regroup_legs(
            make_parsed_activity(owner_id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
            leg_ids,
            db,
        )
        db.commit()
        return parent

    return regroup


def _like(activity_id, user_id):
    return lambda db: social_service.add_like(activity_id, user_id, db)


def _comment(activity_id, user_id):
    return lambda db: social_service.post_comment(activity_id, user_id, "Nice run", db)


class TestRegroupsRacingInteractions:
    """A regroup and a like or comment on one of its activities take turns, so none is left on a leg."""

    @pytest.mark.parametrize(
        ("write", "model"), [(_like, social_models.ActivityLike), (_comment, social_models.ActivityComment)]
    )
    def test_a_write_on_an_activity_that_is_becoming_a_leg_is_refused(
        self, committed_sessions, monkeypatch, people, make_owned_activity, write, model
    ):
        legs = [make_owned_activity(_PUBLIC), make_owned_activity(_PUBLIC)]

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            activities_contributor_registry,
            "stage_absorbed",
            _regroup(people.owner.id, [leg.id for leg in legs]),
            write(legs[0].id, people.stranger.id),
        )

        assert first.error is None
        assert isinstance(second.error, core_exceptions.NotFoundError)
        assert _rows_by(committed_sessions, model, legs[0].id, people.stranger.id) == []
        assert _rows_by(committed_sessions, model, first.result.id, people.stranger.id) == []

    @pytest.mark.parametrize(
        ("write", "model", "crud_step"),
        [
            (_like, social_models.ActivityLike, "create_like"),
            (_comment, social_models.ActivityComment, "create_comment"),
        ],
    )
    def test_a_write_that_committed_while_the_regroup_waited_moves_to_the_multisport_activity(
        self, committed_sessions, monkeypatch, people, make_owned_activity, write, model, crud_step
    ):
        legs = [make_owned_activity(_PUBLIC), make_owned_activity(_PUBLIC)]

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            social_crud,
            crud_step,
            write(legs[0].id, people.stranger.id),
            _regroup(people.owner.id, [leg.id for leg in legs]),
        )

        assert (first.error, second.error) == (None, None)
        assert _rows_by(committed_sessions, model, legs[0].id, people.stranger.id) == []
        assert _rows_by(committed_sessions, model, second.result.id, people.stranger.id) == [first.result.id]
