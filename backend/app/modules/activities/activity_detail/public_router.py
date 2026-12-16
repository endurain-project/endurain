"""Public route for the combined activity detail of a shared activity."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

import core.dependencies as core_dependencies
import core.http_cache as core_http_cache
import core.openapi_contract as core_openapi_contract
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_detail.schema as activity_detail_schema
import modules.activities.activity_detail.service as activity_detail_service

router = APIRouter()


@router.get(
    "/detail",
    response_model=activity_detail_schema.PublicActivityDetailRead,
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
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


@router.get(
    "/owner-photo",
    response_class=Response,
    responses=core_openapi_contract.binary_response("image/*", description="The owner's profile photo."),
)
@core_rate_limit.limiter.limit(core_rate_limit.PUBLIC_READ, key_func=core_rate_limit.client_network_key)
def read_public_activity_owner_photo(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    storage: core_dependencies.Storage,
    db: core_dependencies.DbSession,
    token: Annotated[str, Query(alias="t", description="Signed photo access token")],
) -> Response:
    """Serve the owner's photo of a shared activity, the URL the public detail gives as `owner.photo_path`.

    Answers 404 when the token is invalid, the activity is no longer shared, the server does not share user info
    or the owner has no photo, alike.
    """
    data, content_type = activity_detail_service.read_public_owner_photo(activity_id, token, storage, db)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": f"private, max-age={core_http_cache.SIGNED_URL_CACHE_MAX_AGE}"},
    )
