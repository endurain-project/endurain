"""FastAPI router for health water intake endpoints.

This module defines the API endpoints for managing water intake
records, including CRUD operations with pagination and filtering.
"""

from typing import Annotated

from fastapi import (
    APIRouter,
    Query,
    Request,
    Response,
    Security,
    status,
)

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.etag as core_etag
import core.idempotency as core_idempotency
import core.location as core_location
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.health.constants as health_constants
import modules.health.health_data_sources.dependencies as health_data_sources_dependencies
import modules.health.health_water.schema as health_water_schema
import modules.health.health_water.service as health_water_service
import modules.health.schema as health_schema

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=core_pagination.Page[health_water_schema.HealthWaterRead],
    dependencies=[
        Security(
            auth_dependencies.check_scopes,
            scopes=["health:read"],
        )
    ],
)
def read_health_water_all_pagination(
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ListPage,
    date_range: core_date_range.DateRangeQuery,
    interval: Annotated[
        health_constants.Interval | None,
        Query(description="Look back from today over this interval; ignored when `start_date` or `end_date` is given"),
    ] = None,
) -> core_pagination.Page[health_water_schema.HealthWaterRead]:
    """Retrieve paginated water intake records for the user.

    One page of every source's records, newest first, optionally limited to an interval. A date appears once per
    data source that has a record for it; `GET /health/water/days` groups them by day. Access is restricted to users
    with the 'health:read' scope.
    """
    return health_water_service.list_health_water(
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
        interval=interval,
        date_range=date_range,
    )


@router.get(
    "/days",
    response_model=core_pagination.Page[health_schema.HealthDayRead[health_water_schema.HealthWaterRead]],
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_health_water_days(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ListPage,
    date_range: core_date_range.DateRangeQuery,
    interval: Annotated[
        health_constants.Interval | None,
        Query(description="Look back from today over this interval; ignored when `start_date` or `end_date` is given"),
    ] = None,
) -> core_pagination.Page[health_schema.HealthDayRead[health_water_schema.HealthWaterRead]]:
    """Retrieve the authenticated user's water intake by day, newest first.

    One item per date, with every source's record in your order of data sources; the first is the day's value.
    `total` counts days. Access is restricted to users with the 'health:read' scope.
    """
    return health_water_service.list_health_water_days(
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
        interval=interval,
        date_range=date_range,
    )


@router.get(
    "/chart",
    response_model=health_schema.HealthChartSeries,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_health_water_chart(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    date_range: core_date_range.DateRangeQuery,
    interval: Annotated[
        health_constants.Interval,
        Query(
            description="Interval to chart, looking back from today; ignored when `start_date` or `end_date` is given"
        ),
    ] = health_constants.Interval.LAST_7_DAYS,
) -> health_schema.HealthChartSeries:
    """Chart the authenticated user's water intake over an interval.

    One aggregated point per day, week or month depending on the interval, so the response stays small
    however long the history. A day counts once, with the value of the first source in your order. Access is
    restricted to users with the 'health:read' scope.
    """
    return health_water_service.get_health_water_chart(token_user_id, interval, db, date_range=date_range)


@router.get(
    "/{health_water_id}",
    response_model=health_water_schema.HealthWaterRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def read_health_water_by_id(
    health_water_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_water_schema.HealthWaterRead:
    """Retrieve one of the authenticated user's water records; its ``ETag`` is the version for ``If-Match``."""
    record = health_water_service.get_health_water(token_user_id, health_water_id, db)
    core_etag.set_etag(response, record.version)
    return record


@router.post(
    "",
    response_model=health_water_schema.HealthWaterRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Security(
            auth_dependencies.check_scopes,
            scopes=["health:write"],
        ),
        core_idempotency.Idempotent,
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def create_health_water(
    request: Request,
    health_water: health_water_schema.HealthWaterCreate,
    writer: health_data_sources_dependencies.HealthWriter,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_water_schema.HealthWaterRead:
    """Record a water intake for the user's day.

    The record belongs to your credential's data source: `manual` for a session, the key's own `client` source for an
    API key. A date that source already has a record for is answered with a 409; change it with ``PATCH /{id}``.
    The amount is that source's total for the day, not an intake to add to it.
    """
    created = health_water_service.create_health_water(writer, health_water, db)
    core_location.set_location(response, request, "read_health_water_by_id", health_water_id=created.id)
    core_etag.set_etag(response, created.version)
    return created


@router.patch(
    "/{health_water_id}",
    response_model=health_water_schema.HealthWaterRead,
    dependencies=[
        Security(
            auth_dependencies.check_scopes,
            scopes=["health:write"],
        )
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_health_water(
    request: Request,
    health_water_id: core_dependencies.UuidId,
    health_water: health_water_schema.HealthWaterUpdate,
    writer: health_data_sources_dependencies.HealthWriter,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> health_water_schema.HealthWaterRead:
    """Edit an existing water intake record.

    A credential changes only the records of its own data source; a record of another source answers 403. Requires
    'health:write' scope for authorization.
    """
    updated = health_water_service.edit_health_water(writer, health_water_id, health_water, db, if_match=if_match)
    core_etag.set_etag(response, updated.version)
    return updated


@router.delete(
    "/{health_water_id}",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        Security(
            auth_dependencies.check_scopes,
            scopes=["health:write"],
        )
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_health_water(
    request: Request,
    health_water_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    if_match: core_dependencies.IfMatch,
    db: core_dependencies.DbSession,
) -> None:
    """Delete a water intake record of the authenticated user, whichever data source wrote it."""
    health_water_service.delete_health_water(token_user_id, health_water_id, db, if_match=if_match)
