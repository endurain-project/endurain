"""Public activity stream endpoints."""

from fastapi import APIRouter, Request

import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_streams.dependencies as activity_streams_dependencies
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.service as activity_streams_service

router = APIRouter()


@router.get(
    "/streams",
    response_model=activity_streams_schema.ActivitySamplesRead,
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def read_public_activity_streams(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    db: core_dependencies.DbSession,
    max_points: activity_streams_dependencies.PublicMaxPoints = activity_streams_dependencies.PUBLIC_DEFAULT_MAX_POINTS,
) -> activity_streams_schema.ActivitySamplesRead:
    """Get the streams of a publicly shared activity: its samples on one timeline, a list per channel.

    The shape and `max_points` are those of the authenticated route, except that an omitted `max_points` is 2000, not
    10000, and the zones and `decoupling_percent` count every sample. A channel the owner hides, its zones and a
    decoupling made from it are `null`, and the zones that remain have no bounds: `low` and `high` are `null` in every
    zone. The activity is `404` when it is not public, public links are disabled or it does not exist,
    indistinguishably, since this endpoint is unauthenticated. With `detail_locked` true it is served as one without
    samples, as on the authenticated route.
    """
    return activity_streams_service.get_public_activity_streams(activity_id, db, max_points=max_points)
