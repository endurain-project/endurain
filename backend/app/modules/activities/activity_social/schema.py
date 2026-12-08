"""Activity kudos and comment request, response and page models."""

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

#: The explicit bidi overrides, used to spoof text and with no use in prose.
_BIDI_OVERRIDES = frozenset("\u202d\u202e")


def _plain_comment(value: str) -> str:
    """Refuse a comment that shows nothing, hides a control character or overrides the text direction.

    The value is never trimmed or rewritten.

    Args:
        value: The comment body.

    Returns:
        The body, unchanged.

    Raises:
        ValueError: When every character is whitespace or a format character, when a control character other than a
            line break or a tab is present, or when a bidi override is present.
    """
    if all(char.isspace() or unicodedata.category(char) == "Cf" for char in value):
        raise ValueError("Comment must contain visible text")
    if any(unicodedata.category(char) == "Cc" and char not in _ALLOWED_CONTROLS for char in value):
        raise ValueError("Comment must not contain control characters")
    if any(char in _BIDI_OVERRIDES for char in value):
        raise ValueError("Comment must not contain bidirectional override characters")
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


class ActivityKudosRead(BaseModel):
    """A kudos on an activity.

    Attributes:
        id: Kudos ID.
        activity_id: The activity the kudos is on.
        user_id: The user who gave the kudos.
        created_at: When the kudos was given.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(..., description="Kudos ID")
    activity_id: uuid.UUID = Field(..., description="Activity the kudos is on")
    user_id: uuid.UUID = Field(..., description="User who gave the kudos")
    created_at: core_types.ImportedInstant = Field(..., description="When the kudos was given")


class ActivityCommentRead(BaseModel):
    """A comment on an activity.

    Attributes:
        id: Comment ID.
        activity_id: The activity the comment is on.
        user_id: The comment's author.
        body: The comment text, as written.
        created_at: When the comment was left.
        is_deletable: Whether the viewer may delete it: the author, or the activity's owner.
    """

    id: uuid.UUID = Field(..., description="Comment ID")
    activity_id: uuid.UUID = Field(..., description="Activity the comment is on")
    user_id: uuid.UUID = Field(..., description="User who wrote the comment")
    body: str = Field(..., description="Plain-text comment, as written")
    created_at: core_types.ImportedInstant = Field(..., description="When the comment was left")
    is_deletable: bool = Field(..., description="Whether the viewer may delete the comment")


class ActivityKudosPage(core_pagination.CursorPage[ActivityKudosRead]):
    """One keyset slice of the kudos on an activity, newest first.

    Attributes:
        users: The public profile of each giver on this slice, keyed by user ID. A giver who is inactive or awaiting
            approval has no entry.
    """

    users: dict[uuid.UUID, users_schema.UserPublicRead] = Field(
        default_factory=dict,
        description="Public profile of each giver on this slice, keyed by user ID",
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
