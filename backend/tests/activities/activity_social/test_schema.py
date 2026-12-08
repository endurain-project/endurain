"""A comment body is plain text the server stores as written, and a read schema carries UTC-aware times."""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

import modules.activities.activity_social.contracts as social_contracts
import modules.activities.activity_social.schema as social_schema
import modules.activities.activity_social.serializers as social_serializers


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("   ", "visible text"),
        ("\n\t ", "visible text"),
        ("​", "visible text"),
        ("⁠﻿", "visible text"),
        ("hi\u0007", "control characters"),
        ("hi\u0085", "control characters"),
        ("hi\x9f", "control characters"),
        ("hi\x00", "control characters"),
        ("hi\u202a", "bidirectional control"),
        ("hi\u202b", "bidirectional control"),
        ("hi\u202c", "bidirectional control"),
        ("hi\u202d", "bidirectional control"),
        ("hi\u202e", "bidirectional control"),
        ("hi\u2066", "bidirectional control"),
        ("hi\u2067", "bidirectional control"),
        ("hi\u2068", "bidirectional control"),
        ("hi\u2069", "bidirectional control"),
    ],
)
def test_a_body_that_shows_nothing_or_hides_something_is_refused_with_its_own_message(body, message):
    with pytest.raises(ValidationError, match=message):
        social_schema.ActivityCommentCreate(body=body)


@pytest.mark.parametrize(
    "payload", [{}, {"body": ""}, {"body": "x" * 1001}, {"body": 5}, {"body": "ok", "user_id": "1"}]
)
def test_a_malformed_request_is_refused(payload):
    with pytest.raises(ValidationError):
        social_schema.ActivityCommentCreate.model_validate(payload)


def test_a_body_of_the_longest_length_is_accepted():
    assert len(social_schema.ActivityCommentCreate(body="x" * 1000).body) == 1000


def test_right_to_left_marks_line_breaks_and_tabs_are_accepted_and_nothing_is_trimmed():
    body = " ‏shalom\n\tworld \r\n"

    assert social_schema.ActivityCommentCreate(body=body).body == body


def test_a_read_schema_does_not_revalidate_a_stored_body():
    comment = social_schema.ActivityCommentRead(
        id=uuid.uuid4(),
        activity_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        body="  ",
        created_at=datetime(2026, 1, 1, 12, 0),
        is_deletable=False,
    )

    assert comment.created_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("viewer", "deletable"),
    [("author", True), ("owner", True), ("other", False)],
)
def test_a_comment_is_deletable_by_its_author_and_the_activity_owner_only(viewer, deletable):
    author, owner, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    record = social_contracts.ActivityCommentRecord(
        id=uuid.uuid4(),
        activity_id=uuid.uuid4(),
        activity_owner_id=owner,
        user_id=author,
        body="Nice",
        created_at=datetime.now(UTC),
    )

    read = social_serializers.comment_to_read_schema(record, {"author": author, "owner": owner, "other": other}[viewer])

    assert read.is_deletable is deletable
    assert "activity_owner_id" not in read.model_dump()
