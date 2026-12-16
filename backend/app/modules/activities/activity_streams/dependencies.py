"""Typed request parameters for the activity stream routers."""

from typing import Annotated, Final

from fastapi import Depends, Query
from fastapi.exceptions import RequestValidationError

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.heatmap as activity_streams_heatmap

#: The most samples a client may ask for, and what the authenticated route returns when it does not say: one response
#: never carries every sample of a long activity.
MAX_POINTS: Final = 10000

#: The most samples a client wants back; the activity's samples are averaged into that many equal-time buckets.
MaxPoints = Annotated[
    int,
    Query(
        ge=2,
        le=MAX_POINTS,
        description=(
            "The most samples to return. A longer activity is averaged over this many equal-time buckets; "
            f"omitted, {MAX_POINTS}"
        ),
    ),
]

#: The most samples the public route returns when the caller does not say: it is unauthenticated, so it serves fewer
#: than the authenticated route.
PUBLIC_DEFAULT_MAX_POINTS: Final = 2000

#: The public route's ``max_points``, with a lower default.
PublicMaxPoints = Annotated[
    int,
    Query(
        ge=2,
        le=MAX_POINTS,
        description=(
            "The most samples to return. A longer activity is averaged over this many equal-time buckets; "
            f"omitted, {PUBLIC_DEFAULT_MAX_POINTS}"
        ),
    ),
]


_LATITUDE_LIMIT = activity_streams_constants.HEATMAP_MAX_LATITUDE


def _refuse(field: str, message: str, value: float) -> RequestValidationError:
    """Build the 422 of a viewport query parameter.

    Args:
        field: The query parameter.
        message: What is wrong with it.
        value: The value the client sent.

    Returns:
        The error to raise.
    """
    return RequestValidationError([{"type": "value_error", "loc": ("query", field), "msg": message, "input": value}])


def get_heatmap_viewport(
    zoom: Annotated[
        int, Query(ge=0, le=activity_streams_constants.HEATMAP_MAX_ZOOM, description="The map zoom of the viewport")
    ],
    west: Annotated[float, Query(ge=-180, le=180, description="Western edge of the viewport, in degrees")],
    south: Annotated[
        float, Query(ge=-_LATITUDE_LIMIT, le=_LATITUDE_LIMIT, description="Southern edge of the viewport, in degrees")
    ],
    east: Annotated[float, Query(ge=-180, le=180, description="Eastern edge of the viewport, in degrees")],
    north: Annotated[
        float, Query(ge=-_LATITUDE_LIMIT, le=_LATITUDE_LIMIT, description="Northern edge of the viewport, in degrees")
    ],
) -> activity_streams_contracts.HeatmapViewport:
    """Resolve the map viewport a heatmap is asked for.

    Args:
        zoom: The map zoom.
        west: Western edge, in degrees of longitude.
        south: Southern edge, in degrees of latitude.
        east: Eastern edge, in degrees of longitude.
        north: Northern edge, in degrees of latitude.

    Returns:
        The viewport.

    Raises:
        RequestValidationError: When ``east`` is not east of ``west``, ``north`` is not north of ``south``, or the
            viewport is wider or taller than ``HEATMAP_MAX_VIEWPORT_PX`` screen pixels at ``zoom`` (422).
    """
    if east <= west:
        raise _refuse("east", "east must be east of west", east)
    if north <= south:
        raise _refuse("north", "north must be north of south", north)
    left, bottom = activity_streams_heatmap.project(south, west)
    right, top = activity_streams_heatmap.project(north, east)
    map_size = activity_streams_heatmap.map_size_px(zoom)
    limit = activity_streams_constants.HEATMAP_MAX_VIEWPORT_PX
    if (right - left) * map_size > limit:
        raise _refuse("east", f"the viewport is wider than {limit} pixels at this zoom", east)
    if (bottom - top) * map_size > limit:
        raise _refuse("north", f"the viewport is taller than {limit} pixels at this zoom", north)
    return activity_streams_contracts.HeatmapViewport(zoom=zoom, west=west, south=south, east=east, north=north)


#: The map viewport of a heatmap read, declared as ``viewport: activity_streams_dependencies.HeatmapViewport``.
HeatmapViewport = Annotated[activity_streams_contracts.HeatmapViewport, Depends(get_heatmap_viewport)]
