"""An administrator listing and deleting the comments one user wrote."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

import core.config as core_config
import modules.activities.activity_social.models as social_models
from tests._factories.activities import DEFAULT_START, make_activity, make_comment
from tests._factories.users import PASSWORD, audit_rows_of, make_admin

_REMOVE = "activities.comment.admin_remove"
STEP_UP = {"current_password": PASSWORD}


def _url(user_id: uuid.UUID) -> str:
    return f"{core_config.ROOT_PATH}/users/{user_id}/activity-comments"


def _delete_url(user_id: uuid.UUID, comment_id: uuid.UUID) -> str:
    return f"{_url(user_id)}/{comment_id}/delete"


@pytest.fixture
def admin(committed_sessions, sign_in):
    with committed_sessions() as db:
        created = make_admin(db)
        db.commit()
    return sign_in(created)


@pytest.fixture
def written(committed_sessions, people, make_owned_activity):
    """Three comments by the stranger, newest last, on the owner's activity and on one of the follower's, and one by
    the follower."""
    owner_activity = make_owned_activity()
    with committed_sessions() as db:
        follower_activity = make_activity(db, people.follower.id)
        first = make_comment(db, owner_activity, people.stranger.id, "first", created_at=DEFAULT_START)
        second = make_comment(
            db, follower_activity, people.stranger.id, "second", created_at=DEFAULT_START + timedelta(minutes=1)
        )
        third = make_comment(
            db, owner_activity, people.stranger.id, "third", created_at=DEFAULT_START + timedelta(minutes=2)
        )
        others = make_comment(db, owner_activity, people.follower.id, "not the strangers")
        db.commit()
    return {"mine": [first, second, third], "others": others, "activities": (owner_activity, follower_activity)}


def _stored(committed_sessions) -> set[uuid.UUID]:
    with committed_sessions() as db:
        return set(db.scalars(select(social_models.ActivityComment.id)))


class TestList:
    def test_the_administrator_reads_every_comment_the_user_wrote_newest_first(self, admin, people, written):
        response = admin.client.get(_url(people.stranger.id))

        assert response.status_code == 200
        body = response.json()
        assert [item["body"] for item in body["items"]] == ["third", "second", "first"]
        assert [item["activity_id"] for item in body["items"]] == [
            str(written["activities"][0].id),
            str(written["activities"][1].id),
            str(written["activities"][0].id),
        ]
        assert set(body["items"][0]) == {"id", "activity_id", "user_id", "body", "created_at"}
        assert {item["user_id"] for item in body["items"]} == {str(people.stranger.id)}
        assert body["next_cursor"] is None

    def test_the_list_pages_by_cursor(self, admin, people, written):
        first = admin.client.get(_url(people.stranger.id), params={"num_records": 2}).json()
        second = admin.client.get(
            _url(people.stranger.id), params={"num_records": 2, "cursor": first["next_cursor"]}
        ).json()

        assert [item["body"] for item in first["items"]] == ["third", "second"]
        assert first["next_cursor"] is not None
        assert [item["body"] for item in second["items"]] == ["first"]
        assert second["next_cursor"] is None

    def test_a_user_without_comments_has_an_empty_page(self, admin, people, written):
        assert admin.client.get(_url(people.blocked.id)).json()["items"] == []

    def test_a_regular_user_is_refused_by_the_scope(self, sign_in, people, written):
        response = sign_in(people.stranger).client.get(_url(people.stranger.id))

        assert response.status_code == 403


class TestDelete:
    def test_the_administrator_deletes_one_comment_of_the_user_and_it_is_audited_once_without_its_body(
        self, admin, people, written, committed_sessions
    ):
        target = written["mine"][0]

        response = admin.client.post(_delete_url(people.stranger.id, target.id), json={"step_up": STEP_UP})

        assert response.status_code == 204
        assert _stored(committed_sessions) == {comment.id for comment in written["mine"][1:]} | {written["others"].id}
        with committed_sessions() as db:
            [row] = audit_rows_of(db, _REMOVE)
        assert (row.target_type, row.target_id, row.target_owner_id) == (
            "activity_comment",
            str(target.id),
            str(people.stranger.id),
        )
        assert row.details == {"activity_id": str(target.activity_id)}
        assert "first" not in str(row.details)

    def test_a_wrong_password_is_a_403_that_deletes_and_audits_nothing(
        self, admin, people, written, committed_sessions
    ):
        before = _stored(committed_sessions)

        response = admin.client.post(
            _delete_url(people.stranger.id, written["mine"][0].id), json={"step_up": {"current_password": "not-mine"}}
        )

        assert response.status_code == 403
        assert response.json()["type"] == "urn:endurain:error:step-up-failed"
        assert _stored(committed_sessions) == before
        with committed_sessions() as db:
            assert audit_rows_of(db, _REMOVE) == []

    def test_a_body_without_a_step_up_is_a_422_that_deletes_nothing(self, admin, people, written, committed_sessions):
        before = _stored(committed_sessions)

        response = admin.client.post(_delete_url(people.stranger.id, written["mine"][0].id), json={})

        assert response.status_code == 422
        assert _stored(committed_sessions) == before

    def test_the_comment_has_no_delete_verb_that_skips_the_step_up(self, admin, people, written, committed_sessions):
        before = _stored(committed_sessions)

        response = admin.client.delete(f"{_url(people.stranger.id)}/{written['mine'][0].id}")

        assert response.status_code in {404, 405}
        assert _stored(committed_sessions) == before

    def test_another_users_comment_is_not_found_and_stays(self, admin, people, written, committed_sessions):
        before = _stored(committed_sessions)

        response = admin.client.post(_delete_url(people.stranger.id, written["others"].id), json={"step_up": STEP_UP})

        assert response.status_code == 404
        assert _stored(committed_sessions) == before
        with committed_sessions() as db:
            assert audit_rows_of(db, _REMOVE) == []

    def test_an_unknown_comment_is_not_found(self, admin, people, written, committed_sessions):
        response = admin.client.post(_delete_url(people.stranger.id, uuid.uuid4()), json={"step_up": STEP_UP})

        assert response.status_code == 404
        with committed_sessions() as db:
            assert audit_rows_of(db, _REMOVE) == []

    def test_a_regular_user_is_refused_by_the_scope_even_for_their_own_comment(
        self, sign_in, people, written, committed_sessions
    ):
        before = _stored(committed_sessions)

        response = sign_in(people.stranger).client.post(
            _delete_url(people.stranger.id, written["mine"][0].id), json={"step_up": STEP_UP}
        )

        assert response.status_code == 403
        assert _stored(committed_sessions) == before
