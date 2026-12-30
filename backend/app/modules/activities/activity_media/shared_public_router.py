"""Public (unauthenticated) routes for the photos of a shared activity."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_media.schema as activity_media_schema
import modules.activities.activity_media.service as activity_media_service

router = APIRouter()


@router.get(
    "/media",
    response_model=activity_media_schema.ActivityMediaPage,
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def list_public_activity_media(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_media_schema.ActivityMediaPage:
    """Return one page of the photos of an activity exposed via shareable link.

    The page is empty when the activity has no photos or hides them. Where a photo was taken is null
    while the activity hides its map or location or is older than the days its owner's account sees in
    detail, and when it was taken while it hides its start time.
    """
    return activity_media_service.list_public_activity_media(
        activity_id, db, page_number=page.page_number, num_records=page.num_records
    )
