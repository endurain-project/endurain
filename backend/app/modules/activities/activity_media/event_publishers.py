"""Publish the activity-media domain events through the platform publish facade."""

from collections.abc import Callable

import jasil.publisher as platform_publisher
from sqlalchemy.orm import Session

import modules.activities.activity_media.events as activity_media_events


def publish_webp_conversion_requested(db: Session, *, commit: Callable[[], None], event_id: str | None = None) -> None:
    """Publish ``activity_media.webp_conversion_requested`` so a pass converts the photos that are due.

    Args:
        db: The session to stage the event on.
        commit: Zero-arg commit callable that ends the caller's transaction.
        event_id: The request's id; a request published again under the same id queues nothing more. ``None`` for a
            request that must always run.
    """
    payload = activity_media_events.WebpConversionRequestedPayload()
    platform_publisher.publish_committing(
        activity_media_events.WEBP_CONVERSION_REQUESTED,
        payload.model_dump(mode="json"),
        source="activity_media:webp_conversion",
        db=db,
        commit=commit,
        schema_version=payload.SCHEMA_VERSION,
        event_id=event_id,
    )
