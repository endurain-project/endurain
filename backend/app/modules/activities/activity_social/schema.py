"""Activity likes and comment request, response and page models."""

import unicodedata
import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictStr

import core.pagination as core_pagination
import core.types as core_types
import modules.activities.activity_social.constants as activity_social_constants
import modules.users.users.schema as users_schema

#: Control characters a comment may hold: line breaks and tabs.
_ALLOWED_CONTROLS = frozenset("\n\r\t")

#: The explicit bidi controls: embeddings, overrides and their pop (U+202A to U+202E) and the isolates and their pop
#: (U+2066 to U+2069). They reorder the text around them, which spoofs what a comment shows, and plain prose needs none:
#: the implicit marks (U+200E, U+200F, U+061C) stay allowed.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _plain_comment(value: str) -> str:
    """Refuse a comment that shows nothing, hides a control character or reorders the text with a bidi control.

    The value is never trimmed or rewritten.

    Args:
        value: The comment body.

    Returns:
        The body, unchanged.

    Raises:
        ValueError: When every character is whitespace or a format character, when a control character other than a
            line break or a tab is present, or when an explicit bidi control is present.
    """
    if all(char.isspace() or unicodedata.category(char) == "Cf" for char in value):
        raise ValueError("Comment must contain visible text")
    if any(unicodedata.category(char) == "Cc" and char not in _ALLOWED_CONTROLS for char in value):
        raise ValueError("Comment must not contain control characters")
    if any(char in _BIDI_CONTROLS for char in value):
        raise ValueError("Comment must not contain bidirectional control characters")
    return value


CommentBody = Annotated[
    StrictStr,
    Field(min_length=1, max_length=activity_social_constants.COMMENT_MAX_LENGTH),
    AfterValidator(_plain_comment),
]


class ActivityCommentCreate(BaseModel):
    """Request body to leave a comment on an activity.

    Attributes:
        body: The comment text, plain text of 1 to 1000 characters.
    """

    model_config = ConfigDict(extra="forbid")

    body: CommentBody = Field(..., description="Plain-text comment, 1 to 1000 characters, stored as written")


class ActivityLikeRead(BaseModel):
    """A like on an activity.

    Attributes:
        id: Like ID.
        activity_id: The activity the like is on.
        user_id: The user who liked.
        created_at: When the like was added.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(..., description="Like ID")
    activity_id: uuid.UUID = Field(..., description="Activity the like is on")
    user_id: uuid.UUID = Field(..., description="User who added the like")
    created_at: core_types.ImportedInstant = Field(..., description="When the like was added")


class UserActivityCommentRead(BaseModel):
    """A comment as its author's own listing shows it: on any activity, without the viewer-relative fields.

    Attributes:
        id: Comment ID.
        activity_id: The activity the comment is on.
        user_id: The comment's author.
        body: The comment text, as written.
        created_at: When the comment was left.
    """

    id: uuid.UUID = Field(..., description="Comment ID")
    activity_id: uuid.UUID = Field(..., description="Activity the comment is on")
    user_id: uuid.UUID = Field(..., description="User who wrote the comment")
    body: str = Field(..., description="Plain-text comment, as written")
    created_at: core_types.ImportedInstant = Field(..., description="When the comment was left")


class ActivityCommentRead(UserActivityCommentRead):
    """A comment on an activity.

    Attributes:
        is_deletable: Whether the viewer may delete it: the author, or the activity's owner.
    """

    is_deletable: bool = Field(..., description="Whether the viewer may delete the comment")


class UserActivityCommentPage(core_pagination.CursorPage[UserActivityCommentRead]):
    """One keyset slice of the comments a user wrote, newest first."""


class ActivityLikePage(core_pagination.CursorPage[ActivityLikeRead]):
    """One keyset slice of the likes on an activity, newest first.

    Attributes:
        users: The public profile of each liker on this slice, keyed by user ID. A liker who is inactive or awaiting
            approval has no entry.
    """

    users: dict[uuid.UUID, users_schema.UserPublicRead] = Field(
        default_factory=dict,
        description="Public profile of each liker on this slice, keyed by user ID",
    )


class ActivityCommentPage(core_pagination.CursorPage[ActivityCommentRead]):
    """One keyset slice of the comments on an activity, newest first.

    Attributes:
        users: The public profile of each author on this slice, keyed by user ID. An author who is inactive or
            awaiting approval has no entry.
    """

    users: dict[uuid.UUID, users_schema.UserPublicRead] = Field(
        default_factory=dict,
        description="Public profile of each author on this slice, keyed by user ID",
    )
