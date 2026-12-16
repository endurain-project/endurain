"""Likes and comments on an activity merged into another of its effort move to the activity that stays."""

from datetime import timedelta

import pytest
from sqlalchemy import select

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.ingestion_service as ingestion_service
import modules.activities.activity_social.crud as social_crud
import modules.activities.activity_social.models as social_models
import modules.activities.activity_social.service as social_service
import modules.activities.contributor_registry as activities_contributor_registry
from tests._factories.activities import (
    DEFAULT_START,
    make_activity_at,
    make_comment,
    make_like,
    set_activity_created_at,
)
from tests._factories.users import make_user
from tests._helpers.concurrency import run_while_held

_PUBLIC = activity_constants.ActivityVisibility.PUBLIC


def _garmin(external_id: str) -> activity_contracts.NewSource:
    return activity_contracts.NewSource(
        "garmin", external_id, None, DEFAULT_START, activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE, "garmin_sync"
    )


def _stage_pair(db, owner_id):
    """Stage two public activities of one effort; the first stored is the one a merge keeps."""
    kept = make_activity_at(db, owner_id, DEFAULT_START, source=_garmin("1"), visibility=_PUBLIC)
    set_activity_created_at(db, kept.id, DEFAULT_START - timedelta(days=1))
    merged = make_activity_at(db, owner_id, DEFAULT_START, source=_garmin("2"), visibility=_PUBLIC)
    return kept, merged


def _merge(owner_id):
    """Return work that merges the owner's pair of one effort and commits it."""

    def merge(db):
        [plan] = ingestion_service.plan_merges(owner_id, db)
        assert ingestion_service.merge(plan, owner_id, db, source="test")
        db.commit()
        return plan

    return merge


def _rows(db, model, activity_id):
    return list(db.scalars(select(model).where(model.activity_id == activity_id).order_by(model.created_at)))


class TestMergingAnActivityIntoAnother:
    def test_its_comments_move_to_the_kept_activity_with_their_ids_and_times(self, db):
        owner, alice, bob = make_user(db, timezone="UTC"), make_user(db), make_user(db)
        kept, merged = _stage_pair(db, owner.id)
        on_kept = make_comment(db, kept, alice.id, "On kept", created_at=DEFAULT_START + timedelta(hours=2))
        on_merged = make_comment(db, merged, bob.id, "On merged", created_at=DEFAULT_START + timedelta(hours=3))

        _merge(owner.id)(db)

        moved = _rows(db, social_models.ActivityComment, kept.id)
        assert [(row.id, row.created_at, row.user_id) for row in moved] == [
            (comment.id, comment.created_at, comment.user_id) for comment in (on_kept, on_merged)
        ]
        assert {row.activity_owner_id for row in moved} == {owner.id}

    def test_a_person_who_liked_both_keeps_their_earliest_like(self, db):
        owner, alice, bob = make_user(db, timezone="UTC"), make_user(db), make_user(db)
        kept, merged = _stage_pair(db, owner.id)
        make_like(db, kept, alice.id, created_at=DEFAULT_START + timedelta(hours=3))
        earliest = make_like(db, merged, alice.id, created_at=DEFAULT_START + timedelta(hours=2))
        only = make_like(db, merged, bob.id, created_at=DEFAULT_START + timedelta(hours=4))

        _merge(owner.id)(db)

        moved = _rows(db, social_models.ActivityLike, kept.id)
        assert [(row.id, row.user_id) for row in moved] == [(earliest.id, alice.id), (only.id, bob.id)]

    def test_the_kept_activitys_summary_counts_them(self, db):
        owner, alice = make_user(db, timezone="UTC"), make_user(db)
        kept, merged = _stage_pair(db, owner.id)
        make_like(db, merged, alice.id)
        make_comment(db, merged, alice.id)

        _merge(owner.id)(db)

        [summary] = activities_contributor_registry.resolve_social([kept], owner.id, db).values()
        assert (summary.like_count, summary.comment_count) == (1, 1)


class TestMergesRacingInteractions:
    """A merge and a like or comment on the activity it deletes take turns, so none is lost with it."""

    @pytest.fixture
    def pair(self, committed_sessions, people):
        with committed_sessions() as db:
            kept, merged = _stage_pair(db, people.owner.id)
            db.commit()
        return kept, merged

    @staticmethod
    def _like(activity_id, user_id):
        return lambda db: social_service.add_like(activity_id, user_id, db)

    @staticmethod
    def _comment(activity_id, user_id):
        return lambda db: social_service.post_comment(activity_id, user_id, "Nice run", db)

    @staticmethod
    def _rows_of(committed_sessions, model, user_id):
        with committed_sessions() as db:
            return list(db.scalars(select(model.activity_id).where(model.user_id == user_id)))

    @pytest.mark.parametrize(
        ("write", "model"), [(_like, social_models.ActivityLike), (_comment, social_models.ActivityComment)]
    )
    def test_a_write_on_the_activity_being_merged_is_refused(
        self, committed_sessions, monkeypatch, people, pair, write, model
    ):
        _kept, merged = pair

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            activities_contributor_registry,
            "stage_absorbed",
            _merge(people.owner.id),
            write(merged.id, people.stranger.id),
        )

        assert first.error is None
        assert isinstance(second.error, core_exceptions.NotFoundError)
        assert self._rows_of(committed_sessions, model, people.stranger.id) == []

    @pytest.mark.parametrize(
        ("write", "model", "crud_step"),
        [
            (_like, social_models.ActivityLike, "create_like"),
            (_comment, social_models.ActivityComment, "create_comment"),
        ],
    )
    def test_a_write_that_committed_while_the_merge_waited_moves_to_the_kept_activity(
        self, committed_sessions, monkeypatch, people, pair, write, model, crud_step
    ):
        kept, merged = pair

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            social_crud,
            crud_step,
            write(merged.id, people.stranger.id),
            _merge(people.owner.id),
        )

        assert (first.error, second.error) == (None, None)
        assert self._rows_of(committed_sessions, model, people.stranger.id) == [kept.id]
