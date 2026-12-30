"""FastAPI router for the sources of health data."""

from fastapi import APIRouter, Request, Response, Security

import core.dependencies as core_dependencies
import core.etag as core_etag
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_data_sources.schema as health_data_sources_schema
import modules.health.health_data_sources.service as health_data_sources_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=core_pagination.Page[health_data_sources_schema.HealthDataSourceRead],
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def list_health_data_sources(
    token_user_id: auth_dependencies.CurrentUserId,
    page: core_pagination.ListPage,
    db: core_dependencies.DbSession,
) -> core_pagination.Page[health_data_sources_schema.HealthDataSourceRead]:
    """Retrieve one page of the authenticated user's health data sources, oldest first.

    A source is who writes your health records: you, in Endurain's own apps (`manual`), the sync of a provider
    (`provider`), or another app or an API key (`client`). An app or a key gets its source with the first record it
    writes, and one more for each app it says it read data from.
    """
    return health_data_sources_service.list_sources(token_user_id, page, db)


@router.get(
    "/priorities",
    response_model=core_pagination.Page[health_data_sources_schema.HealthSourcePriorityRead],
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def list_health_source_priorities(
    token_user_id: auth_dependencies.CurrentUserId,
    page: core_pagination.ListPage,
    db: core_dependencies.DbSession,
) -> core_pagination.Page[health_data_sources_schema.HealthSourcePriorityRead]:
    """Retrieve the order of the authenticated user's data sources, one entry per metric.

    When a day has records from more than one source, the first source in the order that has one gives the day's value.
    """
    return health_data_sources_service.list_priorities(token_user_id, page, db)


@router.get(
    "/priorities/{metric}",
    response_model=health_data_sources_schema.HealthSourcePriorityRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def get_health_source_priority(
    metric: health_data_sources_constants.HealthMetric,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_data_sources_schema.HealthSourcePriorityRead:
    """Retrieve the order of your data sources for one metric; its ``ETag`` is the version for ``If-Match``."""
    priority = health_data_sources_service.get_priority(token_user_id, metric, db)
    core_etag.set_etag(response, priority.version)
    return priority


@router.put(
    "/priorities/{metric}",
    response_model=health_data_sources_schema.HealthSourcePriorityRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def replace_health_source_priority(
    request: Request,
    metric: health_data_sources_constants.HealthMetric,
    priority: health_data_sources_schema.HealthSourcePriorityReplace,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> health_data_sources_schema.HealthSourcePriorityRead:
    """Replace the order of your data sources for one metric.

    The order applies to past days too. A source you leave out follows the ones you list, in the default order: manual,
    then providers, then apps and API keys, each by age. An empty list restores the default order. An id that is not
    one of your sources answers 400.
    """
    replaced = health_data_sources_service.replace_priority(token_user_id, metric, priority, db, if_match=if_match)
    core_etag.set_etag(response, replaced.version)
    return replaced


@router.get(
    "/{data_source_id}",
    response_model=health_data_sources_schema.HealthDataSourceRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:read"])],
)
def get_health_data_source(
    data_source_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> health_data_sources_schema.HealthDataSourceRead:
    """Retrieve one of the authenticated user's data sources; its ``ETag`` is the version for ``If-Match``."""
    source = health_data_sources_service.get_source(token_user_id, data_source_id, db)
    core_etag.set_etag(response, source.version)
    return source


@router.patch(
    "/{data_source_id}",
    response_model=health_data_sources_schema.HealthDataSourceRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_health_data_source(
    request: Request,
    data_source_id: core_dependencies.UuidId,
    changes: health_data_sources_schema.HealthDataSourceUpdate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> health_data_sources_schema.HealthDataSourceRead:
    """Rename the data source of an app or an API key, or change the key that writes with it.

    Give a replaced key's source the new key, so its records continue in one source. A key another source has moves to
    this one, unless they hold the data of different origin apps. The manual source and a provider's cannot be changed
    and answer 400, as do a key that is not yours and a key for the source of an app.
    """
    updated = health_data_sources_service.edit_source(token_user_id, data_source_id, changes, db, if_match=if_match)
    core_etag.set_etag(response, updated.version)
    return updated
