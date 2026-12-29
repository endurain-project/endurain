"""Garmin Connect routes: account linking, MFA, activity, gear and health sync, and fetching an activity file again."""

from fastapi import APIRouter, Request, Response, Security, status

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.location as core_location
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.auth.dependencies as auth_dependencies
import modules.auth.schema as auth_schema
import modules.health.health_ingestion.constants as health_ingestion_constants
import modules.health.health_ingestion.schema as health_ingestion_schema
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.dependencies as garmin_dependencies
import modules.integrations.garmin.link_service as garmin_link_service
import modules.integrations.garmin.schema as garmin_schema
import modules.integrations.garmin.service as garmin_service
import modules.integrations.garmin.sync_service as garmin_sync_service

router = APIRouter()


@router.post(
    "/link",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=garmin_schema.GarminLinkStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def garminconnect_link(
    request: Request,
    response: Response,
    garmin_user: garmin_schema.GarminLogin,
    token_user_id: auth_dependencies.CurrentUserId,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    mfa_codes: garmin_dependencies.GarminMFACodeStoreDep,
    link_states: garmin_dependencies.GarminLinkStateStoreDep,
    db: core_dependencies.DbSession,
) -> garmin_schema.GarminLinkStatus:
    """Start linking a Garmin Connect account after the step-up in `step_up`, and return at once.

    It needs a signed-in session: an API key cannot step up. The login runs in the background. Poll
    ``GET /jobs/{job_id}``: when it reports ``mfa_required``, submit the code to ``POST /garmin/mfa`` and keep
    polling until it reports ``succeeded`` or ``failed``. A second request while one is running is answered 409 with
    a ``Content-Location`` naming that job.
    """
    link_status = garmin_link_service.start_link(token_user_id, garmin_user, verify_step_up, mfa_codes, link_states, db)
    core_location.set_job_location(response, request, link_status.id, garmin_constants.LINK_POLL_SECONDS)
    return link_status


@router.post(
    "/link/api-key",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=garmin_schema.GarminLinkStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def garminconnect_link_api_key(
    request: Request,
    response: Response,
    api_key_link: garmin_schema.GarminApiKeyLink,
    token_user_id: auth_dependencies.CurrentUserId,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    link_states: garmin_dependencies.GarminLinkStateStoreDep,
    db: core_dependencies.DbSession,
) -> garmin_schema.GarminLinkStatus:
    """Start linking a Garmin Connect account with a personal API key after the step-up in `step_up`.

    It needs a signed-in session: an API key cannot step up. The key is exchanged with Garmin Connect in the
    background and stored encrypted once Garmin Connect accepts it. Poll ``GET /jobs/{job_id}`` until it reports
    ``succeeded`` or ``failed``; a refused key fails with ``error_code`` ``invalid_api_key``. A second request
    while a link is running is answered 409 with a ``Content-Location`` naming that job. An account linked with a
    key syncs activities and health data but no gear.
    """
    link_status = garmin_link_service.start_api_key_link(token_user_id, api_key_link, verify_step_up, link_states, db)
    core_location.set_job_location(response, request, link_status.id, garmin_constants.LINK_POLL_SECONDS)
    return link_status


@router.post(
    "/mfa",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def garminconnect_mfa_code(
    request: Request,
    mfa_request: garmin_schema.MFARequest,
    token_user_id: auth_dependencies.CurrentUserId,
    mfa_codes: garmin_dependencies.GarminMFACodeStoreDep,
    link_states: garmin_dependencies.GarminLinkStateStoreDep,
) -> None:
    """Hand the MFA code to the Garmin Connect login waiting for it."""
    garmin_link_service.submit_mfa_code(token_user_id, mfa_request.mfa_code, mfa_codes, link_states)


@router.post(
    "/activities",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def garminconnect_retrieve_activities_days(
    request: Request,
    response: Response,
    sync_range: core_date_range.SyncDateRangeQuery,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a Garmin Connect sync of an explicit date range.

    Returns ``202`` with a job handle; poll ``GET /jobs/{job_id}``
    for the outcome. The range is fetched by a background job, never on this
    request or an API worker thread. A second range while one is still open for the same user and provider is
    answered 409 with a ``Content-Location`` naming the open job.
    """
    job = garmin_sync_service.request_activities_sync(
        token_user_id, sync_range.start_date, sync_range.end_date, storage, db
    )
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.post(
    "/activities/{activity_id}/refetch-file",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=garmin_schema.GarminSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def garminconnect_refetch_activity_file(
    request: Request,
    response: Response,
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sync_states: garmin_dependencies.GarminSyncStateStoreDep,
    rate_limits: garmin_dependencies.GarminRateLimitStoreDep,
) -> garmin_schema.GarminSyncStatus:
    """Queue fetching the original file of one of your Garmin Connect activities again; a background job runs it.

    For an activity whose original file is missing: one synced before files were kept, the legs of a multisport
    activity synced on their own before v0.22, which are regrouped under one multisport activity that keeps the file,
    or a file gone from the server's storage (its download answers 404 with `original-file-missing`). An activity that
    still has its file is left as it is. Poll `GET /jobs/{job_id}`: `succeeded` once the activity has its file,
    `failed` when Garmin Connect is not linked or served no file that records the activity. Answers 404 for an
    activity of another user, and 409 for a multisport leg (its file is the multisport activity's), an activity not
    synced from Garmin Connect, a server that keeps no original files, and while another refetch is pending.
    """
    sync = garmin_sync_service.request_activity_file_refetch(token_user_id, activity_id, sync_states, rate_limits, db)
    core_location.set_job_location(response, request, sync.id, garmin_constants.SYNC_POLL_SECONDS)
    return sync


@router.post(
    "/gear",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=garmin_schema.GarminSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["gears:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def garminconnect_retrieve_gear(
    request: Request,
    response: Response,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sync_states: garmin_dependencies.GarminSyncStateStoreDep,
    rate_limits: garmin_dependencies.GarminRateLimitStoreDep,
) -> garmin_schema.GarminSyncStatus:
    """Queue a sync of the user's Garmin Connect gear; a background job runs it.

    Poll ``GET /jobs/{job_id}`` for the outcome. A second request while one is
    pending is answered 409.
    """
    sync = garmin_sync_service.request_gear_sync(token_user_id, sync_states, rate_limits, db)
    core_location.set_job_location(response, request, sync.id, garmin_constants.SYNC_POLL_SECONDS)
    return sync


@router.post(
    "/health",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=health_ingestion_schema.HealthSyncStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["health:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def garminconnect_retrieve_health_days(
    request: Request,
    response: Response,
    sync_range: core_date_range.SyncDateRangeQuery,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    state: core_dependencies.PlatformState,
) -> health_ingestion_schema.HealthSyncStatus:
    """Queue a sync of the user's Garmin Connect health data for a date range.

    A background job runs it; the range may start no earlier than 2000-01-01, or 30 days ago for an
    account that may not import in bulk, and may not end in the future. Poll ``GET /jobs/{job_id}``
    for the outcome. A second request while one is pending is answered 409.
    """
    sync = garmin_sync_service.request_health_sync(token_user_id, sync_range.start_date, sync_range.end_date, state, db)
    core_location.set_job_location(response, request, sync.id, health_ingestion_constants.SYNC_POLL_SECONDS)
    return sync


@router.post(
    "/unlink",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:integrations"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def garminconnect_unlink(
    request: Request,
    body: auth_schema.StepUpRequest,
    token_user_id: auth_dependencies.CurrentUserId,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    db: core_dependencies.DbSession,
) -> None:
    """Unlink the user's Garmin Connect account after the user's step-up verification.

    It needs a signed-in session: an API key cannot step up.
    """
    garmin_service.unlink_account(token_user_id, body.step_up, verify_step_up, db)
