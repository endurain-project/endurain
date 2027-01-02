"""Public operations on activity thumbnails, for other modules."""

import uuid
from collections.abc import Mapping
from datetime import datetime

from sqlalchemy.orm import Session

import modules.activities.activity_thumbnail.service as activity_thumbnail_service
import modules.activities.activity_thumbnail.signing as activity_thumbnail_signing


def thumbnail_url(key: str | None, activity_id: uuid.UUID, *, rendered_at: datetime | None = None) -> str | None:
    """Resolve a stored thumbnail key to a servable capability URL.

    Args:
        key: The stored thumbnail key, or None.
        activity_id: ID of the activity.
        rendered_at: When the current render was stored, carried as the ``v``
            cache-buster so a replaced render changes the URL. ``None`` omits it.

    Returns:
        The URL, or None when there is no thumbnail.
    """
    return activity_thumbnail_signing.thumbnail_url(key, activity_id, rendered_at=rendered_at)


def locate_on_thumbnails(
    moments: Mapping[uuid.UUID, tuple[uuid.UUID, int]], db: Session
) -> dict[uuid.UUID, tuple[float, float]]:
    """Return where on the thumbnail of several activities their athlete was at a moment of each.

    Performs no access check: only a viewer who is served the thumbnail may be told.

    Args:
        moments: For each activity with a thumbnail, the moment to find: the activity that was recording, itself or
            one of its legs, and the milliseconds from the start of that one.
        db: Database session.

    Returns:
        The share of the width from the left and of the height from the top, by activity; one whose thumbnail does not
        draw the leg that was recording is absent.
    """
    return activity_thumbnail_service.locate_on_thumbnails(moments, db)
