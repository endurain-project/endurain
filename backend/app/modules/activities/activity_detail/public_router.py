"""Public route for the combined activity detail of a shared activity."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_detail.schema as activity_detail_schema
import modules.activities.activity_detail.service as activity_detail_service

router = APIRouter()


@router.get(
    "/detail",
    response_model=activity_detail_schema.PublicActivityDetailRead,
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ)
def read_public_activity_detail(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    db: core_dependencies.DbSession,
) -> activity_detail_schema.PublicActivityDetailRead:
    """Return a shared activity with its laps, sets, workout steps and legs in one read.

    Answers 404 when the activity does not exist *or* is not public, so it cannot be used to
    enumerate which ids exist. A collection the owner hides is an empty page. ``owner`` is the owner's
    name and photo, or ``null`` when the server does not share user info publicly.
    """
    return activity_detail_service.get_public_activity_detail(activity_id, db)
