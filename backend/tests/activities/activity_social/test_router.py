"""Likes and comments through the production application: who may read and write, and who is told what."""

import re
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, select, update

import core.config as core_config
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_social.constants as social_constants
import modules.activities.activity_social.models as social_models
import modules.auth.api_keys.constants as api_keys_constants
import modules.users.users.models as users_models
from tests._factories.activities import DEFAULT_START, make_comment, make_like, make_multisport
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.users import audit_rows_of, make_user

_VISIBILITY = activity_constants.ActivityVisibility
_KINDS = ["likes", "comments"]
_MODEL = {"likes": social_models.ActivityLike, "comments": social_models.ActivityComment}
_MODERATE = "activities.comment.moderate"
_COMMENT = {"body": "Well run"}


def _base(activity_id: uuid.UUID | str) -> str:
    return f"{core_config.ROOT_PATH}/activities/{activity_id}"


def _post(client, kind: str, activity_id: uuid.UUID | str, **kwargs):
    return client.post(f"{_base(activity_id)}/{kind}", json=_COMMENT if kind == "comments" else None, **kwargs)


def _list(client, kind: str, activity_id: uuid.UUID | str, **params):
    return client.get(f"{_base(activity_id)}/{kind}", params=params)


def _shape(response, *ids: uuid.UUID | str) -> tuple:
    """The status and the whole body with the per-request id and the ids the request named replaced."""
    text = re.sub(r'"request_id":"[^"]*"', '"request_id":"-"', response.text)
    for position, value in enumerate(ids):
        text = text.replace(str(value), f"<{position}>")
    return response.status_code, response.headers.get("content-type"), text


def _rows(committed_sessions, kind: str, activity_id: uuid.UUID):
    with committed_sessions() as db:
        model = _MODEL[kind]
        return list(db.scalars(select(model).where(model.activity_id == activity_id).order_by(model.id)))


def _give(committed_sessions, kind: str, activity, user_id: uuid.UUID, **kwargs):
    """Commit one like or comment by a user and return it."""
    with committed_sessions() as db:
        item = (make_like if kind == "likes" else make_comment)(db, activity, user_id, **kwargs)
        db.commit()
    return item


def _deactivate(committed_sessions, user_id: uuid.UUID) -> None:
    with committed_sessions() as db:
        db.execute(update(users_models.Users).where(users_models.Users.id == user_id).values(active=False))
        db.commit()


def _make_public_leg(committed_sessions, people):
    """Commit a public multisport activity of the owner's and return its first leg."""
    with committed_sessions() as db:
        _, legs = make_multisport(db, people.owner.id, visibility=_VISIBILITY.PUBLIC)
        db.commit()
    return legs[0]


def _assert_refused_like_a_missing_activity(client, kind: str, activity_id: uuid.UUID, committed_sessions) -> None:
    random_id = uuid.uuid4()
    refused_list = _list(client, kind, activity_id)
    missing_list = _list(client, kind, random_id)
    refused_write = _post(client, kind, activity_id)
    missing_write = _post(client, kind, random_id)

    assert refused_list.status_code == missing_list.status_code == 200
    assert refused_list.json() == missing_list.json()
    assert refused_list.json()["items"] == []
    assert refused_write.status_code == missing_write.status_code == 404
    assert _shape(refused_write, activity_id) == _shape(missing_write, random_id)
    assert _rows(committed_sessions, kind, activity_id) == []


@pytest.mark.parametrize("kind", _KINDS)
class TestWhoMayInteract:
    """Anyone who can see an activity (signed in) can like and comment."""

    def test_the_owner_reads_the_lists(self, sign_in, people, make_owned_activity, kind):
        activity = make_owned_activity()

        response = _list(sign_in(people.owner).client, kind, activity.id)

        assert response.status_code == 200
        assert response.json() == {
            "items": [],
            "num_records": core_pagination.DEFAULT_NUM_RECORDS,
            "next_cursor": None,
            "users": {},
        }

    def test_an_accepted_follower_reads_and_writes_on_a_followers_only_activity(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        client = sign_in(people.follower).client

        written = _post(client, kind, activity.id)
        listed = _list(client, kind, activity.id)

        assert written.status_code == 201
        assert written.json()["user_id"] == str(people.follower.id)
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["items"]] == [written.json()["id"]]
        assert len(_rows(committed_sessions, kind, activity.id)) == 1

    @pytest.mark.parametrize(
        ("who", "visibility"),
        [
            ("pending", _VISIBILITY.FOLLOWERS),
            ("pending", _VISIBILITY.PRIVATE),
            ("stranger", _VISIBILITY.FOLLOWERS),
            ("stranger", _VISIBILITY.PRIVATE),
        ],
    )
    def test_someone_who_cannot_see_the_activity_gets_what_a_missing_activity_gets(
        self, sign_in, people, make_owned_activity, committed_sessions, kind, who, visibility
    ):
        activity = make_owned_activity(visibility)

        _assert_refused_like_a_missing_activity(
            sign_in(getattr(people, who)).client, kind, activity.id, committed_sessions
        )

    def test_anyone_signed_in_reads_and_writes_on_a_public_activity(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        client = sign_in(people.stranger).client

        written = _post(client, kind, activity.id)
        listed = _list(client, kind, activity.id)

        assert written.status_code == 201
        assert listed.status_code == 200
        assert len(_rows(committed_sessions, kind, activity.id)) == 1

    def test_a_hidden_activity_is_unreadable_to_others(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC, is_hidden=True)

        _assert_refused_like_a_missing_activity(sign_in(people.stranger).client, kind, activity.id, committed_sessions)

    def test_the_activity_of_an_inactive_owner_is_unreadable_to_others(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        _deactivate(committed_sessions, people.owner.id)

        _assert_refused_like_a_missing_activity(sign_in(people.stranger).client, kind, activity.id, committed_sessions)

    @pytest.mark.parametrize("who", ["owner", "follower", "stranger"])
    def test_a_multisport_leg_answers_like_a_missing_activity(self, sign_in, people, committed_sessions, kind, who):
        leg = _make_public_leg(committed_sessions, people)

        _assert_refused_like_a_missing_activity(sign_in(getattr(people, who)).client, kind, leg.id, committed_sessions)

    def test_an_item_stored_on_a_multisport_leg_is_not_read(self, sign_in, people, committed_sessions, kind):
        leg = _make_public_leg(committed_sessions, people)
        item = _give(committed_sessions, kind, leg, people.follower.id)
        client = sign_in(people.follower).client
        missing_activity, missing_item = uuid.uuid4(), uuid.uuid4()

        read = client.get(f"{_base(leg.id)}/{kind}/{item.id}")
        missing = client.get(f"{_base(missing_activity)}/{kind}/{missing_item}")

        assert read.status_code == missing.status_code == 404
        assert _shape(read, leg.id, item.id) == _shape(missing, missing_activity, missing_item)
        assert _list(client, kind, leg.id).json() == _list(client, kind, missing_activity).json()

    def test_a_malformed_activity_id_is_a_validation_error(self, sign_in, people, kind):
        client = sign_in(people.owner).client

        assert _list(client, kind, "not-a-uuid").status_code == 422
        assert _post(client, kind, "not-a-uuid").status_code == 422

    def test_a_malformed_item_id_is_a_validation_error(self, sign_in, people, make_owned_activity, kind):
        activity = make_owned_activity()
        client = sign_in(people.owner).client

        assert client.get(f"{_base(activity.id)}/{kind}/not-a-uuid").status_code == 422
        assert client.delete(f"{_base(activity.id)}/{kind}/not-a-uuid").status_code == 422

    def test_a_missing_item_is_a_404(self, sign_in, people, make_owned_activity, kind):
        activity = make_owned_activity()
        client = sign_in(people.owner).client

        assert client.get(f"{_base(activity.id)}/{kind}/{uuid.uuid4()}").status_code == 404
        assert client.delete(f"{_base(activity.id)}/{kind}/{uuid.uuid4()}").status_code == 404

    def test_an_item_is_not_read_through_another_activity(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        other = make_owned_activity(
            _VISIBILITY.PUBLIC,
            start_time=DEFAULT_START + timedelta(days=1),
            end_time=DEFAULT_START + timedelta(days=1, hours=1),
        )
        item = _give(committed_sessions, kind, activity, people.follower.id)

        response = sign_in(people.follower).client.get(f"{_base(other.id)}/{kind}/{item.id}")

        assert response.status_code == 404

    def test_a_create_sends_the_location_of_the_item_and_a_repeated_key_creates_it_once(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        client = sign_in(people.stranger).client
        headers = {"Idempotency-Key": '"one-attempt"'}

        first = _post(client, kind, activity.id, headers=headers)
        again = _post(client, kind, activity.id, headers=headers)

        assert first.status_code == 201
        assert first.headers["Location"] == f"{_base(activity.id)}/{kind}/{first.json()['id']}"
        assert client.get(first.headers["Location"]).json() == first.json()
        assert (again.status_code, again.json()) == (201, first.json())
        assert len(_rows(committed_sessions, kind, activity.id)) == 1

    def test_a_write_needs_the_interactions_scope_and_a_read_does_not(
        self, app, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        item = _give(committed_sessions, kind, activity, people.follower.id)
        with committed_sessions() as db:
            holder = make_user(db)
            key, raw_key = make_api_key(db, holder, scopes=[api_keys_constants.ApiKeyScope.ACTIVITIES_WRITE])
            db.commit()
        client = key_client(app, holder, key, raw_key).client

        assert _post(client, kind, activity.id).status_code == 403
        assert client.delete(f"{_base(activity.id)}/{kind}/{item.id}").status_code == 403
        assert _list(client, kind, activity.id).status_code == 403

    def test_an_activity_deleted_takes_its_items_with_it(self, people, make_owned_activity, committed_sessions, kind):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        _give(committed_sessions, kind, activity, people.follower.id)
        with committed_sessions() as db:
            db.execute(delete(activity_models.Activity).where(activity_models.Activity.id == activity.id))
            db.commit()

        assert _rows(committed_sessions, kind, activity.id) == []

    def test_a_user_deleted_takes_their_items_with_them(self, people, make_owned_activity, committed_sessions, kind):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        _give(committed_sessions, kind, activity, people.follower.id)
        with committed_sessions() as db:
            db.execute(delete(users_models.Users).where(users_models.Users.id == people.follower.id))
            db.commit()

        assert _rows(committed_sessions, kind, activity.id) == []

    def test_blocking_stops_new_items_in_either_direction_and_still_lets_both_read(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        random_id = uuid.uuid4()

        for user in (people.blocked, people.blocker):
            client = sign_in(user).client
            refused = _post(client, kind, activity.id)
            missing = _post(client, kind, random_id)

            assert refused.status_code == missing.status_code == 404
            assert _shape(refused, activity.id) == _shape(missing, random_id)
            assert _list(client, kind, activity.id).status_code == 200
        assert _rows(committed_sessions, kind, activity.id) == []

    def test_anonymous_callers_are_refused(self, client, people, make_owned_activity, committed_sessions, kind):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        item = _give(committed_sessions, kind, activity, people.follower.id)

        responses = [
            _list(client, kind, activity.id),
            _post(client, kind, activity.id),
            client.get(f"{_base(activity.id)}/{kind}/{item.id}"),
            client.delete(f"{_base(activity.id)}/{kind}/{item.id}"),
        ]

        assert [response.status_code for response in responses] == [401] * 4
        assert len(_rows(committed_sessions, kind, activity.id)) == 1

    def test_the_list_walks_every_item_once_newest_first_and_a_bad_cursor_is_a_400(
        self, sign_in, people, make_owned_activity, committed_sessions, kind
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        with committed_sessions() as db:
            likers = [make_user(db) for _ in range(5)]
            expected = [
                (make_like if kind == "likes" else make_comment)(
                    db, activity, liker.id, created_at=DEFAULT_START + timedelta(minutes=number)
                ).id
                for number, liker in enumerate(likers)
            ]
            db.commit()
        client = sign_in(people.owner).client

        seen, cursor, pages = [], None, 0
        while True:
            body = _list(client, kind, activity.id, num_records=2, **({"cursor": cursor} if cursor else {})).json()
            seen += [uuid.UUID(item["id"]) for item in body["items"]]
            assert set(body["users"]) == {item["user_id"] for item in body["items"]}
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break

        assert seen == list(reversed(expected))
        assert pages == 3
        assert _list(client, kind, activity.id, cursor="not-a-cursor").status_code == 400
        assert _list(client, kind, activity.id, num_records=0).status_code == 422


class TestLike:
    def test_the_owner_cannot_add_like_to_their_own_activity(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)

        response = _post(sign_in(people.owner).client, "likes", activity.id)

        assert response.status_code == 403
        assert response.json()["type"] == "urn:endurain:error:permission-denied"
        assert _rows(committed_sessions, "likes", activity.id) == []

    def test_a_second_like_is_a_conflict_and_leaves_one_row(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        client = sign_in(people.stranger).client

        first = _post(client, "likes", activity.id)
        second = _post(client, "likes", activity.id)

        assert (first.status_code, second.status_code) == (201, 409)
        assert second.json()["type"] == "urn:endurain:error:conflict"
        assert len(_rows(committed_sessions, "likes", activity.id)) == 1

    def test_a_liker_removes_their_like_and_may_like_again(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        client = sign_in(people.stranger).client
        like = _post(client, "likes", activity.id).json()

        removed = client.delete(f"{_base(activity.id)}/likes/{like['id']}")

        assert removed.status_code == 204
        assert _rows(committed_sessions, "likes", activity.id) == []
        assert client.get(f"{_base(activity.id)}/likes/{like['id']}").status_code == 404
        assert _post(client, "likes", activity.id).status_code == 201

    def test_someone_elses_like_cannot_be_removed_and_is_told_nothing_more_than_for_a_missing_one(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        like = _give(committed_sessions, "likes", activity, people.follower.id)
        client = sign_in(people.stranger).client
        random_id = uuid.uuid4()

        refused = client.delete(f"{_base(activity.id)}/likes/{like.id}")
        missing = client.delete(f"{_base(activity.id)}/likes/{random_id}")

        assert refused.status_code == missing.status_code == 404
        assert _shape(refused, activity.id, like.id) == _shape(missing, activity.id, random_id)
        assert [row.id for row in _rows(committed_sessions, "likes", activity.id)] == [like.id]

    def test_only_the_owner_and_their_accepted_followers_can_see_who_gave_like(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        with committed_sessions() as db:
            liker = make_user(db)
            own = make_like(db, activity, people.stranger.id)
            theirs = make_like(db, activity, liker.id)
            db.commit()
        stranger = sign_in(people.stranger).client

        for client in (sign_in(people.owner).client, sign_in(people.follower).client):
            page = _list(client, "likes", activity.id).json()
            assert {item["id"] for item in page["items"]} == {str(own.id), str(theirs.id)}
            assert set(page["users"]) == {str(people.stranger.id), str(liker.id)}
            assert client.get(f"{_base(activity.id)}/likes/{theirs.id}").status_code == 200
        assert _list(stranger, "likes", activity.id).json() == {
            "items": [],
            "num_records": core_pagination.DEFAULT_NUM_RECORDS,
            "next_cursor": None,
            "users": {},
        }
        hidden = stranger.get(f"{_base(activity.id)}/likes/{theirs.id}")
        missing = stranger.get(f"{_base(activity.id)}/likes/{uuid.uuid4()}")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json()["detail"] == missing.json()["detail"]
        assert stranger.get(f"{_base(activity.id)}/likes/{own.id}").status_code == 200

    def test_interactions_by_inactive_accounts_are_not_shown_to_others(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        with committed_sessions() as db:
            gone = make_user(db)
            kept = make_user(db)
            gone_like = make_like(db, activity, gone.id)
            kept_like = make_like(db, activity, kept.id)
            db.commit()
        _deactivate(committed_sessions, gone.id)
        client = sign_in(people.owner).client

        page = _list(client, "likes", activity.id).json()

        assert [item["id"] for item in page["items"]] == [str(kept_like.id)]
        assert set(page["users"]) == {str(kept.id)}
        assert client.get(f"{_base(activity.id)}/likes/{gone_like.id}").status_code == 404
        assert client.get(f"{_base(activity.id)}/likes/{kept_like.id}").status_code == 200

    def test_if_you_lose_access_to_an_activity_you_can_still_remove_your_like(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        like = _give(committed_sessions, "likes", activity, people.follower.id)
        with committed_sessions() as db:
            db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == activity.id)
                .values(visibility=_VISIBILITY.PRIVATE.stored)
            )
            db.commit()
        client = sign_in(people.follower).client

        assert client.get(f"{_base(activity.id)}/likes/{like.id}").status_code == 404
        assert client.delete(f"{_base(activity.id)}/likes/{like.id}").status_code == 204
        assert _rows(committed_sessions, "likes", activity.id) == []


class TestComments:
    @pytest.mark.parametrize(
        "body",
        [
            {"body": "   "},
            {"body": "x" * (social_constants.COMMENT_MAX_LENGTH + 1)},
            {"body": "​"},
            {"body": "text ‮ override"},
            {"body": "bell \u0007"},
            {"body": "hi", "user_id": str(uuid.uuid4())},
            {},
            {"body": ""},
            {"body": 5},
        ],
    )
    def test_a_body_that_is_not_a_plain_comment_is_a_validation_error(
        self, sign_in, people, make_owned_activity, committed_sessions, body
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)

        response = sign_in(people.stranger).client.post(f"{_base(activity.id)}/comments", json=body)

        assert response.status_code == 422
        assert _rows(committed_sessions, "comments", activity.id) == []

    def test_a_right_to_left_mark_and_a_line_break_are_kept_as_written(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        body = "line one‏\nline two"

        response = sign_in(people.stranger).client.post(f"{_base(activity.id)}/comments", json={"body": body})

        assert response.status_code == 201
        assert response.json()["body"] == body
        assert [row.body for row in _rows(committed_sessions, "comments", activity.id)] == [body]

    def test_the_51st_comment_of_a_user_on_an_activity_is_a_conflict_and_another_user_can_still_comment(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        with committed_sessions() as db:
            for _ in range(social_constants.MAX_COMMENTS_PER_USER_PER_ACTIVITY):
                make_comment(db, activity, people.stranger.id)
            db.commit()

        over = _post(sign_in(people.stranger).client, "comments", activity.id)
        other = _post(sign_in(people.follower).client, "comments", activity.id)

        assert over.status_code == 409
        assert over.json()["type"] == "urn:endurain:error:conflict"
        assert other.status_code == 201
        assert len(_rows(committed_sessions, "comments", activity.id)) == 51

    def test_the_owner_can_comment_on_their_own_activity(self, sign_in, people, make_owned_activity):
        activity = make_owned_activity()

        response = _post(sign_in(people.owner).client, "comments", activity.id)

        assert response.status_code == 201
        assert response.json()["is_deletable"] is True

    def test_a_comment_can_be_deleted_by_its_author_and_the_viewer_is_told_who_may(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        comment = _give(committed_sessions, "comments", activity, people.follower.id)

        as_author = sign_in(people.follower).client.get(f"{_base(activity.id)}/comments/{comment.id}").json()
        as_owner = sign_in(people.owner).client.get(f"{_base(activity.id)}/comments/{comment.id}").json()
        as_stranger = sign_in(people.stranger).client.get(f"{_base(activity.id)}/comments/{comment.id}").json()
        deleted = sign_in(people.follower).client.delete(f"{_base(activity.id)}/comments/{comment.id}")

        assert (as_author["is_deletable"], as_owner["is_deletable"], as_stranger["is_deletable"]) == (True, True, False)
        assert deleted.status_code == 204
        assert _rows(committed_sessions, "comments", activity.id) == []

    def test_the_owner_deleting_someone_elses_comment_is_audited_with_only_the_activity(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        comment = _give(committed_sessions, "comments", activity, people.follower.id, body="private words")

        response = sign_in(people.owner).client.delete(f"{_base(activity.id)}/comments/{comment.id}")

        assert response.status_code == 204
        assert _rows(committed_sessions, "comments", activity.id) == []
        with committed_sessions() as db:
            [row] = audit_rows_of(db, _MODERATE)
        assert (row.target_type, row.target_id, row.target_owner_id) == (
            "activity_comment",
            str(comment.id),
            str(people.follower.id),
        )
        assert row.details == {"activity_id": str(activity.id)}
        assert "private words" not in str(row.details)

    @pytest.mark.parametrize("who", ["owner", "author"])
    def test_deleting_your_own_comment_is_not_audited(
        self, sign_in, people, make_owned_activity, committed_sessions, who
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        author = people.owner if who == "owner" else people.follower
        comment = _give(committed_sessions, "comments", activity, author.id)

        response = sign_in(author).client.delete(f"{_base(activity.id)}/comments/{comment.id}")

        assert response.status_code == 204
        with committed_sessions() as db:
            assert audit_rows_of(db, _MODERATE) == []

    def test_a_third_users_delete_is_refused_like_a_missing_comment_and_not_audited(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        comment = _give(committed_sessions, "comments", activity, people.follower.id)
        client = sign_in(people.stranger).client
        random_id = uuid.uuid4()

        refused = client.delete(f"{_base(activity.id)}/comments/{comment.id}")
        missing = client.delete(f"{_base(activity.id)}/comments/{random_id}")

        assert refused.status_code == missing.status_code == 404
        assert _shape(refused, activity.id, comment.id) == _shape(missing, activity.id, random_id)
        assert [row.id for row in _rows(committed_sessions, "comments", activity.id)] == [comment.id]
        with committed_sessions() as db:
            assert audit_rows_of(db, _MODERATE) == []

    def test_interactions_by_inactive_accounts_are_not_shown_in_the_comments(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)
        with committed_sessions() as db:
            gone = make_user(db)
            gone_comment = make_comment(db, activity, gone.id)
            kept_comment = make_comment(db, activity, people.follower.id)
            db.commit()
        _deactivate(committed_sessions, gone.id)
        client = sign_in(people.stranger).client

        page = _list(client, "comments", activity.id).json()

        assert [item["id"] for item in page["items"]] == [str(kept_comment.id)]
        assert set(page["users"]) == {str(people.follower.id)}
        assert client.get(f"{_base(activity.id)}/comments/{gone_comment.id}").status_code == 404

    def test_if_you_lose_access_to_an_activity_your_comments_stay_and_you_can_still_delete_them(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        comment = _give(committed_sessions, "comments", activity, people.follower.id)
        with committed_sessions() as db:
            db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == activity.id)
                .values(visibility=_VISIBILITY.PRIVATE.stored)
            )
            db.commit()
        client = sign_in(people.follower).client

        assert [row.id for row in _rows(committed_sessions, "comments", activity.id)] == [comment.id]
        assert _list(client, "comments", activity.id).json()["items"] == []
        assert client.get(f"{_base(activity.id)}/comments/{comment.id}").status_code == 404
        assert client.delete(f"{_base(activity.id)}/comments/{comment.id}").status_code == 204
        assert _rows(committed_sessions, "comments", activity.id) == []

    def test_if_the_owner_widens_the_visibility_the_comments_become_visible_to_the_wider_audience(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS)
        comment = _give(committed_sessions, "comments", activity, people.follower.id)
        client = sign_in(people.stranger).client
        assert _list(client, "comments", activity.id).json()["items"] == []

        with committed_sessions() as db:
            db.execute(
                update(activity_models.Activity)
                .where(activity_models.Activity.id == activity.id)
                .values(visibility=_VISIBILITY.PUBLIC.stored)
            )
            db.commit()

        assert [item["id"] for item in _list(client, "comments", activity.id).json()["items"]] == [str(comment.id)]

    def test_the_time_of_each_like_and_comment_is_visible_even_on_an_activity_whose_start_time_is_hidden(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        activity = make_owned_activity(_VISIBILITY.FOLLOWERS, hide_start_time=True)
        like = _give(committed_sessions, "likes", activity, people.follower.id)
        comment = _give(committed_sessions, "comments", activity, people.follower.id)
        client = sign_in(people.follower).client

        [listed_like] = _list(client, "likes", activity.id).json()["items"]
        [listed_comment] = _list(client, "comments", activity.id).json()["items"]

        assert (listed_like["id"], listed_like["created_at"] is not None) == (str(like.id), True)
        assert (listed_comment["id"], listed_comment["created_at"] is not None) == (str(comment.id), True)


class TestEverySocialRouteIsClosedToAnonymousCallers:
    """Public links show no likes or comments."""

    @pytest.mark.parametrize(
        "route",
        [
            "GET /activities/{a}/likes",
            "POST /activities/{a}/likes",
            "GET /activities/{a}/likes/{i}",
            "DELETE /activities/{a}/likes/{i}",
            "GET /activities/{a}/comments",
            "POST /activities/{a}/comments",
            "GET /activities/{a}/comments/{i}",
            "DELETE /activities/{a}/comments/{i}",
        ],
    )
    def test_an_anonymous_request_is_a_401(self, client, route):
        method, path = route.split(" ")
        url = core_config.ROOT_PATH + path.format(a=uuid.uuid4(), i=uuid.uuid4())

        response = client.request(method, url, json=_COMMENT if path.endswith("comments") else None)

        assert response.status_code == 401

    @pytest.mark.parametrize("kind", _KINDS)
    def test_a_public_link_has_no_social_route(self, client, people, make_owned_activity, kind):
        activity = make_owned_activity(_VISIBILITY.PUBLIC)

        response = client.get(f"{core_config.ROOT_PATH}/public/activities/{activity.id}/{kind}")

        assert response.status_code == 404
