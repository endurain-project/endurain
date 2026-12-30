"""Strava routes: account linking, activity and gear sync, and gear and component CSV import."""

from functools import partial
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, Security, UploadFile, status

import core.cache_control as core_cache_control
import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.file_uploads as core_file_uploads
import core.location as core_location
import core.middleware_body_limit as core_middleware_body_limit
import core.openapi_contract as core_openapi_contract
import core.rate_limit as core_rate_limit
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.auth.dependencies as auth_dependencies
import modules.auth.schema as auth_schema
import modules.gears.gear.schema as gears_schema
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.dependencies as strava_dependencies
import modules.integrations.strava.gear_service as strava_gear_service
import modules.integrations.strava.link_service as strava_link_service
import modules.integrations.strava.schema as strava_schema
import modules.integrations.strava.service as strava_service
import modules.integrations.strava.sync_service as strava_sync_service

# Define the API router
router = APIRouter()


@router.post(
    "/link",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=strava_schema.StravaSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def strava_link(
    request: Request,
    response: Response,
    link: strava_schema.StravaLinkRequest,
    token_user_id: auth_dependencies.CurrentUserId,
    oauth_states: strava_dependencies.StravaOAuthStateStoreDep,
    sync_states: strava_dependencies.StravaSyncStateStoreDep,
) -> strava_schema.StravaSyncStatus:
    """Queue the exchange of a Strava authorization code for tokens.

    Send the ``state``, ``code`` and ``scope`` Strava put on the callback. ``scope`` is the comma-separated
    list of permissions the user granted; a link whose grant lacks ``read``, ``profile:read_all`` or
    ``activity:read_all`` is refused with 400 and ``urn:endurain:error:provider-scope-insufficient`` before
    the code is exchanged. Poll ``GET /jobs/{job_id}`` for the outcome. A second request while one is
    pending is answered 409.
    """
    sync = strava_link_service.start_link(token_user_id, link, oauth_states, sync_states)
    core_location.set_job_location(
        response, request, sync.id, strava_constants.SYNC_POLL_SECONDS[strava_constants.SyncKind.LINK]
    )
    return sync


@router.post(
    "/activities",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def strava_retrieve_activities_days(
    request: Request,
    response: Response,
    sync_range: core_date_range.SyncDateRangeQuery,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a Strava sync of an explicit date range.

    Returns ``202`` with a job handle; poll ``GET /jobs/{job_id}``
    for the outcome. The range is fetched by a background job, never on this
    request or an API worker thread. A second range while one is still open for the same user and provider is
    answered 409 with a ``Content-Location`` naming the open job.
    """
    job = strava_sync_service.request_activities_sync(
        token_user_id, sync_range.start_date, sync_range.end_date, storage, db
    )
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.post(
    "/gear",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=strava_schema.StravaSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["gears:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def strava_retrieve_gear(
    request: Request,
    response: Response,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sync_states: strava_dependencies.StravaSyncStateStoreDep,
    rate_limits: strava_dependencies.StravaRateLimitStoreDep,
) -> strava_schema.StravaSyncStatus:
    """Queue a sync of the user's Strava gear; a background job runs it.

    Poll ``GET /jobs/{job_id}`` for the outcome. A second request while one is
    pending is answered 409. When Strava rate limits the application the job waits: it reads
    ``queued`` with ``retry_after`` and runs again then.
    """
    sync = strava_sync_service.request_gear_sync(token_user_id, sync_states, rate_limits, db)
    core_location.set_job_location(
        response, request, sync.id, strava_constants.SYNC_POLL_SECONDS[strava_constants.SyncKind.GEAR]
    )
    return sync


@router.post(
    "/import/gear",
    response_model=strava_schema.StravaGearImportResult,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["gears:write"])],
    openapi_extra=core_middleware_body_limit.upload_limit(strava_constants.GEAR_CSV_MAX_BYTES),
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def import_gear_from_strava_export(
    request: Request,
    file: UploadFile,
    gear_type: Annotated[strava_schema.StravaGearImportType, Query(description="Which Strava export file is uploaded")],
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> strava_schema.StravaGearImportResult:
    """Create the gear listed in an uploaded Strava ``bikes.csv`` or ``shoes.csv``; report the created and skipped."""
    save_csv = partial(core_file_uploads.save_text_upload_sync, file, max_bytes=strava_constants.GEAR_CSV_MAX_BYTES)
    return strava_gear_service.import_gear(save_csv, token_user_id, gears_schema.GearType[gear_type.name], db)


@router.post(
    "/import/components",
    response_model=strava_schema.StravaComponentImportResult,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["gears:write"])],
    openapi_extra=core_middleware_body_limit.upload_limit(strava_constants.GEAR_CSV_MAX_BYTES),
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def import_components_from_strava_export(
    request: Request,
    file: UploadFile,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> strava_schema.StravaComponentImportResult:
    """Create the bike components listed in an uploaded Strava ``components.csv``; report the created and skipped.

    A row names a bike by its nickname and a Strava component type. It is skipped when the bike is not one of
    yours (or two bikes have that name), when Endurain has no equivalent of the type, or when the bike already has
    a component of that type, brand and model. A component is dated the day it is imported.
    """
    save_csv = partial(core_file_uploads.save_text_upload_sync, file, max_bytes=strava_constants.GEAR_CSV_MAX_BYTES)
    return strava_gear_service.import_components(save_csv, token_user_id, db)


@router.post(
    "/state",
    status_code=status.HTTP_201_CREATED,
    response_model=strava_schema.StravaState,
    responses={201: {"headers": core_openapi_contract.NO_STORE_RESPONSE_HEADERS}},
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def strava_begin_state(
    request: Request,
    response: Response,
    credentials: strava_schema.StravaClientCredentials,
    token_user_id: auth_dependencies.CurrentUserId,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    oauth_states: strava_dependencies.StravaOAuthStateStoreDep,
    db: core_dependencies.DbSession,
) -> strava_schema.StravaState:
    """Issue the one-time state that correlates the OAuth callback with the user, after the step-up in `step_up`.

    The Strava application's client id and secret are held with the state and stored only when `POST /strava/link`
    completes, together with the tokens issued through them, so a sign-in the user abandons changes nothing. Replaces
    any state the user issued earlier. It needs a signed-in session: an API key cannot step up.
    """
    core_cache_control.set_no_store(response)
    return strava_schema.StravaState(
        state=strava_service.begin_state(token_user_id, credentials, verify_step_up, oauth_states, db)
    )


@router.post(
    "/unlink",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=strava_schema.StravaSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def strava_unlink(
    request: Request,
    response: Response,
    body: auth_schema.StepUpRequest,
    token_user_id: auth_dependencies.CurrentUserId,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    db: core_dependencies.DbSession,
    sync_states: strava_dependencies.StravaSyncStateStoreDep,
    rate_limits: strava_dependencies.StravaRateLimitStoreDep,
) -> strava_schema.StravaSyncStatus:
    """Queue the disconnection of the user's Strava account after the user's step-up verification; a job runs it.

    The job revokes the authorization with Strava and deletes the activities and gear
    imported from it. It needs a signed-in session: an API key cannot step up. Poll
    ``GET /jobs/{job_id}`` for the outcome. When Strava rate limits the application the job waits: it reads
    ``queued`` with ``retry_after`` and runs again then. The account stays linked until it runs. A request while a link
    or an unlink is pending is answered 409.
    """
    sync = strava_sync_service.request_unlink(token_user_id, body.step_up, verify_step_up, sync_states, rate_limits, db)
    core_location.set_job_location(
        response, request, sync.id, strava_constants.SYNC_POLL_SECONDS[strava_constants.SyncKind.UNLINK]
    )
    return sync
