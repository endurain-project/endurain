"""Public (unauthenticated) routes for activity climbs."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_climbs.service as activity_climbs_service

router = APIRouter()


@router.get(
    "/climbs",
    response_model=activity_climbs_schema.ActivityClimbsPage,
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def list_public_activity_climbs(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_climbs_schema.ActivityClimbsPage:
    """Return one page of a publicly shared activity's climbs."""
    return activity_climbs_service.list_public_activity_climbs(
        activity_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
    )
