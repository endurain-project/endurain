"""The activity-thumbnail operations the thumbnail colours data migration needs, and nothing else.

Imported only by ``app/migrations``. Each operation opens its own session.
"""

import uuid

import jasil.providers as platform_providers

import core.database as core_database
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_thumbnail.service as activity_thumbnail_service


def count_thumbnails_after(after: uuid.UUID | None) -> int:
    """Count the activities that have a thumbnail, in id order after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.

    Returns:
        The number of such activities.
    """
    with core_database.SessionLocal() as db:
        return activity_integration.count_activities_with_thumbnail_after(after, db)


def list_activity_ids_with_thumbnail_after(after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """List the activities that have a thumbnail, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: The most ids to return.

    Returns:
        The activity ids.
    """
    with core_database.SessionLocal() as db:
        return [ref.id for ref in activity_integration.list_activities_with_thumbnail(db, after_id=after, limit=limit)]


def rerender_thumbnail(activity_id: uuid.UUID, storage: platform_providers.StorageProvider) -> bool:
    """Draw an activity's thumbnail again from its current route, replacing the stored one in place.

    Args:
        activity_id: The activity.
        storage: The blob-storage provider.

    Returns:
        Whether a thumbnail was stored; ``False`` when the render was skipped (the route is gone, or the tile source
        needs a key), which leaves the stored thumbnail as it was.

    Raises:
        ServiceUnavailableError: When the tile server did not serve every tile.
        ProcessingError: When the render was attempted and failed otherwise.
    """
    with core_database.SessionLocal() as db:
        return activity_thumbnail_service.render_thumbnail(activity_id, None, storage, db) is not None
