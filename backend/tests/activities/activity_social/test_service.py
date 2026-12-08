"""The kudos and comment rules the HTTP matrix cannot reach: paging past hidden authors, events and logs."""

import logging
import uuid
from datetime import timedelta

import jasil.runtime as jasil_runtime
import pytest
from jasil.events import Event

import core.event_metadata as core_event_metadata
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_social.crud as social_crud
import modules.activities.activity_social.events as social_events
import modules.activities.activity_social.service as social_service
import modules.users.users.models as users_models
from tests._factories.activities import DEFAULT_START, make_activity, make_comment, make_kudos
from tests._factories.followers import make_block
from tests._factories.users import make_user


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def activity(db, owner):
    return make_activity(db, owner.id, visibility=activity_constants.ActivityVisibility.PUBLIC)


@pytest.fixture
def published() -> list[Event]:
    """The kudos and comment events published during the test, in order."""
    events: list[Event] = []
    bus = jasil_runtime.get_active_platform().events
    for channel in (social_events.ACTIVITY_KUDOS_GIVEN, social_events.ACTIVITY_COMMENT_CREATED):
        bus.subscribe(channel, events.append)
    return events


def _deactivate(db, user_id: uuid.UUID) -> None:
    user = db.get(users_models.Users, user_id)
    user.active = False
    db.flush()


class TestEvents:
    def test_kudos_given_is_announced_to_the_owner_with_the_ids_only(self, db, owner, activity, published):
        giver = make_user(db)

        kudos = social_service.give_kudos(activity.id, giver.id, db)

        [event] = published
        assert event.event_type == social_events.ACTIVITY_KUDOS_GIVEN
        assert event.source == "api:give_activity_kudos"
        assert event.payload == {
            "kudos_id": str(kudos.id),
            "activity_id": str(activity.id),
            "activity_owner_id": str(owner.id),
            "user_id": str(giver.id),
        }
        assert event.metadata[core_event_metadata.META_USER_ID] == str(owner.id)
        assert event.metadata[core_event_metadata.META_ACTIVITY_ID] == str(activity.id)
        assert event.schema_version == social_events.ActivityKudosGivenPayload.SCHEMA_VERSION

    def test_a_comment_is_announced_without_its_text(self, db, owner, activity, published):
        author = make_user(db)

        comment = social_service.post_comment(activity.id, author.id, "a secret opinion", db)

        [event] = published
        assert event.event_type == social_events.ACTIVITY_COMMENT_CREATED
        assert event.source == "api:post_activity_comment"
        assert event.payload == {
            "comment_id": str(comment.id),
            "activity_id": str(activity.id),
            "activity_owner_id": str(owner.id),
            "user_id": str(author.id),
        }
        assert "secret" not in str(event.payload) + str(event.metadata)
        assert event.metadata[core_event_metadata.META_USER_ID] == str(owner.id)

    def test_a_refused_write_announces_nothing(self, db, owner, activity, published):
        make_block(db, owner.id, make_user(db).id)
        blocked = make_user(db)
        make_block(db, owner.id, blocked.id)

        with pytest.raises(core_exceptions.AccessConcealedError):
            social_service.give_kudos(activity.id, blocked.id, db)
        with pytest.raises(core_exceptions.PermissionDeniedError):
            social_service.give_kudos(activity.id, owner.id, db)

        assert published == []


class TestLogs:
    def test_a_write_is_logged_without_the_comment_text(self, db, activity, caplog):
        author = make_user(db)

        with caplog.at_level(logging.DEBUG):
            social_service.post_comment(activity.id, author.id, "never log this body", db)

        assert any(record.getMessage() == "Activity comment posted" for record in caplog.records)
        assert "never log this body" not in caplog.text

    def test_a_refusal_across_a_block_is_a_warning(self, db, owner, activity, caplog):
        blocked = make_user(db)
        make_block(db, owner.id, blocked.id)

        with caplog.at_level(logging.WARNING), pytest.raises(core_exceptions.AccessConcealedError):
            social_service.post_comment(activity.id, blocked.id, "x", db)

        assert [record.levelno for record in caplog.records if "block" in record.getMessage()] == [logging.WARNING]

    def test_a_refused_comment_delete_is_a_warning(self, db, activity, caplog):
        author, other = make_user(db), make_user(db)
        comment = make_comment(db, activity, author.id)

        with caplog.at_level(logging.WARNING), pytest.raises(core_exceptions.AccessConcealedError):
            social_service.delete_comment(activity.id, comment.id, other.id, db)

        assert [record.levelno for record in caplog.records if "comment" in record.getMessage()] == [logging.WARNING]


class TestPagingPastHiddenAuthors:
    @pytest.mark.parametrize("kind", ["kudos", "comments"])
    def test_a_page_of_only_hidden_authors_is_empty_and_still_names_the_next_page(self, db, owner, activity, kind):
        make = make_kudos if kind == "kudos" else make_comment
        listing = social_service.list_kudos if kind == "kudos" else social_service.list_comments
        gone, kept = make_user(db), make_user(db)
        old = make(db, activity, kept.id, created_at=DEFAULT_START)
        new = make(db, activity, gone.id, created_at=DEFAULT_START + timedelta(minutes=1))
        _deactivate(db, gone.id)

        first = listing(activity.id, owner.id, None, 1, db)
        second = listing(activity.id, owner.id, first.next_cursor, 1, db)

        assert (first.items, first.users) == ([], {})
        assert first.next_cursor is not None
        assert [item.id for item in second.items] == [old.id]
        assert second.next_cursor is None
        assert new.id not in [item.id for item in second.items]

    def test_the_last_page_has_no_cursor(self, db, owner, activity):
        make_kudos(db, activity, make_user(db).id)

        page = social_service.list_kudos(activity.id, owner.id, None, 1, db)

        assert (len(page.items), page.next_cursor) == (1, None)


class TestTheAuthorSeesTheirOwnWords:
    def test_an_inactive_authors_kudos_stays_readable_to_them_and_counted(self, db, owner, activity):
        author = make_user(db)
        kudos = make_kudos(db, activity, author.id)
        _deactivate(db, author.id)

        assert social_service.get_kudos(activity.id, kudos.id, author.id, db) == kudos
        assert social_crud.count_for_activities([activity.id], db) == ({activity.id: 1}, {})
        with pytest.raises(core_exceptions.NotFoundError):
            social_service.get_kudos(activity.id, kudos.id, owner.id, db)

    def test_an_inactive_authors_comment_stays_readable_and_listed_for_them(self, db, owner, activity):
        author = make_user(db)
        comment = make_comment(db, activity, author.id)
        _deactivate(db, author.id)

        own = social_service.get_comment(activity.id, comment.id, author.id, db)
        listed = social_service.list_comments(activity.id, author.id, None, 10, db)
        for_owner = social_service.list_comments(activity.id, owner.id, None, 10, db)

        assert own.id == comment.id
        assert [item.id for item in listed.items] == [comment.id]
        assert for_owner.items == []
        assert social_crud.count_for_activities([activity.id], db) == ({}, {activity.id: 1})
        with pytest.raises(core_exceptions.NotFoundError):
            social_service.get_comment(activity.id, comment.id, owner.id, db)


class TestRemovals:
    def test_taking_back_a_kudos_that_is_not_yours_is_not_found(self, db, activity):
        kudos = make_kudos(db, activity, make_user(db).id)

        with pytest.raises(core_exceptions.NotFoundError, match="Kudos not found"):
            social_service.remove_kudos(activity.id, kudos.id, make_user(db).id, db)

    def test_deleting_a_missing_comment_is_not_found(self, db, activity):
        with pytest.raises(core_exceptions.NotFoundError, match="Comment not found"):
            social_service.delete_comment(activity.id, uuid.uuid4(), make_user(db).id, db)
