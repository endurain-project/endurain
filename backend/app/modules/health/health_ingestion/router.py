"""The route an app or an API key imports health data with."""

from fastapi import APIRouter, Request, Security

import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.health.health_data_sources.dependencies as health_data_sources_dependencies
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.health.health_ingestion.service as health_ingestion_service

router = APIRouter()


@router.post(
    "/import",
    response_model=health_ingestion_schema.HealthImportRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def import_health(
    request: Request,
    batch: health_ingestion_schema.HealthImportRequest,
    writer: health_data_sources_dependencies.HealthWriter,
    db: core_dependencies.DbSession,
) -> health_ingestion_schema.HealthImportRead:
    """Import sleep, steps, weight and water for up to 31 days, as the data source of your app or API key.

    A day your data source already has takes the fields you send and keeps the ones you leave out, so you can send the
    same batch again. It takes no `If-Match`: the last batch received wins. One record that cannot be stored refuses the
    whole batch, and a `400` names it in `record`. The web app and a session that names no app are refused with
    `app-identity-required`: name your app when you sign in, or use an API key. The answer counts records and holds none
    of their values. Access is restricted to users with the 'health:write' scope.
    """
    return health_ingestion_service.import_batch(writer, batch, db)
