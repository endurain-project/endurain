"""The ingestion surface consumed by provider modules.

A provider (Strava, Garmin) fetches files from its API or an export and hands
them to ingestion. Providers import this one module and get the entry point plus
the source types they need to describe where a file came from, including the
:class:`BulkImportSource` base a provider export subclasses.
"""

import os
import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, date, datetime

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.file_uploads as core_file_uploads
import core.job_status as core_job_status
import core.logger as core_logger
import core.sync_range as core_sync_range
import core.sync_runner as core_sync_runner
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.background as activity_ingestion_background
import modules.activities.activity_ingestion.bulk_import_service as activity_ingestion_bulk_import_service
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.crud as activity_ingestion_crud
import modules.activities.activity_ingestion.enrichment_service as activity_ingestion_enrichment_service
import modules.activities.activity_ingestion.import_undo_service as import_undo_service
import modules.activities.activity_ingestion.import_undo_state_store as import_undo_state_store
import modules.activities.activity_ingestion.provider_entry_service as activity_ingestion_provider_entry_service
import modules.activities.activity_ingestion.provider_registry as activity_ingestion_provider_registry
import modules.activities.activity_ingestion.reprocess_service as activity_ingestion_reprocess_service
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_ingestion.service as activity_ingestion_service
import modules.activities.activity_ingestion.window_service as activity_ingestion_window_service
import modules.users.users.integration_service as users_integration
import modules.users.users_privacy_settings.schema as users_privacy_settings_schema

#: Where a file came from, and the metadata that source carries. Re-exported so a
#: provider names one module rather than reaching for the package internals.
UploadSource = activity_ingestion_contracts.UploadSource
GarminSource = activity_ingestion_contracts.GarminSource
LegGear = activity_ingestion_contracts.LegGear
BulkImportSource = activity_ingestion_contracts.BulkImportSource
BulkImportMetadata = activity_ingestion_contracts.BulkImportMetadata
FilelessActivity = activity_ingestion_contracts.FilelessActivity
GroupMetadata = activity_ingestion_contracts.GroupMetadata
BulkImportFormat = activity_ingestion_contracts.BulkImportFormat
ArchiveMemberReader = activity_ingestion_contracts.ArchiveMemberReader
ImportedGear = activity_ingestion_contracts.ImportedGear
ImportedHealth = activity_ingestion_contracts.ImportedHealth
ImportItemKind = activity_ingestion_constants.ImportItemKind
is_activity_file_member = activity_ingestion_bulk_import_service.is_activity_file_member
UNREADABLE_MEMBER_ERRORS = core_file_uploads.UNREADABLE_MEMBER_ERRORS
IngestionSource = activity_ingestion_contracts.IngestionSource
WindowStoppedError = activity_ingestion_contracts.WindowStoppedError

logger = core_logger.get_logger(__name__)


def is_provider_activity_stored(user_id: uuid.UUID, kind: str, external_id: str, db: Session) -> bool:
    """Return whether the user already has an activity from the given provider activity.

    A sync asks before it downloads, so what is stored is not fetched again.

    Args:
        user_id: The owner.
        kind: The provider, one of ``activity.constants.SOURCE_KIND_STRAVA`` and ``SOURCE_KIND_GARMIN``.
        external_id: The provider's activity id as text.
        db: Database session.

    Returns:
        ``True`` when a source of that provider activity is stored, whichever recording of it.
    """
    return activity_integration.is_provider_activity_stored(user_id, kind, external_id, db)


def attach_strava_activity_if_known(
    user_id: uuid.UUID,
    strava_activity_id: int,
    sport: int,
    start: datetime,
    end: datetime,
    db: Session,
) -> bool:
    """Attach a listed Strava activity to the activity the user already has of the same effort, before fetching it.

    Fetching a Strava activity costs rate-limited calls, and its data never ranks above another source's. Its listing
    says enough (start, length, sport) to know the user has the effort. Takes the user's matching lock and does not
    commit; the caller does, at once.

    Args:
        user_id: The owner.
        strava_activity_id: The Strava activity id.
        sport: The activity's stored sport type.
        start: When it starts, aware.
        end: When it ends, aware.
        db: Database session.

    Returns:
        ``True`` when the user already held the activity or it was attached to one; ``False`` when the effort is new
        to them and the caller fetches it.
    """
    source = activity_contracts.NewSource(
        activity_constants.SOURCE_KIND_STRAVA,
        str(strava_activity_id),
        None,
        None,
        activity_constants.SOURCE_PRECEDENCE_API,
        activity_constants.SOURCE_CHANNEL_STRAVA_SYNC,
    )
    return activity_integration.attach_if_same_effort(user_id, source, sport, start, end, db)


def apply_privacy_defaults(
    activity: activity_contracts.ActivityCore,
    user_privacy_settings: users_privacy_settings_schema.UserPrivacySettingsRead,
) -> None:
    """Give an activity a provider built itself its owner's privacy defaults, as ingestion gives a parsed file's.

    Args:
        activity: The activity to set them on (mutated in place).
        user_privacy_settings: The activity owner's privacy-settings DTO.
    """
    activity_ingestion_enrichment_service.apply_privacy_defaults(activity, user_privacy_settings)


def resolve_gear_ids(
    activity_type: activity_constants.ActivityType,
    user_id: uuid.UUID,
    db: Session,
    *,
    provider_gear_ids: Sequence[uuid.UUID] = (),
) -> list[uuid.UUID]:
    """Resolve the gear of an activity a provider built itself, as ingestion resolves a parsed file's.

    The provider's gear comes first, the default gear fills in each gear type it gave none of, and gear the activity
    type does not take is dropped.

    Args:
        activity_type: The activity's type.
        user_id: Owner user id.
        db: Database session.
        provider_gear_ids: The gear the provider resolved, when it had any.

    Returns:
        The resolved gear ids; empty when no gear applies.
    """
    return activity_ingestion_enrichment_service.resolve_gear_ids(
        activity_type, user_id, db, provider_gear_ids=provider_gear_ids
    )


def ingest_activity_file(
    user_id: uuid.UUID,
    file_path: str,
    db: Session,
    *,
    source: activity_ingestion_contracts.IngestionSource,
) -> list[activity_schema.ActivityRead] | None:
    """Validate one on-disk activity file and persist the activities it yields.

    The background entry point: a file the pipeline refuses is logged and
    returned as ``None`` so the provider's sync moves on to the next activity. Any
    other failure (a database or storage outage, a parse that could not run, a bug)
    is raised, for the provider's window to record and retry.

    Must be called from a worker thread with no running event loop (a Starlette
    threadpool, the bulk-import executor, or ``asyncio.to_thread``), because the
    file validation inside it runs a private event loop.

    Args:
        user_id: The owner the activities are stored against.
        file_path: Absolute path to the activity file.
        db: Database session.
        source: Where the file came from, and any source-specific metadata.

    Returns:
        The stored activities, or ``None`` when the file was refused as
        unparseable or invalid.

    Raises:
        Exception: Any failure that is not a refusal of the file.
    """
    platform = platform_runtime.get_active_platform()
    return activity_ingestion_provider_entry_service.store_activity_file(
        user_id, file_path, platform.storage, platform.isolation, db, source=source
    )


def restore_activity_file(
    activity_id: uuid.UUID, file_path: str, *, kind: str, external_id: str
) -> activity_ingestion_constants.RestoreOutcome:
    """Retain again an activity's original file, fetched again from the provider it came from.

    For an activity whose file is missing: one with no file, legs of a multisport activity synced on their own before
    groups existed, which are regrouped, or a file whose blob was lost from storage. Opens its own short sessions and
    none across the parse or a storage call; call it from a worker, never a request.

    Args:
        activity_id: The activity, not a leg.
        file_path: The validated file on disk; its extension names its format.
        kind: The source kind of the provider the file was fetched from.
        external_id: The provider's activity id as text.

    Returns:
        What was done.

    Raises:
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
    """
    platform = platform_runtime.get_active_platform()
    with open(file_path, "rb") as file:
        data = file.read()
    return activity_ingestion_reprocess_service.restore_file(
        activity_id,
        os.path.splitext(file_path)[1].lower(),
        data,
        kind,
        external_id,
        platform.storage,
        platform.isolation,
    )


def register_activity_provider(
    name: str,
    fetch_window: activity_ingestion_contracts.FetchWindow,
    linked_user_ids: activity_ingestion_contracts.LinkedUserIds,
    *,
    window: core_sync_range.WindowLimit,
) -> None:
    """Register an external provider's activity-fetch implementation.

    Args:
        name: Stable provider identifier.
        fetch_window: Fetches and stores one user's window, calling its ``touch`` argument after each activity;
            synchronous and session-less, opening its own short sessions.
        linked_user_ids: Pages through the users who have linked the provider.
        window: How many days one ``fetch_window`` call may cover, the strictest among the link methods that
            register under ``name``; a range refresh is walked in chunks of it.
    """
    activity_ingestion_provider_registry.register(
        activity_ingestion_provider_registry.ActivityProvider(name, fetch_window, linked_user_ids, window)
    )


def run_provider_window[ItemT, ResultT](
    items: Iterable[ItemT],
    process: Callable[[ItemT], ResultT],
    *,
    provider: str,
    user_id: uuid.UUID,
    describe: Callable[[ItemT], dict[str, object]],
    touch: Callable[[], None],
    propagate: tuple[type[BaseException], ...] = (),
) -> list[ResultT]:
    """Process each activity of a provider's window, raising the first failure once the window is done.

    An activity that cannot be processed is logged and skipped so the rest of the window is stored; the
    refresh job then fails and is retried, resuming past what is already stored.

    Args:
        items: The provider's activities for the window.
        process: Handles one activity and returns what it produced. It may raise ``WindowStoppedError`` to end
            the window early.
        provider: The provider's name, for the log.
        user_id: The user whose window it is, for the log.
        describe: Names an activity for the log, such as its provider id.
        touch: The sign-of-life callback ``fetch_window`` was given; called after each activity, whatever its
            outcome.
        propagate: Failures that end the window at once and are raised as they are.

    Returns:
        What ``process`` returned for each activity it handled.

    Raises:
        BaseException: Whatever ``propagate`` names, as soon as it is raised, and whatever ``touch`` raises.
        Exception: The first failure of an activity, after the rest of the window was processed.
    """
    return activity_ingestion_window_service.run_window(
        items, process, provider=provider, user_id=user_id, describe=describe, touch=touch, propagate=propagate
    )


def request_range_sync(
    provider: str,
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    storage: platform_providers.StorageProvider,
    db: Session,
) -> activity_ingestion_schema.ActivityIngestionJobRead:
    """Queue a sync of one provider over a whole-day range and return its handle.

    The provider's own "retrieve activities" endpoints use this so a long date range runs as a job
    rather than on an API worker thread. The range is validated against the user's local today and
    the earliest day the account may sync.

    Args:
        provider: The registered provider name.
        user_id: The user whose account to sync.
        start_date: First day of the range.
        end_date: Last day of the range, inclusive.
        storage: The blob-storage provider.
        db: Database session.

    Returns:
        The accepted refresh job.

    Raises:
        InvalidInputError: When ``end_date`` is in the future or ``start_date``
            is before the earliest day the account may sync.
    """
    limits = users_integration.get_account_limits(user_id, db)
    core_sync_runner.validate_range(
        start_date,
        end_date,
        users_integration.local_today(user_id, db),
        history_allowed=limits.bulk_import_allowed,
        detail_days=limits.activity_detail_days,
    )
    job = activity_ingestion_service.accept_refresh(
        user_id,
        storage,
        db,
        provider=provider,
        window_start=datetime.combine(start_date, datetime.min.time(), tzinfo=UTC),
        window_end=datetime.combine(end_date, datetime.max.time(), tzinfo=UTC),
    )
    logger.info("Provider activities queued", extra=core_logger.context(user_id=user_id, provider=provider))
    return job


def register_bulk_import_format(bulk_format: activity_ingestion_contracts.BulkImportFormat) -> None:
    """Register how a provider's bulk-import archive is laid out and interpreted.

    Args:
        bulk_format: The format; its ``name`` is the ``source`` clients select.
    """
    activity_ingestion_provider_registry.register_bulk_format(bulk_format)


def shutdown_background_ingestion(*, wait: bool = False) -> None:
    """Shut down the non-durable ingestion fallback executor.

    Args:
        wait: Whether to wait for running ingestion tasks.
    """
    activity_ingestion_background.shutdown(wait=wait)


def delete_bulk_import_errors(user_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Delete a user's failed bulk-import files, leaving the retention sweep to catch them if storage fails.

    Runs after the account deletion is committed, so an unavailable storage backend is logged
    rather than raised.

    Args:
        user_id: The user whose failed bulk-import files to remove.
        storage: The platform storage provider.
    """
    try:
        storage.delete_prefix(
            activity_ingestion_constants.BULK_IMPORT_ERROR_STORAGE_AREA,
            activity_ingestion_constants.bulk_import_error_root(user_id),
        )
    except platform_providers.StorageBackendUnavailableError as err:
        logger.warning(
            "Could not delete a user's failed bulk-import files",
            exc_info=err,
            extra=core_logger.context(user_id=user_id),
        )


def read_job(
    job_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> activity_ingestion_schema.ActivityIngestionJobRead | None:
    """Return one of a user's ingestion jobs.

    Args:
        job_id: The job identifier.
        user_id: The user who must own the job.
        db: Database session.

    Returns:
        The job, or ``None`` when it does not exist or belongs to someone else.
    """
    return activity_ingestion_crud.get_ingestion_job(job_id, user_id, db)


def list_jobs(
    user_id: uuid.UUID,
    db: Session,
    *,
    kinds: Collection[str],
    status: core_job_status.JobState | None,
    before: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_ingestion_schema.ActivityIngestionJobRead]:
    """List a user's ingestion jobs, newest first.

    Args:
        user_id: The job owner.
        db: Database session.
        kinds: The job kinds to list, as clients name them (``activity_upload``).
        status: Only jobs in this state, or ``None`` for any.
        before: Only jobs strictly older than this ``(created_at, id)`` position, or ``None`` from the newest.
        limit: The most jobs to return.

    Returns:
        The jobs, at most ``limit``.
    """
    return activity_ingestion_service.list_jobs(user_id, db, kinds=kinds, status=status, before=before, limit=limit)


def read_import_undo_job(
    job: core_job_status.JobRef, state: StateProvider
) -> activity_ingestion_schema.BulkImportUndoStatus | None:
    """Read the undo of a bulk import a job reference names.

    Args:
        job: The job's reference.
        state: The platform state provider.

    Returns:
        The undo's status, or ``None`` when its record has expired or belongs to a later undo.
    """
    stored = import_undo_state_store.ImportUndoStateStore(state).read_job(job)
    return import_undo_service.to_status(*stored) if stored is not None else None
