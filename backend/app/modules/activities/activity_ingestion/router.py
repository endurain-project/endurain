"""FastAPI routes for activity ingestion (file upload, bulk import, provider refresh).

These endpoints stay under the ``/activities`` prefix but live here (not in
``activity/router.py``) because they drive the format/provider-aware ingestion flows:
file parsing via :mod:`~modules.activities.activity_ingestion.upload_entry_service` and live
provider sync via the Strava/Garmin clients. Keeping them here leaves the activities
core router fully parser- and provider-agnostic (enforced by the import-linter contract
``activities-parsing-boundary``).
"""

from functools import partial
from typing import Annotated

from fastapi import (
    APIRouter,
    Query,
    Request,
    Response,
    Security,
    UploadFile,
    status,
)

import core.dependencies as core_dependencies
import core.etag as core_etag
import core.file_uploads as core_file_uploads
import core.idempotency as core_idempotency
import core.location as core_location
import core.middleware_body_limit as core_middleware_body_limit
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.bulk_import_service as activity_ingestion_bulk_import_service
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.dependencies as activity_ingestion_dependencies
import modules.activities.activity_ingestion.import_undo_service as import_undo_service
import modules.activities.activity_ingestion.manual_entry_service as activity_ingestion_manual_entry_service
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.service as activity_ingestion_service
import modules.activities.activity_ingestion.trim_service as activity_ingestion_trim_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=activity_ingestion_schema.ManualActivityRead,
    responses={
        status.HTTP_409_CONFLICT: {
            "description": "The owner already has an activity of this effort; the problem names it in `activity_id`."
        }
    },
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"]), core_idempotency.Idempotent],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def create_manual_activity(
    request: Request,
    activity: activity_ingestion_schema.ManualActivityCreate,
    token_user_id: auth_dependencies.CurrentUserId,
    sending_app: activity_ingestion_dependencies.SendingApp,
    db: core_dependencies.DbSession,
    response: Response,
) -> activity_schema.ActivityRead:
    """Add an activity entered by hand, with no recording.

    The server derives the end time, the average speed and the pace from the start, the duration and the distance, and
    gives the activity the owner's privacy defaults and default gear unless the request names them. Calories left out
    are estimated from the sport; calories given are kept as entered.

    An entry that overlaps an activity the owner already has in a compatible sport is refused with `409`, and the
    problem's `activity_id` names that activity. A recording of the same effort that arrives later, a FIT, TCX or GPX
    upload or the Garmin sync, replaces the entry's numbers and keeps its name and description.

    Send an `Idempotency-Key` to make a retry safe. Requires the `activities:write` scope.
    """
    created = activity_ingestion_manual_entry_service.create_manual_activity(
        token_user_id, activity, db, app=sending_app
    )
    core_location.set_location(response, request, "read_activity", activity_id=created.id)
    if created.version is not None:
        core_etag.set_etag(response, created.version)
    return created


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:upload"])],
    openapi_extra=core_middleware_body_limit.upload_limit(
        max(
            core_file_uploads.max_bytes_for(core_file_uploads.UploadKind.ACTIVITY),
            core_file_uploads.max_bytes_for(core_file_uploads.UploadKind.GZIP),
        )
    ),
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def create_activity_with_uploaded_file(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    upload_app: activity_ingestion_dependencies.UploadApp,
    file: UploadFile,
    response: Response,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
    isolation: core_dependencies.Isolation,
    idempotency_key: core_idempotency.IdempotencyKey = None,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Upload an activity file (GPX, FIT, TCX, GZ) for import.

    Returns ``202`` once the file is stored and queued: parsing is seconds of
    CPU work, and doing it inline held a shared request thread for the duration.
    Poll ``GET /jobs/{job_id}`` for the outcome; ``Content-Location`` names it and
    ``Retry-After`` says when to look first.

    Rejections that can be decided cheaply — unsupported extension, failed
    signature check, oversized body — still come back synchronously as a 4xx, so
    only files that plausibly import get a job.

    Send an ``Idempotency-Key`` to make a retry safe: a client that never saw
    the 202 has no job id to poll, so replaying the upload is its only recovery,
    and without a key that replay would import the file a second time. The same
    key with another file is ``422``. Only the file is compared: a repeat with another
    ``origin_app`` or ``origin_name`` returns the original job, which keeps the first origin.

    The activity records the app that sent it, from the credential. A client that
    relays a recording for another app names it with ``origin_app`` and ``origin_name``.

    A user may have at most 10 uploads open (pending, processing or deferred) at once; the next one is
    refused with ``409`` before the file is stored, until one of them finishes. A replay under a key that
    already has a job answers with that job even at the limit.

    Accepts both JWT bearer token and API key
    authentication (X-API-Key header or ?api_key=
    query parameter). Requires the
    ``activities:upload`` scope.
    """
    job = activity_ingestion_service.accept_upload(
        token_user_id,
        file.filename,
        partial(core_file_uploads.save_validated_upload_sync, file),
        storage,
        isolation,
        db,
        idempotency_key=idempotency_key,
        app=upload_app,
    )
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.post(
    "/bulk-import",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
    openapi_extra=core_middleware_body_limit.upload_limit(
        core_file_uploads.max_bytes_for(core_file_uploads.UploadKind.BULK_ARCHIVE)
    ),
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def create_bulk_import_from_archive(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    scopes: auth_dependencies.CurrentScopes,
    file: UploadFile,
    response: Response,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
    isolation: core_dependencies.Isolation,
    source: Annotated[
        str,
        Query(
            max_length=50,
            description=(
                "The archive layout: `generic` for plain activity files, or a provider export, `strava` or `garmin`."
            ),
        ),
    ] = activity_ingestion_bulk_import_service.GENERIC_FORMAT_NAME,
    idempotency_key: core_idempotency.IdempotencyKey = None,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Import an uploaded ZIP archive: its activity files, and the gear and health records of a provider export.

    Returns ``202`` once the archive is stored and queued: nothing inside it is
    read in the request beyond its directory listing. Poll
    ``GET /jobs/{job_id}`` for progress (``files_done`` and
    ``files_failed`` against ``files_total``); a finished import with failed files
    still ends ``succeeded``.

    One bulk import runs per user at a time; a second request while one is running
    is answered ``409`` with the running job's ``job_id`` and a ``Content-Location`` naming it.

    Send an ``Idempotency-Key`` to make a retry safe: a repeat of the same archive and ``source`` returns the
    original job instead of starting another, and the same key with a different archive is ``422``.

    Requires `activities:write`, and besides it the scopes for what else the `source` writes: `gears:write` for
    `strava`, `gears:write` and `health:write` for `garmin`. Without them the answer is `403`.

    An account an administrator does not allow to import in bulk is answered `403` with
    `urn:endurain:error:bulk-import-not-allowed`; `GET /profile/limits` says so beforehand.
    """
    auth_dependencies.require_scopes(scopes, *activity_ingestion_bulk_import_service.scopes_beyond_activities(source))
    job = activity_ingestion_bulk_import_service.accept_archive(
        token_user_id,
        file.filename,
        partial(core_file_uploads.save_validated_upload_sync, file),
        source,
        storage,
        isolation,
        db,
        idempotency_key=idempotency_key,
    )
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.post(
    "/bulk-import/folder",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.UPLOAD)
def create_bulk_import_from_folder(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    scopes: auth_dependencies.CurrentScopes,
    response: Response,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
    isolation: core_dependencies.Isolation,
    source: Annotated[
        str,
        Query(
            max_length=50,
            description=(
                "The folder layout: `generic` for plain activity files, or a provider export, `strava` or `garmin`."
            ),
        ),
    ] = activity_ingestion_bulk_import_service.GENERIC_FORMAT_NAME,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Import the files in the caller's folder on the server.

    The folder is per user (`bulk_import/<user_id>` for plain files, or the
    provider export's own per-user folder). Returns ``202`` with a job handle;
    packing and staging the folder happens in the background, and the files are
    removed from the folder only once they are safely staged. Poll
    ``GET /jobs/{job_id}`` for progress.

    One bulk import runs per user at a time; a second request while one is running
    is answered ``409`` with the running job's ``job_id`` and a ``Content-Location`` naming it.

    Requires `activities:write`, and besides it the scopes for what else the `source` writes: `gears:write` for
    `strava`, `gears:write` and `health:write` for `garmin`. Without them the answer is `403`.

    An account an administrator does not allow to import in bulk is answered `403` with
    `urn:endurain:error:bulk-import-not-allowed`; `GET /profile/limits` says so beforehand.
    """
    auth_dependencies.require_scopes(scopes, *activity_ingestion_bulk_import_service.scopes_beyond_activities(source))
    job = activity_ingestion_bulk_import_service.start_from_directory(token_user_id, source, storage, isolation, db)
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.get(
    "/bulk-import/{job_id}",
    response_model=activity_ingestion_schema.BulkImportRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
def read_bulk_import(
    job_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    scopes: auth_dependencies.CurrentScopes,
    db: core_dependencies.DbSession,
) -> activity_ingestion_schema.BulkImportRead:
    """Retrieve what is left of a bulk import and what undoing it would delete and keep.

    `job_id` is the import's job. An import made before v2027.1 recorded nothing, so all its counts are 0. The import's
    progress is read with `GET /jobs/{job_id}`.

    Requires the scopes that starting the import needs: `activities:write`, `gears:write` for a `strava` or `garmin`
    import, and `health:write` for a `garmin` import.
    """
    auth_dependencies.require_scopes(scopes, *import_undo_service.scopes_beyond_activities(job_id, token_user_id, db))
    return import_undo_service.read_import(job_id, token_user_id, db)


@router.get(
    "/bulk-import/{job_id}/items",
    response_model=core_pagination.Page[activity_ingestion_schema.BulkImportItemRead],
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
def list_bulk_import_items(
    job_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    scopes: auth_dependencies.CurrentScopes,
    db: core_dependencies.DbSession,
    page: core_pagination.ListPage,
) -> core_pagination.Page[activity_ingestion_schema.BulkImportItemRead]:
    """Retrieve one page of the activities, gear, components and health records a bulk import created or added to.

    The activities come first. An item deleted since the import is not listed, and `kept_reason` says why an undo
    would leave an item.

    Requires the scopes that starting the import needs: `activities:write`, `gears:write` for a `strava` or `garmin`
    import, and `health:write` for a `garmin` import.
    """
    auth_dependencies.require_scopes(scopes, *import_undo_service.scopes_beyond_activities(job_id, token_user_id, db))
    return import_undo_service.list_import_items(
        job_id, token_user_id, db, page_number=page.page_number, num_records=page.num_records
    )


@router.post(
    "/bulk-import/{job_id}/undo",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.BulkImportUndoStatus,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def undo_bulk_import(
    request: Request,
    job_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    scopes: auth_dependencies.CurrentScopes,
    response: Response,
    db: core_dependencies.DbSession,
    states: activity_ingestion_dependencies.ImportUndoStateStoreDep,
) -> activity_ingestion_schema.BulkImportUndoStatus:
    """Delete what a bulk import created, including the activities changed since.

    What existed before the import, or gained data from elsewhere since, is kept, as is gear another activity
    carries; `GET /activities/bulk-import/{job_id}/items` names each with its reason. Returns `202` with a job handle;
    poll `GET /jobs/{job_id}` for progress.

    While the import or an undo of it is running the answer is `409`, with a `Content-Location` naming the running job.

    Requires the scopes that starting the import needs: `activities:write`, `gears:write` for a `strava` or `garmin`
    import, and `health:write` for a `garmin` import.
    """
    auth_dependencies.require_scopes(scopes, *import_undo_service.scopes_beyond_activities(job_id, token_user_id, db))
    undo = import_undo_service.request_undo(job_id, token_user_id, states, db)
    core_location.set_job_location(response, request, undo.id, activity_ingestion_constants.IMPORT_UNDO_POLL_SECONDS)
    return undo


@router.post(
    "/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=activity_ingestion_schema.ActivityIngestionJobRead,
    responses=core_location.ACCEPTED_RESPONSE,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.PROVIDER_SYNC)
def refresh_activities(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    response: Response,
    db: core_dependencies.DbSession,
    storage: core_dependencies.Storage,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a sync of the last 24h from the linked providers (Strava/Garmin).

    Returns ``202`` with a job handle; poll
    ``GET /jobs/{job_id}`` for the outcome.

    The sync runs as a job, so no provider call blocks a request thread or the
    event loop.
    """
    job = activity_ingestion_service.accept_refresh(token_user_id, storage, db)
    core_location.set_job_location(response, request, job.id, activity_ingestion_constants.job_poll_seconds(job.kind))
    return job


@router.post(
    "/{activity_id}/trim",
    response_model=activity_schema.ActivityRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def trim_activity(
    request: Request,
    activity_id: core_dependencies.UuidId,
    trim: activity_ingestion_schema.TrimActivity,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> activity_schema.ActivityRead:
    """Cut an activity to a stretch of its recording, or hand back the whole of it.

    The body names the first and last sample to keep, in milliseconds from the recording's start; an empty pair of
    bounds hands back everything the trim cut out. Everything the activity says about itself — its totals, its laps,
    its route — is then computed from the kept samples, and its start moves to the first of them.

    ``If-Match`` with the ETag from the read is required, as an edit needs it: the trim computes from the samples the
    activity had when it was read. Answers 409 for an activity that cannot be cut: a multisport activity or a leg of
    one, one with no samples, and a strength session whose sets and steps carry times a cut cannot move.
    """
    trimmed = activity_ingestion_trim_service.trim_activity(token_user_id, activity_id, trim, db, if_match=if_match)
    if trimmed.version is not None:
        core_etag.set_etag(response, trimmed.version)
    return trimmed


@router.get(
    "/{activity_id}/trim-preview",
    response_model=activity_ingestion_schema.TrimPreview,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
    responses={
        400: {"description": "The bounds keep no sample of the activity (the `invalid-input` problem type)."},
        409: {"description": "The activity cannot be trimmed (the `conflict` problem type)."},
    },
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def preview_trim_activity(
    request: Request,
    activity_id: core_dependencies.UuidId,
    trim: Annotated[activity_ingestion_schema.TrimPreviewQuery, Query()],
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> activity_ingestion_schema.TrimPreview:
    """Answer what an activity the caller owns would say about itself if it kept a stretch of its recording.

    The same figures the trim stores, computed the same way from the samples the stretch holds, including the calories
    the trim would settle. It reads only: nothing is stored, no version moves and no precondition is asked for, so a
    client may ask again as often as its handles move. The refusals are the trim's, since a stretch of an activity that
    cannot be trimmed has nothing to answer. One the caller does not own is `404`, like one that does not exist.
    """
    return activity_ingestion_trim_service.preview_trim(token_user_id, activity_id, trim.window_ms, db)
