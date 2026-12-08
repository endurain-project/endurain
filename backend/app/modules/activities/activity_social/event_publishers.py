"""Publish the activity-social domain events through the platform publish facade.

Each function knows its channel and correlation metadata and delegates envelope assembly, ambient request-id stamping
and best-effort delivery to :mod:`jasil.publisher`. The service calls these instead of building events itself.
"""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.activities.activity_social.events as activity_social_events


def publish_kudos_given(
    kudos_id: uuid.UUID,
    activity_id: uuid.UUID,
    activity_owner_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    commit: Callable[[], None],
) -> None:
    """Publish ``activity_kudos.given`` after a kudos row is created.

    Args:
        kudos_id: The kudos that was given.
        activity_id: The activity the kudos is on.
        activity_owner_id: The activity's owner (who is notified). Carried in the payload and mirrored into the
            metadata for event-log correlation.
        user_id: The user who gave the kudos.
        db: The producer's DB session, used for durable outbox delivery when durable jobs are enabled for this event
            type.
        commit: Commit the kudos row and outbox event together.
    """
    payload = activity_social_events.ActivityKudosGivenPayload(
        kudos_id=kudos_id,
        activity_id=activity_id,
        activity_owner_id=activity_owner_id,
        user_id=user_id,
    )
    platform_publisher.publish_committing(
        activity_social_events.ACTIVITY_KUDOS_GIVEN,
        payload.model_dump(mode="json"),
        source="api:give_activity_kudos",
        metadata={
            core_event_metadata.META_USER_ID: str(activity_owner_id),
            core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        },
        db=db,
        commit=commit,
        schema_version=payload.SCHEMA_VERSION,
    )


def publish_comment_created(
    comment_id: uuid.UUID,
    activity_id: uuid.UUID,
    activity_owner_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
    *,
    commit: Callable[[], None],
) -> None:
    """Publish ``activity_comment.created`` after a comment row is created.

    Args:
        comment_id: The comment that was left.
        activity_id: The activity the comment is on.
        activity_owner_id: The activity's owner (who is notified). Carried in the payload and mirrored into the
            metadata for event-log correlation.
        user_id: The comment's author.
        db: The producer's DB session (see :func:`publish_kudos_given`).
        commit: Commit the comment row and outbox event together.
    """
    payload = activity_social_events.ActivityCommentCreatedPayload(
        comment_id=comment_id,
        activity_id=activity_id,
        activity_owner_id=activity_owner_id,
        user_id=user_id,
    )
    platform_publisher.publish_committing(
        activity_social_events.ACTIVITY_COMMENT_CREATED,
        payload.model_dump(mode="json"),
        source="api:post_activity_comment",
        metadata={
            core_event_metadata.META_USER_ID: str(activity_owner_id),
            core_event_metadata.META_ACTIVITY_ID: str(activity_id),
        },
        db=db,
        commit=commit,
        schema_version=payload.SCHEMA_VERSION,
    )
