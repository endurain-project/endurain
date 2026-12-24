"""Admin routes for server settings, the login photo and the test email."""

from typing import Annotated

import jasil.providers as platform_providers
import jasil.settings as jasil_settings
from fastapi import (
    APIRouter,
    Depends,
    Request,
    Response,
    Security,
    UploadFile,
    status,
)

import core.config as core_config
import core.dependencies as core_dependencies
import core.etag as core_etag
import core.file_uploads as core_file_uploads
import core.middleware_body_limit as core_middleware_body_limit
import core.openapi_contract as core_openapi_contract
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.deployment_schema as deployment_schema
import modules.server_settings.deployment_service as deployment_service
import modules.server_settings.login_photo_service as server_settings_login_photo_service
import modules.server_settings.mail_service as server_settings_mail_service
import modules.server_settings.schema as server_settings_schema
import modules.server_settings.service as server_settings_service
import modules.server_settings.tile_service as server_settings_tile_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=server_settings_schema.ServerSettingsAdminRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:read"])],
)
def read_server_settings(
    db: core_dependencies.DbSession,
    response: Response,
) -> server_settings_schema.ServerSettingsAdminRead:
    """Get current server settings.

    Requires admin authentication with server-settings:read scope.
    """
    settings = server_settings_service.get_server_settings_for_admin(db)
    # The tag the client echoes back in If-Match when it later saves.
    core_etag.set_etag(response, settings.version)
    return settings


@router.put(
    "",
    response_model=server_settings_schema.ServerSettingsAdminRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_server_settings(
    request: Request,
    server_settings_attributes: server_settings_schema.ServerSettingsEditRequest,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
) -> server_settings_schema.ServerSettingsAdminRead:
    """Update server settings.

    Requires admin authentication with server-settings:write scope. A change to a setting that governs
    sign-up, sign-in, sessions, the owner info on public links, the retention of the audit trail, of the
    original activity files or of the job history, or the storage of activity photos as WebP also needs the
    administrator's own step-up verification in `step_up`; any other change needs none. The body replaces
    the whole configuration; only the API keys, `audit_retention_days`, `audit_legal_hold`,
    `event_log_retention_days`, `jobs_retention_days`, `bulk_import_folder_scan_enabled` and
    `activity_photos_webp_enabled` may be omitted, which keeps the stored ones. Switching
    `activity_photos_webp_enabled` off again is refused with 409. ``If-Match`` with the ETag from the read is
    required: a request without it is refused with 428, and a stale tag with 412 rather than reverting an admin
    who saved in between.
    """
    updated = server_settings_service.edit_server_settings(
        server_settings_attributes.to_edit(),
        server_settings_attributes.step_up,
        verify_step_up,
        db,
        if_match=if_match,
    )
    # This process applies the new CSP tile domains at once; the other processes poll for them.
    request.app.state.allowed_tile_domains = server_settings_tile_service.allowed_tile_domains_for_url(
        updated.tileserver_url
    )
    core_etag.set_etag(response, updated.version)
    return updated


@router.get(
    "/deployment",
    response_model=deployment_schema.DeploymentRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:read"])],
)
def read_deployment() -> deployment_schema.DeploymentRead:
    """Get the configuration the server was started with.

    Requires admin authentication with server-settings:read scope. These values come from the environment of the
    API process that answers and change only with a restart; a dedicated job worker has an environment of its own.
    A secret or a connection address is never returned, only whether it is set and the kind of backend it selects.
    """
    return deployment_service.get_deployment(core_config.settings, jasil_settings.get_settings().audit)


@router.put(
    "/login-photo",
    response_model=server_settings_schema.LoginPhotoRead,
    status_code=status.HTTP_201_CREATED,
    responses=core_openapi_contract.replaced_response(server_settings_schema.LoginPhotoRead),
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:write"])],
    openapi_extra=core_middleware_body_limit.upload_limit(server_settings_constants.LOGIN_PHOTO_MAX_BYTES),
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def put_login_photo(
    request: Request,
    file: UploadFile,
    storage: core_dependencies.Storage,
    db: core_dependencies.DbSession,
    response: Response,
) -> server_settings_schema.LoginPhotoRead:
    """Set the custom login page photo.

    Accepts a JPEG, PNG or WebP image at least 1000 pixels on each side; it is cropped to its
    centred square and stored as a 1000 by 1000 pixel WebP. Requires admin authentication with
    server-settings:write scope. Answers 201 when there was no custom photo and 200 when it
    replaced one, and 400 when the image is smaller.
    """
    photo, replaced = server_settings_login_photo_service.upload_login_photo(
        core_file_uploads.read_validated_upload_sync(file, kind=core_file_uploads.UploadKind.IMAGE), storage, db
    )
    if replaced:
        response.status_code = status.HTTP_200_OK
    return photo


@router.delete(
    "/login-photo",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_login_photo(
    request: Request,
    storage: core_dependencies.Storage,
    db: core_dependencies.DbSession,
) -> None:
    """Delete custom login page photo.

    Requires admin authentication with server-settings:write scope.
    """
    server_settings_login_photo_service.delete_login_photo(storage, db)


@router.get(
    "/email/settings",
    response_model=server_settings_schema.MailSettingsAdminRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:read"])],
)
def read_mail_settings(
    db: core_dependencies.DbSession,
    response: Response,
) -> server_settings_schema.MailSettingsAdminRead:
    """Get the mail server settings.

    Requires admin authentication with server-settings:read scope.
    """
    mail_settings = server_settings_mail_service.get_mail_settings_for_admin(db)
    core_etag.set_etag(response, mail_settings.version)
    return mail_settings


@router.put(
    "/email/settings",
    response_model=server_settings_schema.MailSettingsAdminRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_mail_settings(
    request: Request,
    mail_settings_attributes: server_settings_schema.MailSettingsEditRequest,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
) -> server_settings_schema.MailSettingsAdminRead:
    """Update the mail server settings.

    Requires admin authentication with server-settings:write scope and the administrator's
    own step-up verification in `step_up`, as pointing mail at another server exposes
    every password-reset link. The body replaces the whole configuration; only the
    password may be omitted, which keeps the stored one.
    ``If-Match`` with the ETag from the read is required: a request without it is refused
    with 428, and a stale tag with 412.
    """
    updated = server_settings_mail_service.edit_mail_settings(
        mail_settings_attributes.to_edit(), mail_settings_attributes.step_up, verify_step_up, db, if_match=if_match
    )
    core_etag.set_etag(response, updated.version)
    return updated


@router.post(
    "/email/test",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_502_BAD_GATEWAY: {"description": "The mail server did not accept the message."}},
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["server-settings:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def send_test_email(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    mail: Annotated[
        platform_providers.MailProvider,
        Depends(core_dependencies.get_mail),
    ],
    db: core_dependencies.DbSession,
) -> None:
    """Send a test email to the requesting admin.

    Requires admin authentication with server-settings:write scope. The recipient
    is always the caller's own email address.
    """
    server_settings_mail_service.send_test_email(token_user_id, mail, db)
