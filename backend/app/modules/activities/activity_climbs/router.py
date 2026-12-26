"""Authenticated routes for activity climbs."""

from fastapi import APIRouter, Security

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_climbs.service as activity_climbs_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.get(
    "/climbs",
    response_model=activity_climbs_schema.ActivityClimbsPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def list_activity_climbs(
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_climbs_schema.ActivityClimbsPage:
    """Return one page of the activity's climbs, with the matching total."""
    return activity_climbs_service.list_activity_climbs(
        activity_id,
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
    )
