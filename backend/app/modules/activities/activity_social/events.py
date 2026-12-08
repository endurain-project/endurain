"""Domain event channels owned by the activity-social package.

The kudos and comment services publish the facts below; the notification subscribers react by subscribing to the
same constants, so producer and subscriber cannot drift on the string. Convention: ``<domain>.<fact>``, past tense.
"""

import uuid
from typing import ClassVar

from jasil.event_versioning import VersionedPayload
from pydantic import ConfigDict

# Published after a kudos row has been created, so the activity owner can be notified.
ACTIVITY_KUDOS_GIVEN = "activity_kudos.given"

# Published after a comment row has been created, so the activity owner can be notified.
ACTIVITY_COMMENT_CREATED = "activity_comment.created"


class ActivityKudosGivenPayload(VersionedPayload):
    """Validated payload for the ``activity_kudos.given`` event.

    Attributes:
        kudos_id: The kudos that was given.
        activity_id: The activity the kudos is on.
        activity_owner_id: The activity's owner (who is notified).
        user_id: The user who gave the kudos.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    kudos_id: uuid.UUID
    activity_id: uuid.UUID
    activity_owner_id: uuid.UUID
    user_id: uuid.UUID


class ActivityCommentCreatedPayload(VersionedPayload):
    """Validated payload for the ``activity_comment.created`` event.

    Attributes:
        comment_id: The comment that was left.
        activity_id: The activity the comment is on.
        activity_owner_id: The activity's owner (who is notified).
        user_id: The comment's author.
    """

    model_config = ConfigDict(extra="ignore")

    SCHEMA_VERSION: ClassVar[int] = 1

    comment_id: uuid.UUID
    activity_id: uuid.UUID
    activity_owner_id: uuid.UUID
    user_id: uuid.UUID
