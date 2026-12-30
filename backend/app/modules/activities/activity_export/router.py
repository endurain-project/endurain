"""Authenticated routes that download an activity's files."""

import uuid

from fastapi import APIRouter, Request, Response, Security
from fastapi.responses import StreamingResponse

import core.cache_control as core_cache_control
import core.dependencies as core_dependencies
import core.openapi_contract as core_openapi_contract
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_export.constants as activity_export_constants
import modules.activities.activity_export.dependencies as activity_export_dependencies
import modules.activities.activity_export.service as activity_export_service
import modules.activities.activity_file_import.constants as activity_file_import_constants
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


def _attachment_headers(activity_id: uuid.UUID, file_format: activity_export_constants.FileFormat) -> dict[str, str]:
    """Return the headers that send a file as a download no cache keeps.

    Args:
        activity_id: The activity, which names the file.
        file_format: The file's format, its extension.

    Returns:
        The headers.
    """
    return {
        "Content-Disposition": f'attachment; filename="activity_{activity_id}.{file_format}"',
        **core_cache_control.NO_STORE_HEADERS,
    }


@router.get(
    "/file",
    response_class=Response,
    responses=core_openapi_contract.binary_response(
        *activity_export_constants.MEDIA_TYPES.values(),
        description="The activity's original file.",
        headers=core_openapi_contract.NO_STORE_RESPONSE_HEADERS,
    ),
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def download_activity_file(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
) -> Response:
    """Download the original file of one of your activities, as it was uploaded or synced: FIT, GPX or TCX.

    Answers 404 for an activity of another user, and for one with no original file: an activity from a provider's
    API, one whose file the server's retention deleted, and a multisport leg, whose file is the multisport
    activity's. The activity detail's `original_file_format` says whether there is one. A file the server records
    but whose bytes are gone from its storage answers 404 with the `original-file-missing` problem type; uploading the
    same file again restores it, and an activity from Garmin Connect can fetch it again with
    `POST /garmin/activities/{activity_id}/refetch-file`. Answers 403 with the `activity-detail-locked` problem type
    when the file holds an activity older than the days your account sees in detail.
    """
    file_format, data = activity_export_service.read_original_file(activity_id, token_user_id, storage, db)
    return Response(
        content=data,
        media_type=activity_export_constants.MEDIA_TYPES[file_format],
        headers=_attachment_headers(activity_id, file_format),
    )


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses=core_openapi_contract.binary_response(
        *(
            activity_export_constants.MEDIA_TYPES[activity_export_constants.FileFormat(export_format)]
            for export_format in activity_file_import_constants.ExportFormat
        ),
        description="The activity written as the requested format.",
        headers=core_openapi_contract.NO_STORE_RESPONSE_HEADERS,
    ),
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def export_activity_file(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    export_format: activity_export_dependencies.ExportFormatQuery,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> StreamingResponse:
    """Download one of your activities written as a GPX or TCX file from what the server stores.

    The file carries the activity's name, samples and, in TCX, its laps; a multisport activity is written with one
    track or activity per leg. It reflects your edits and the server's processing, so it differs from the original
    file. The server keeps no pauses, so a pause is a gap between two samples. GPX holds positioned samples only:
    an activity without a position answers 400. Answers 404 for an activity of another user, and 403 with the
    `activity-detail-locked` problem type for one older than the days your account sees in detail.
    """
    chunks, size = activity_export_service.export_activity(activity_id, token_user_id, export_format, db)
    file_format = activity_export_constants.FileFormat(export_format)
    return StreamingResponse(
        chunks,
        media_type=activity_export_constants.MEDIA_TYPES[file_format],
        headers={"Content-Length": str(size), **_attachment_headers(activity_id, file_format)},
    )
