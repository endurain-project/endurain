"""Public (unauthenticated) routes for activity lengths."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_lengths.service as activity_lengths_service

router = APIRouter()


@router.get(
    "/lengths",
    response_model=activity_lengths_schema.ActivityLengthsPage,
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def list_public_activity_lengths(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_lengths_schema.ActivityLengthsPage:
    """Return one page of a publicly shared activity's lengths."""
    return activity_lengths_service.list_public_activity_lengths(
        activity_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
    )
