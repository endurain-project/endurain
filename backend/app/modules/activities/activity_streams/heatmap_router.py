"""Authenticated heatmap endpoint: the activity routes the caller may see as a density grid.

Mounted under ``/activities/heatmap``, before the core activities router, so ``heatmap`` is not read as an activity id.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Security

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_streams.dependencies as activity_streams_dependencies
import modules.activities.activity_streams.schema as activity_streams_schema
import modules.activities.activity_streams.service as activity_streams_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.get(
    "",
    response_model=activity_streams_schema.HeatmapRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.MAP_READ)
def read_activity_heatmap(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    viewport: activity_streams_dependencies.HeatmapViewport,
    date_range: core_date_range.DateRangeQuery,
    activity_types: activity_dependencies.ActivityTypesFilter = None,
    scope: Annotated[
        activity_constants.HeatmapScope,
        Query(
            description=(
                "`mine` adds up the caller's own activities; `visible` also adds the activities of other users whose "
                "map the caller may see"
            )
        ),
    ] = activity_constants.HeatmapScope.MINE,
) -> activity_streams_schema.HeatmapRead:
    """Aggregate activity routes into a density grid for one map viewport.

    The viewport is a Web Mercator map view: `zoom` and its edges in degrees. It is divided into square cells of
    `cell_size_px` screen pixels, aligned with the map tiles of that zoom, so a cell stays put when the map pans. A cell
    is 8 pixels wide up to zoom 16; above it the cells of zoom 16 are returned, as smaller ones would be finer than GPS
    positions are. Each cell with a route through it carries its centre and `count`, the number of activities whose
    route passes through it; an activity that passes a cell several times counts once. `bounds` is the
    box holding every matching route, whatever the viewport, and is `null` when no matching activity has one.

    Only the caller's own activities count unless `scope` is `visible`, which also counts the public activities of every
    user and the followers-only ones of the users the caller follows. The answer never says whose activities a cell
    counts. An activity of another user is left out when its map is hidden, when its start time is hidden and a date is
    given, when only its owner may see it because its data is live Strava data, and when its owner is inactive or awaits
    approval. Legs of multisport activities are included. Hidden activities and virtual ones (virtual run, virtual ride)
    never count. A `type` keeps an activity of that type and every leg of a multisport
    activity of that type; `start_date` and `end_date` are evaluated in each activity's own timezone. A viewport cannot
    cross the antimeridian (`east` must be greater than `west`) and is `422` when it is wider or taller than 8192 pixels
    at its zoom.
    """
    return activity_streams_service.get_heatmap(
        token_user_id,
        viewport,
        db,
        scope=scope,
        activity_types=activity_types,
        start_date=date_range.start_date,
        end_date=date_range.end_date,
    )
