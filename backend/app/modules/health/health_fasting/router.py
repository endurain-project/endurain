"""FastAPI router for health fasting endpoints.

This module defines the API endpoints for managing fasting sessions,
including CRUD operations, active fast tracking, and statistics.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, Security, status

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.etag as core_etag
import core.idempotency as core_idempotency
import core.location as core_location
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.health.constants as health_constants
import modules.health.health_fasting.schema as health_fasting_schema
import modules.health.health_fasting.service as health_fasting_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=core_pagination.Page[health_fasting_schema.HealthFastingRead],
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def read_health_fasting_all_pagination(
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ListPage,
    date_range: core_date_range.DateRangeQuery,
    interval: Annotated[
        health_constants.Interval | None,
        Query(description="Look back from today over this interval; ignored when `start_date` or `end_date` is given"),
    ] = None,
) -> core_pagination.Page[health_fasting_schema.HealthFastingRead]:
    """Retrieve health fasting records for the authenticated user.

    One page of records, newest first, optionally limited to an interval. Access is
    restricted to users with the 'health:read' scope.
    """
    return health_fasting_service.list_health_fasting(
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
        interval=interval,
        date_range=date_range,
    )


@router.get(
    "/active",
    response_model=health_fasting_schema.HealthFastingRead | None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def read_active_fasting(
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_fasting_schema.HealthFastingRead | None:
    """Retrieve the active fasting session for the authenticated user."""
    active = health_fasting_service.get_active_fasting(token_user_id, db)
    if active is not None:
        core_etag.set_etag(response, active.version)
    return active


@router.get(
    "/stats",
    response_model=health_fasting_schema.HealthFastingStatsResponse,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_fasting_stats(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> health_fasting_schema.HealthFastingStatsResponse:
    """Retrieve fasting statistics for the authenticated user."""
    return health_fasting_service.get_fasting_stats(token_user_id, db)


@router.get(
    "/{health_fasting_id}",
    response_model=health_fasting_schema.HealthFastingRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def read_health_fasting_by_id(
    health_fasting_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_fasting_schema.HealthFastingRead:
    """Retrieve a specific fasting record by ID."""
    record = health_fasting_service.get_health_fasting(token_user_id, health_fasting_id, db)
    core_etag.set_etag(response, record.version)
    return record


@router.post(
    "",
    response_model=health_fasting_schema.HealthFastingRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"]), core_idempotency.Idempotent],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def create_health_fasting(
    request: Request,
    health_fasting: health_fasting_schema.HealthFastingCreate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_fasting_schema.HealthFastingRead:
    """Create a new fasting session."""
    created = health_fasting_service.create_health_fasting(token_user_id, health_fasting, db)
    core_location.set_location(response, request, "read_health_fasting_by_id", health_fasting_id=created.id)
    core_etag.set_etag(response, created.version)
    return created


@router.patch(
    "/{health_fasting_id}",
    response_model=health_fasting_schema.HealthFastingRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_health_fasting(
    request: Request,
    health_fasting_id: core_dependencies.UuidId,
    health_fasting: health_fasting_schema.HealthFastingUpdate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> health_fasting_schema.HealthFastingRead:
    """Edit an existing fasting record."""
    updated = health_fasting_service.edit_health_fasting(
        token_user_id, health_fasting_id, health_fasting, db, if_match=if_match
    )
    core_etag.set_etag(response, updated.version)
    return updated


@router.post(
    "/{health_fasting_id}/complete",
    response_model=health_fasting_schema.HealthFastingRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def complete_health_fasting(
    request: Request,
    health_fasting_id: core_dependencies.UuidId,
    complete_data: health_fasting_schema.HealthFastingComplete,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> health_fasting_schema.HealthFastingRead:
    """Complete or end a fasting session."""
    ended = health_fasting_service.complete_health_fasting(
        token_user_id, health_fasting_id, complete_data, db, if_match=if_match
    )
    core_etag.set_etag(response, ended.version)
    return ended


@router.delete(
    "/{health_fasting_id}",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_health_fasting(
    request: Request,
    health_fasting_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    if_match: core_dependencies.IfMatch,
    db: core_dependencies.DbSession,
) -> None:
    """Delete a fasting record."""
    health_fasting_service.delete_health_fasting(token_user_id, health_fasting_id, db, if_match=if_match)
