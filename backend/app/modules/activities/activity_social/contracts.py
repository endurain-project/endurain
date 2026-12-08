"""Inter-module data shapes for activity comments."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ActivityCommentRecord:
    """A stored comment with the activity owner the read schema does not expose.

    Attributes:
        id: Comment ID.
        activity_id: The activity the comment is on.
        activity_owner_id: The activity's owner, who may delete any comment on it.
        user_id: The comment's author.
        body: The comment text, as written.
        created_at: When the comment was left.
    """

    id: uuid.UUID
    activity_id: uuid.UUID
    activity_owner_id: uuid.UUID
    user_id: uuid.UUID
    body: str
    created_at: datetime
