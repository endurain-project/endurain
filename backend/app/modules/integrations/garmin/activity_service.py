"""Garmin Connect activity sync: fetch the window, download each file and hand it to ingestion."""

import os
import tempfile
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

import jasil.providers as platform_providers

import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as file_uploads
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.connect_client_service as garmin_connect_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.gear_service as garmin_gear_service
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.service as garmin_service

logger = core_logger.get_logger(__name__)


def _child_activity_ids(detail: dict[str, Any]) -> list[int]:
    """Read the ids of a multisport activity's legs from its Garmin detail, in leg order.

    Args:
        detail: What ``get_activity`` answered for the multisport activity.

    Returns:
        The legs' Garmin activity ids; empty when the detail names none.
    """
    child_ids = detail.get("childIds") or detail.get("metadataDTO", {}).get("childIds")
    return [int(child_id) for child_id in child_ids or []]


def _leg_gear(
    garminconnect_client: garmin_connect_client_service.ConnectClient, activity_id: int, user_id: uuid.UUID
) -> tuple[activity_ingestion_integration.LegGear, ...]:
    """Read the gear of each leg of a multisport activity and resolve it to local gear.

    The Garmin round trips run with no database session open; each leg's gear is resolved in its own short one.

    Args:
        garminconnect_client: A client authenticated as the user.
        activity_id: The multisport activity's Garmin id.
        user_id: The user the activity belongs to.

    Returns:
        The gear of each leg, in leg order.
    """
    child_gear = [
        garmin_gear_service.gear_list(garminconnect_client.get_activity_gear(child_id))
        for child_id in _child_activity_ids(garminconnect_client.get_activity(activity_id))
    ]
    leg_gear = []
    for gear in child_gear:
        with core_database.SessionLocal() as db:
            gear_ids = garmin_gear_service.resolve_synced_gear_ids(user_id, gear, db)
        leg_gear.append(
            activity_ingestion_integration.LegGear(
                gear_ids=gear_ids, provider_gear_ids=tuple(item["uuid"] for item in gear)
            )
        )
    return tuple(leg_gear)


def _download_files(
    client: garmin_client_service.GarminClient, activity_id: int, user_id: uuid.UUID, work_dir: str
) -> list[str]:
    """Download the archive Garmin Connect serves for an activity and extract its activity files.

    The archive is written to disk as it arrives, up to the size cap, and validated there, so signature, size and
    filename safety are enforced even on a file that did not arrive via multipart upload; the extraction is zip-slip
    safe with per-entry caps, and each entry is validated again as an activity file, an invalid one dropped.

    Args:
        client: A client authenticated as the user.
        activity_id: The Garmin Connect activity id.
        user_id: The user the activity belongs to.
        work_dir: A private temporary directory the caller removes.

    Returns:
        The paths of the extracted activity files; none when the archive is too large or failed validation, which
        is logged.

    Raises:
        GarminAuthRejectedError: When Garmin Connect refuses the credentials.
        GarminRateLimitedError: When Garmin Connect rate limits the account.
    """
    archive_path = os.path.join(work_dir, f"{activity_id}.zip")
    try:
        client.download_original(activity_id, archive_path)
    except core_exceptions.PayloadTooLargeError as err:
        logger.warning(
            "Garmin ZIP for activity is too large",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, activity_id=activity_id, error_type=type(err).__name__),
        )
        return []
    try:
        file_uploads.validate_local_file_sync(archive_path, kind=file_uploads.UploadKind.ZIP)
    except core_exceptions.DomainError as err:
        logger.warning(
            "Garmin ZIP for activity failed validation",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, activity_id=activity_id, error_type=type(err).__name__),
        )
        return []
    try:
        extracted_paths = file_uploads.extract_validated_zip_sync(
            archive_path,
            dest_dir=os.path.join(work_dir, "extracted"),
            per_entry_kind=file_uploads.UploadKind.ACTIVITY,
        )
    except core_exceptions.DomainError as err:
        logger.warning(
            "Garmin ZIP extraction failed for activity",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, activity_id=activity_id, error_type=type(err).__name__),
        )
        return []
    return [str(path) for path in extracted_paths]


def _download_and_ingest_activity(
    garminconnect_client: garmin_client_service.GarminClient,
    activity: dict[str, Any],
    user_id: uuid.UUID,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> list[activity_schema.ActivityRead]:
    """Download one Garmin activity, and ingest the files it contains.

    The downloads happen with no database session open. Everything is staged in a
    private temporary directory removed on the way out, so a failed or repeated
    sync can never be blocked by a file a previous attempt left behind.

    The archive is marked incomplete until each of its files is stored or refused, so after any failure in between the
    next sync ingests it again; a file stored before is recognised and not stored twice. Gear is read only through a
    username and password link: the personal API has no gear, so a key-linked activity carries none.

    Args:
        garminconnect_client: A client authenticated as the user.
        activity: The Garmin activity summary.
        user_id: The user the activity belongs to.
        rate_limits: The shared Garmin Connect state, which holds the incomplete archives.

    Returns:
        The activities stored from the downloaded files.

    Raises:
        ServiceUnavailableError: When a file could not be ingested now, after the archive's other files were.
        StateBackendUnavailableError: When the archive could not be marked; nothing was stored if it was before.
    """
    activity_id = activity["activityId"]
    activity_name = activity["activityName"]

    activity_gear: list[dict[str, Any]] = []
    leg_gear: tuple[activity_ingestion_integration.LegGear, ...] = ()
    if isinstance(garminconnect_client, garmin_connect_client_service.ConnectClient):
        activity_gear = garmin_gear_service.gear_list(garminconnect_client.get_activity_gear(activity_id))
        if activity.get("isParent"):
            leg_gear = _leg_gear(garminconnect_client, int(activity_id), user_id)

    stored: list[activity_schema.ActivityRead] = []
    unavailable: core_exceptions.ServiceUnavailableError | None = None
    with tempfile.TemporaryDirectory(prefix="garmin-activity-") as work_dir:
        extracted_paths = _download_files(garminconnect_client, int(activity_id), user_id, work_dir)
        rate_limits.mark_archive_incomplete(user_id, int(activity_id))
        for full_file_path in extracted_paths:
            try:
                with core_database.SessionLocal() as db:
                    parsed_result = activity_ingestion_integration.ingest_activity_file(
                        user_id=user_id,
                        file_path=full_file_path,
                        db=db,
                        source=activity_ingestion_integration.GarminSource(
                            activity_id=int(activity_id),
                            # Resolved here rather than inside ingestion: which local gear
                            # a Garmin UUID maps to (and whether gear sync is even on) is
                            # this module's knowledge, not the pipeline's.
                            gear_ids=garmin_gear_service.resolve_synced_gear_ids(user_id, activity_gear, db),
                            provider_gear_ids=tuple(item["uuid"] for item in activity_gear),
                            activity_name=activity_name,
                            leg_gear=leg_gear,
                        ),
                    )
            except core_exceptions.ServiceUnavailableError as err:
                # One file that cannot be ingested now does not hold back the others of the archive; the first
                # failure is raised after them.
                unavailable = unavailable or err
                continue
            # Ingestion logs a file it refuses and answers None, so the window moves on; an outage is raised.
            if parsed_result:
                stored.extend(parsed_result)
    if unavailable is not None:
        raise unavailable
    rate_limits.mark_archive_complete(user_id, int(activity_id))
    return stored


def _is_archive_incomplete(
    user_id: uuid.UUID, activity_id: int, rate_limits: garmin_rate_limit_store.GarminRateLimitStore
) -> bool:
    """Return whether a stored activity's archive has to be ingested again.

    Args:
        user_id: The user the activity belongs to.
        activity_id: The Garmin Connect activity id.
        rate_limits: The shared Garmin Connect state, which holds the incomplete archives.

    Returns:
        True when the archive is marked incomplete; False while the shared state is unreachable, as the mark stays for
        a later sync to read.
    """
    try:
        return rate_limits.is_archive_incomplete(user_id, activity_id)
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not read whether a Garmin Connect archive is incomplete; taking it as complete",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, activity_id=activity_id),
        )
        return False


def _process_listed_activity(
    session: garmin_service.GarminSession,
    activity: dict[str, Any],
    user_id: uuid.UUID,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> list[activity_schema.ActivityRead]:
    """Download and store one activity of a window, unless it is already stored whole.

    Args:
        session: The user's authenticated Garmin Connect session.
        activity: The Garmin activity summary.
        user_id: The user the activity belongs to.
        rate_limits: The shared Garmin Connect rate-limit state.

    Returns:
        The activities stored from it.

    Raises:
        WindowStoppedError: When Garmin Connect rejected the token, which has been dealt with: the account is
            unlinked, so no other activity of the window can be fetched.
        TooManyRequestsError: When Garmin Connect rate limits the account.
    """
    activity_id = activity["activityId"]

    with core_database.SessionLocal() as db:
        already_stored = activity_ingestion_integration.is_provider_activity_stored(
            user_id, activity_constants.SOURCE_KIND_GARMIN, str(int(activity_id)), db
        )
    if already_stored and not _is_archive_incomplete(user_id, int(activity_id), rate_limits):
        logger.debug(
            "Activity already stored in the database",
            extra=core_logger.context(user_id=user_id, activity_id=activity_id),
        )
        return []

    logger.debug("Processing activity", extra=core_logger.context(user_id=user_id, activity_id=activity_id))
    try:
        return _download_and_ingest_activity(session.client, activity, user_id, rate_limits)
    except garmin_client_service.GarminAuthRejectedError as err:
        garmin_service.handle_rejected_token(user_id, session, err, rate_limits)
        raise activity_ingestion_integration.WindowStoppedError from err
    except garmin_client_service.GarminRateLimitedError as err:
        # Ingestion skips what is already stored, so the deferred refresh resumes where this stopped.
        raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err


def fetch_and_process_activities_by_dates(
    session: garmin_service.GarminSession,
    start_date: datetime,
    end_date: datetime,
    user_id: uuid.UUID,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    touch: Callable[[], None],
) -> list[activity_schema.ActivityRead] | None:
    """Fetch a user's Garmin Connect activities in a window and store the new ones.

    Runs on a worker thread. Garmin round trips run with no session open; the
    duplicate check and the store each open a short one. An activity failing does
    not stop the rest of the window, but the first failure is raised once the
    window is done, so the refresh job fails and is retried, as for any provider. A file ingestion
    refuses is logged by ingestion and skipped, and does not fail the window.

    Args:
        session: The user's authenticated Garmin Connect session.
        start_date: Start of the window.
        end_date: End of the window.
        user_id: The user the activities belong to.
        rate_limits: The shared Garmin Connect rate-limit state.
        touch: Called after each activity, so a long window keeps its job alive.

    Returns:
        The stored activities, or ``None`` when there were none.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the window; the refresh is deferred.
        Exception: The first failure of the window fetch or of an activity.
    """
    try:
        garmin_activities = session.client.get_activities_by_date(start_date.date(), end_date.date())
    except garmin_client_service.GarminAuthRejectedError as err:
        garmin_service.handle_rejected_token(user_id, session, err, rate_limits)
        return None
    except garmin_client_service.GarminRateLimitedError as err:
        raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err

    if not garmin_activities:
        logger.debug(
            "No new Garmin Connect activities found",
            extra=core_logger.context(user_id=user_id, start_date=start_date.date(), end_date=end_date.date()),
        )
        return None

    stored = activity_ingestion_integration.run_provider_window(
        garmin_activities,
        lambda activity: _process_listed_activity(session, activity, user_id, rate_limits),
        provider=garmin_constants.PROVIDER_NAME,
        user_id=user_id,
        describe=lambda activity: {"activity_id": activity["activityId"]},
        touch=touch,
        propagate=(core_exceptions.TooManyRequestsError,),
    )
    parsed_activities = [parsed for activity_result in stored for parsed in activity_result]
    return parsed_activities if parsed_activities else None


def get_user_garminconnect_activities_by_dates(
    user_id: uuid.UUID,
    start_date: datetime,
    end_date: datetime,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    touch: Callable[[], None],
) -> list[activity_schema.ActivityRead] | None:
    """Fetch and store one user's Garmin Connect activities recorded in a window.

    Args:
        user_id: The user to sync.
        start_date: Start of the window.
        end_date: End of the window.
        rate_limits: The shared Garmin Connect rate-limit state.
        touch: Called after each activity, so a long window keeps its job alive.

    Returns:
        The stored activities, or ``None`` when Garmin Connect is not linked or
        nothing new came back.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the account.
        Exception: Whatever the sync raised, so the refresh job fails and is retried.
    """
    with garmin_service.linked_session(user_id, rate_limits) as session:
        if session is None:
            return None

        logger.info(
            "Started Garmin Connect activities processing for date range to",
            extra=core_logger.context(user_id=user_id, start_date=start_date.date(), end_date=end_date.date()),
        )
        processed = fetch_and_process_activities_by_dates(session, start_date, end_date, user_id, rate_limits, touch)
        logger.info(
            "Garmin Connect activities processed",
            extra=core_logger.context(user_id=user_id, count=len(processed) if processed else 0),
        )
        return processed


def refetch_activity_file(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> bool:
    """Download an activity's original file from Garmin Connect again and hand it to ingestion to restore.

    The download runs with no database session open; ingestion keeps the file only when it records the activity and
    the activity's file is missing (see ``restore_activity_file``).

    Args:
        user_id: The owner.
        activity_id: The activity, synced from Garmin Connect.
        rate_limits: The shared Garmin Connect rate-limit state.

    Returns:
        ``True`` when the activity has its file again or still had it; ``False`` when Garmin Connect is not linked,
        rejected the token, or served no file that records the activity, or the activity is gone.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the account.
    """
    with core_database.SessionLocal() as db:
        activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id != user_id or activity.garminconnect_activity_id is None:
        logger.info(
            "No Garmin Connect activity to fetch the file of", extra=core_logger.context(activity_id=activity_id)
        )
        return False
    garmin_activity_id = activity.garminconnect_activity_id
    restored = False
    with tempfile.TemporaryDirectory(prefix="garmin-activity-file-") as work_dir:
        with garmin_service.linked_session(user_id, rate_limits) as session:
            if session is None:
                return False
            try:
                extracted_paths = _download_files(session.client, garmin_activity_id, user_id, work_dir)
            except garmin_client_service.GarminAuthRejectedError as err:
                garmin_service.handle_rejected_token(user_id, session, err, rate_limits)
                return False
            except garmin_client_service.GarminRateLimitedError as err:
                raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err
        for path in extracted_paths:
            outcome = activity_ingestion_integration.restore_activity_file(
                activity_id,
                path,
                kind=activity_constants.SOURCE_KIND_GARMIN,
                external_id=str(garmin_activity_id),
            )
            logger.debug(
                "Handed a file fetched from Garmin Connect again to ingestion",
                extra=core_logger.context(activity_id=activity_id, outcome=outcome),
            )
            if outcome in (
                activity_ingestion_constants.RestoreOutcome.RESTORED,
                activity_ingestion_constants.RestoreOutcome.PRESENT,
            ):
                restored = True
                break
    logger.info(
        "Fetched an activity's original file from Garmin Connect again",
        extra=core_logger.context(user_id=user_id, activity_id=activity_id, restored=restored),
    )
    return restored
