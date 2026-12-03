"""Publish the COROS domain events through the platform publish facade."""

import uuid
from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import core.event_metadata as core_event_metadata
import modules.coros.events as coros_events


def publish_unlink_requested(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    db: Session,
    *,
    commit: Callable[[], None],
    source: str,
) -> None:
    """Publish ``coros.unlink_requested`` so a durable worker runs the unlink.

    Args:
        user_id: The user whose account to unlink.
        job_id: The job the unlink records its state against.
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
        source: Who asked for the unlink, as recorded on the event.
    """
    payload = coros_events.UnlinkRequestedPayload(user_id=user_id, job_id=job_id)
    platform_publisher.publish_committing(
        coros_events.COROS_UNLINK_REQUESTED,
        payload.model_dump(mode="json"),
        source=source,
        db=db,
        commit=commit,
        metadata={core_event_metadata.META_USER_ID: str(user_id)},
        schema_version=payload.SCHEMA_VERSION,
    )
