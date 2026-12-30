"""The ingestion pipeline: validate -> parse -> enrich -> retain -> store.

One path, shared by every source. The entry points in :mod:`upload_entry_service`,
:mod:`provider_entry_service` and :mod:`bulk_import_service` differ only in how they
obtain the file and what they do when this fails; everything between a validated file
on disk and persisted activities lives here.

The pipeline is format-agnostic. It asks
:mod:`~modules.activities.activity_file_import.parser_registry` for the parser
registered to the extension and stores whatever comes back: the registry hands
back the same :class:`~modules.activities.activity.contracts.ParsedFile` shape for
every format, its activities and, for a multisport file, the parent they are the
legs of. It is **provider-agnostic** too: everything a specific origin knows
(Strava export metadata, its sidecar photos, which duplicate listings to skip)
is answered by the :mod:`sources` object it was handed, never by branching on the
provider here. Keeping this module (rather than ``activity/``) responsible for
parsing is what lets the activities core stay parser-agnostic — see the
``activities-parsing-boundary`` and ``ingestion-pipeline-format-agnostic``
import-linter contracts.
"""

import contextlib
import dataclasses
import gzip
import os
import uuid
from collections.abc import Callable, Sequence, Sized
from datetime import datetime
from pathlib import Path

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.contracts as activity_ingestion_contracts
import modules.activities.activity_ingestion.enrichment_service as activity_ingestion_enrichment_service
import modules.activities.activity_ingestion.import_item_crud as activity_ingestion_import_item_crud
import modules.activities.activity_ingestion.recompute_service as activity_ingestion_recompute_service
import modules.server_settings.integration_service as server_settings_integration
import modules.server_settings.schema as server_settings_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_privacy_settings.integration_service as users_privacy_settings_integration

logger = core_logger.get_logger(__name__)

#: The CPU time one file's parse may spend. A file at the sample cap parses in about 35 s on a desktop CPU; this leaves
#: room for a slower host (a small arm64 board) while bounding what one hostile file can hold.
_PARSE_CPU_SECONDS = 300

#: How long the pipeline waits for a parse: twice its CPU time, so a host busy with other work does not hold a parse
#: past the wait before it has spent its CPU time. A parse that is still waiting then is retried, not refused.
_PARSE_TIMEOUT_SECONDS = 2.0 * _PARSE_CPU_SECONDS

#: How much data one file's parse may allocate. A file at the sample cap peaks at about 715 MB.
_PARSE_MEMORY_LIMIT_BYTES = 1536 * 1024 * 1024


def is_without_activity(filename: str, read_head: Callable[[int], bytes]) -> bool:
    """Say whether a file holds something else than an activity, such as a watch's monitoring, without parsing it.

    Args:
        filename: The file's name, which tells its format.
        read_head: Reads up to a number of bytes from the start of the file.

    Returns:
        True when the file says so itself; False when it may hold an activity, also when it is damaged.
    """
    return activity_file_import_integration.is_fit_without_activity(
        filename, read_head(activity_file_import_integration.FILE_HEAD_BYTES)
    )


def parse_file(
    token_user_id: uuid.UUID,
    file_extension: str,
    filename: str,
    isolation: platform_providers.IsolationProvider,
    activity_name: str | None = None,
    default_timezone: str | None = None,
    units: server_settings_schema.Units = server_settings_schema.Units.METRIC,
) -> activity_contracts.ParsedFile | None:
    """Parse one activity file into its activities.

    The parser runs isolated (in a child process on ``process://``), so a file that would parse for too long or
    allocate too much is refused instead of holding a worker, and a parser crash cannot take the process down.

    Args:
        token_user_id: ID of the user the parsed activities will belong to.
        file_extension: The file's extension, e.g. ``".fit"``.
        filename: Absolute path to the file to parse.
        isolation: The isolation provider the parser runs on.
        activity_name: Optional override for the parsed activity's name.
        default_timezone: The owner's IANA timezone, used only when the file
            yields no timezone of its own.
        units: The owner's measurement units; they set the length of an automatic lap
            for formats that carry no device laps.

    Returns:
        The parsed file, or ``None`` for the bulk-import package marker file.

    Raises:
        UnsupportedFormatError: When no parser is registered for the extension.
        InvalidInputError: When the file's content cannot be parsed, or its parse spends more than
            :data:`_PARSE_CPU_SECONDS` of CPU time or needs more than :data:`_PARSE_MEMORY_LIMIT_BYTES`.
        ProcessingError: When the file cannot be read.
        ServiceUnavailableError: When the parser's process crashed, could not start, sent a result that cannot be
            read, or was still running after :data:`_PARSE_TIMEOUT_SECONDS`.
    """
    context = core_logger.context(file=Path(filename).name, user_id=token_user_id)
    try:
        if filename.lower() == "bulk_import/__init__.py":
            return None

        logger.debug("Parsing activity file", extra=context)
        # The parsers are pure and cannot read settings, so the server timezone
        # fallback for a file with no zone of its own is applied here.
        lap_distance_km = activity_file_import_integration.auto_lap_distance_km(
            units is server_settings_schema.Units.IMPERIAL
        )
        report = isolation.run(
            activity_file_import_integration.parse_reporting_warnings,
            file_extension,
            filename,
            token_user_id,
            activity_name,
            default_timezone or core_config.settings.TZ,
            lap_distance_km,
            cpu_limit=_PARSE_CPU_SECONDS,
            timeout=_PARSE_TIMEOUT_SECONDS,
            memory_limit=_PARSE_MEMORY_LIMIT_BYTES,
        )
    except core_exceptions.DomainError:
        raise
    except platform_providers.IsolationCpuLimitError as err:
        # The CPU a parse spends is the file's: a retry would spend the same again, so the file is refused.
        logger.warning("An activity file took too long to parse", exc_info=err, extra=context)
        raise core_exceptions.InvalidInputError("The activity file took too long to read") from err
    except platform_providers.IsolationMemoryError as err:
        logger.warning("An activity file needed too much memory to parse", exc_info=err, extra=context)
        raise core_exceptions.InvalidInputError("The activity file needs more memory than a file may use") from err
    except (EOFError, gzip.BadGzipFile, ValueError, KeyError, TypeError) as err:
        # The file's content broke the parser: every retry reaches the same verdict, so the upload ends as
        # an invalid file. The traceback is kept at WARNING in case the parser itself is at fault.
        logger.warning("Could not parse an activity file", exc_info=err, extra=context)
        raise core_exceptions.InvalidInputError("The activity file could not be read") from err
    except (OSError, RuntimeError) as err:
        # Server-side and possibly transient (a parser process that crashed, could not start, sent a result that cannot
        # be read or waited past the timeout on a busy host included), so it says nothing of the file and a later
        # attempt may get past it; the job runner logs it with this context's traceback.
        logger.debug("Failed to read an activity file", exc_info=err, extra=context)
        raise core_exceptions.ServiceUnavailableError("The activity file could not be parsed now") from err
    if report.warning_count:
        # The parser read past a defect in the file (fitdecode warns on a field its type cannot hold, for one); the
        # activities are still imported, so the file is named here for whoever wonders what its device wrote.
        logger.warning(
            "An activity file breaks its format",
            extra=core_logger.context(
                file=Path(filename).name,
                user_id=token_user_id,
                warnings=report.warnings,
                warning_count=report.warning_count,
            ),
        )
    parsed = report.parsed
    for parsed_activity in parsed.activities:
        # What the parser produced, before anything is persisted: the first thing to check when an imported activity
        # is missing a chart or its laps.
        components = parsed_activity.components
        logger.debug(
            "Parsed an activity from a file",
            extra=core_logger.context(
                file=Path(filename).name,
                component_counts={
                    "samples": len(getattr(components.get("samples"), "offsets_ms", ())),
                    **{
                        name: len(value) if isinstance(value := components.get(name), Sized) else 0
                        for name in ("laps", "sets", "workout_steps")
                    },
                },
            ),
        )
    return parsed


class _RetainedFile:
    """The source file of one ingestion, staged as a retained file row when the first activity is about to be stored.

    Staging waits for the first activity that will be stored, so a file that yields nothing, or whose activities a
    bulk source skips, leaves no row. One row serves every activity of a multi-activity file. When the server keeps
    no original files, nothing is staged and the activity references no file.

    Attributes:
        file_id: The staged row's id, ``None`` until :meth:`stage` ran.
        created: Whether this ingestion created the row.
        attached: Whether an activity of this ingestion references the row.
    """

    def __init__(
        self,
        user_id: uuid.UUID,
        file_path: str,
        file_extension: str,
        sha256: str,
        storage: platform_providers.StorageProvider,
        *,
        keep: bool,
    ) -> None:
        """Describe the file to stage.

        Args:
            user_id: The owner.
            file_path: The parsed file on disk.
            file_extension: The file's extension, e.g. ``".fit"``.
            sha256: Hex SHA-256 of the file.
            storage: The blob-storage provider.
            keep: Whether the server keeps original files; when it does not, :meth:`stage` stages nothing.
        """
        self._keep = keep
        self._user_id = user_id
        self._file_path = file_path
        self._file_extension = file_extension
        self._sha256 = sha256
        self._storage = storage
        self.file_id: uuid.UUID | None = None
        self.created = False
        self.attached = False

    def stage(self, db: Session) -> uuid.UUID | None:
        """Return the file row's id, staging the row and storing the blob on the first call.

        Args:
            db: The ingestion's session; its open transaction ends first, so no session is open across the blob write.

        Returns:
            The file row's id, or ``None`` when the server keeps no original files.
        """
        if not self._keep:
            return None
        if self.file_id is None:
            db.commit()
            with open(self._file_path, "rb") as source_file:
                file_bytes = source_file.read()
            staged = activity_file_storage_integration.stage_file(
                self._user_id, self._sha256, self._file_extension, file_bytes, self._storage
            )
            self.file_id = staged.ref.file_id
            self.created = staged.created
            logger.debug(
                "Staged the source file of an ingestion",
                extra=core_logger.context(file_id=self.file_id, user_id=self._user_id, created=self.created),
            )
        return self.file_id

    def attach_if_referenced(self, db: Session) -> None:
        """Mark the row attached when an activity staged in this transaction references it.

        A duplicate import stages no activity, so it leaves the row as it found it.

        Args:
            db: The ingestion's session, in the transaction that stored the activity.
        """
        if self.file_id is not None and activity_integration.filter_referenced_file_ids([self.file_id], db):
            activity_file_storage_integration.mark_attached(self.file_id, db)
            self.attached = True

    def release_if_unused(self, db: Session) -> None:
        """Remove the row this ingestion created when no activity ended up referencing it.

        Args:
            db: The ingestion's session; its open transaction ends first.
        """
        if self.file_id is not None and self.created and not self.attached:
            db.commit()
            activity_file_storage_integration.release_unattached(self.file_id, self._storage)
            logger.debug(
                "Released the source file of an ingestion that stored no activity",
                extra=core_logger.context(file_id=self.file_id, user_id=self._user_id),
            )

    def consume(self) -> None:
        """Remove the file from disk, now that it is stored or not wanted."""
        with contextlib.suppress(OSError):
            os.remove(self._file_path)


def store_activities_from_file(
    token_user_id: uuid.UUID,
    file_path: str,
    file_extension: str,
    file_base_name: str,
    db: Session,
    *,
    source: activity_ingestion_contracts.IngestionSource,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> activity_ingestion_contracts.StoredFile | None:
    """Parse a validated, on-disk activity file and persist its activities.

    The single ingestion core shared by every source. By the time it runs the file
    has already been validated and (if it was a ``.gz``) decompressed by the
    calling entry point, so it only resolves the owner, parses the file, enriches
    and persists each activity, retains the source file, and imports any Strava
    bulk-export media.

    It has a single failure contract: it **raises** on any error. The thin entry
    points adapt that to their own contract (the upload entry cleans up and
    re-raises; the provider entry logs and returns ``None``; a bulk import counts
    the failure and keeps the file).

    Args:
        token_user_id: ID of the authenticated user performing the import.
        file_path: Absolute path to the (already validated/decompressed) file.
        file_extension: The file's extension (e.g. ``.gpx``/``.fit``).
        file_base_name: Original base filename (pre-decompression) — the key into
            the Strava bulk-import metadata.
        db: SQLAlchemy database session.
        source: Where the file came from, and any source-specific metadata.
        storage: The blob-storage provider the source file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        The top-level activities stored from the file (a multisport file's parent
        rather than its legs, except a file whose legs were stored on their own
        before groups existed, which returns those legs) and whether the file added
        anything. ``None`` if the file yielded no parseable activity.

    Raises:
        NotFoundError: When the user (or their privacy settings) cannot be found.
        ProcessingError: On an internal parse/persist failure.
    """
    user = users_integration.get_user(token_user_id, db)
    if user is None:
        raise core_exceptions.NotFoundError("User not found")

    user_privacy_settings = users_privacy_settings_integration.get_privacy_settings(user.id, db)
    if user_privacy_settings is None:
        raise core_exceptions.NotFoundError("User privacy settings not found")
    keeps_files = server_settings_integration.get_activity_file_retention(db).keeps_files

    garmin_source = source if isinstance(source, activity_ingestion_contracts.GarminSource) else None
    bulk_source = source if isinstance(source, activity_ingestion_contracts.BulkImportSource) else None
    activity_name = (
        source.activity_name if not isinstance(source, activity_ingestion_contracts.BulkImportSource) else None
    )

    # Parsing takes seconds; end the read transaction so the connection goes back
    # to the pool instead of idling in it.
    db.commit()

    # CPU-bound and sync I/O parsing runs directly: every entry point reaches
    # here on a worker thread (a sync route on Starlette's threadpool, the
    # ingestion worker pool, or a durable job), never on the event loop.
    parsed_file = parse_file(
        token_user_id,
        file_extension,
        file_path,
        isolation,
        activity_name,
        # Only consulted when the file yields no timezone of its own. Without it
        # a GPS-less activity (treadmill, turbo, pool) inherits the *server's*
        # timezone, which is meaningless for an athlete on another continent.
        user.timezone,
        server_settings_schema.Units(user.units),
    )

    if parsed_file is None:
        return None

    # Note: a file that parses but yields no activities is *not* an early return.
    # It still falls through to the retention step below, which consumes the
    # staged input — returning here would leak the temp file into the import
    # directory and have the next run pick it up again.

    # File-based sources (direct upload, generic + Strava bulk import) carry no
    # provider activity id, so their stable identity for idempotency is the
    # SHA-256 of the (already-decompressed) file. Garmin syncs key off the
    # provider id instead, so skip the hash there.
    file_sha256 = core_file_uploads.sha256_file(file_path)
    import_source = activity_contracts.ImportSource(
        channel=source.channel,
        content_hash=None if garmin_source else file_sha256,
        precedence=activity_constants.file_source_precedence(file_extension),
        app=source.app
        if isinstance(source, activity_ingestion_contracts.UploadSource)
        else activity_contracts.SourceApp(),
    )
    retained = _RetainedFile(token_user_id, file_path, file_extension, file_sha256, storage, keep=keeps_files)
    garmin_activity_id = garmin_source.activity_id if garmin_source else None

    def enrich(
        parsed: activity_contracts.ParsedActivity,
        gear: activity_ingestion_contracts.LegGear,
    ) -> None:
        """Re-attach owner privacy defaults, gear, and Garmin ids to one parsed activity, in place.

        Args:
            parsed: The parsed activity, a multisport parent or leg included.
            gear: The gear the source resolved for it.
        """
        activity_ingestion_enrichment_service.enrich_parsed_activity(
            parsed.activity,
            user_id=token_user_id,
            user_privacy_settings=user_privacy_settings,
            db=db,
            from_garmin=garmin_source is not None,
            provider_gear_ids=gear.gear_ids,
            garminconnect_gear_ids=gear.provider_gear_ids,
            garmin_connect_activity_id=garmin_activity_id,
        )

    # What the athlete sees of the file: a multisport file's parent, not its legs.
    created_activities: list[activity_schema.ActivityRead] = []
    # Whether any activity of the file was stored, regrouped or recomputed; the others were already there.
    added = False
    # Manifest rows of a multisport group that the source could not place on a leg.
    unmatched_rows = 0
    if parsed_file.parent is not None:
        parent = parsed_file.parent
        legs = parsed_file.activities
        # A bulk import's manifest can list each leg as an activity of its own, with a copy of the file per listing.
        # Every copy is ingested: the first stores the group and the others meet it by the file's hash and add what
        # their rows say that it lacks, so which copy comes first does not matter.
        group = (bulk_source or activity_ingestion_contracts.BulkImportSource()).group_metadata(
            file_base_name, parent.activity, [leg.activity for leg in legs], file_sha256
        )
        unmatched_rows = group.unmatched
        # Staging the file ends the transaction, so the gear is resolved after it, in the one that stores the group.
        retained_file_id = retained.stage(db)
        # The manifest's type is applied first, so the gear is resolved for the type the activity is stored as.
        if bulk_source is not None:
            bulk_source.apply_metadata(parent.activity, group.parent)
        enrich(parent, activity_ingestion_contracts.LegGear())
        leg_gear = _leg_gear(garmin_source, len(legs))
        for leg, gear, leg_metadata in zip(legs, leg_gear, group.legs, strict=True):
            if bulk_source is not None:
                bulk_source.apply_metadata(leg.activity, leg_metadata)
            # The gear a row names is the leg's own gear, as a single activity's is.
            manifest_gear_ids = activity_ingestion_contracts.bulk_import_gear_ids(leg_metadata)
            enrich(leg, activity_ingestion_contracts.LegGear(manifest_gear_ids) if manifest_gear_ids else gear)
        group_source = dataclasses.replace(
            import_source,
            linked_sources=_linked_sources(
                group.parent,
                session_start=None,
                file_precedence=import_source.precedence,
                leg_metadata=group.legs,
            ),
        )
        parent.source = dataclasses.replace(group_source, retained_file_id=retained_file_id)
        # A leg carries only the identities of its own row: the activity stored for it before groups existed takes them.
        for leg, leg_metadata in zip(legs, group.legs, strict=True):
            leg.source = dataclasses.replace(
                group_source,
                linked_sources=_linked_sources(
                    leg_metadata,
                    session_start=activity_integration.source_session_start(leg.activity.start_time),
                    file_precedence=import_source.precedence,
                ),
            )
        result = activity_integration.ingest_parsed_group(parent, legs, db, allow_recompute=True)
        if result.outcome is activity_contracts.IngestOutcome.BETTER_SOURCE:
            result = _recompute_or_attach(result, parent, parsed_file, db)
            activity_integration.stage_linked_sources(parent, result, db)
        # A stored activity the group took as a leg is recomputed from its leg when the leg is the better record.
        leg_results = [
            _recompute_or_attach(better.result, better.parsed, parsed_file, db) for better in result.better_legs
        ]
        _mark_strava_sources(group_source, result, db)
        created_activities = result.activities
        added = any(_added_something(replaced) for replaced in (result, *leg_results))
        _fill_existing(result, retained_file_id, parsed_file, db)
        _record_import_items(bulk_source, [result, *leg_results], db)
        retained.attach_if_referenced(db)
        # One commit per group: the parent, its legs, the file's attachment and their events land together.
        db.commit()
        for replaced in (result, *leg_results):
            _release_replaced_file(replaced, storage)
    else:
        # Read through the narrowed source rather than a separate boolean: only ``GarminSource`` carries gear.
        activity_gear = (
            activity_ingestion_contracts.LegGear(garmin_source.gear_ids, garmin_source.provider_gear_ids)
            if garmin_source
            else activity_ingestion_contracts.LegGear()
        )
        for parsed in parsed_file.activities:
            # Supplemental metadata from a bulk import's manifest, when there is one.
            activity_metadata = (
                bulk_source.metadata_for(file_base_name, parsed.activity)
                if bulk_source
                else activity_ingestion_contracts.BulkImportMetadata()
            )
            if bulk_source is not None and not bulk_source.should_import(
                parsed.activity,
                activity_metadata,
                activities_in_file=len(parsed_file.activities),
            ):
                continue
            # Staging the file ends the transaction, so the gear is resolved after it, where the activity is stored.
            retained_file_id = retained.stage(db)
            # The manifest's type is applied first, so the gear is resolved for the type the activity is stored as.
            if bulk_source is not None:
                bulk_source.apply_metadata(parsed.activity, activity_metadata)
            # The gear a manifest names is the import's own gear for the activity, as a provider's is.
            manifest_gear_ids = activity_ingestion_contracts.bulk_import_gear_ids(activity_metadata)
            enrich(
                parsed, activity_ingestion_contracts.LegGear(manifest_gear_ids) if manifest_gear_ids else activity_gear
            )

            linked_sources = _linked_sources(
                activity_metadata,
                session_start=activity_integration.source_session_start(parsed.activity.start_time),
                file_precedence=import_source.precedence,
            )
            parsed.source = dataclasses.replace(
                import_source, retained_file_id=retained_file_id, linked_sources=linked_sources
            )
            result = activity_integration.ingest_parsed_activity(parsed, db, allow_recompute=True)
            if result.outcome is activity_contracts.IngestOutcome.BETTER_SOURCE:
                result = _recompute_or_attach(result, parsed, parsed_file, db)
                activity_integration.stage_linked_sources(parsed, result, db)
            _mark_strava_sources(parsed.source, result, db)
            _record_import_items(bulk_source, [result], db)
            created_activities.append(result.activity)
            added = added or _added_something(result)
            _fill_existing(result, retained_file_id, parsed_file, db)
            retained.attach_if_referenced(db)
            # One commit per activity: the row, its components, the file's attachment and the event
            # land together, and a later file failing does not undo this one.
            db.commit()
            _release_replaced_file(result, storage)

    retained.release_if_unused(db)
    retained.consume()

    if bulk_source is not None:
        _finish_bulk_import_file(bulk_source, created_activities, file_base_name, db)

    logger.debug(
        "Stored the activities of a file",
        extra=core_logger.context(user_id=token_user_id, count=len(created_activities)),
    )
    return activity_ingestion_contracts.StoredFile(created_activities, added, unmatched_rows)


#: What a bulk import's item says of each outcome that touched an activity; one that stored nothing has no item.
_ITEM_OUTCOMES = {
    activity_contracts.IngestOutcome.CREATED: activity_ingestion_constants.ImportItemOutcome.CREATED,
    activity_contracts.IngestOutcome.REGROUPED: activity_ingestion_constants.ImportItemOutcome.REGROUPED,
    activity_contracts.IngestOutcome.ATTACHED: activity_ingestion_constants.ImportItemOutcome.ATTACHED,
    activity_contracts.IngestOutcome.BETTER_SOURCE: activity_ingestion_constants.ImportItemOutcome.REPLACED,
}


def _record_import_items(
    source: activity_ingestion_contracts.BulkImportSource | None,
    results: Sequence[activity_contracts.IngestResult],
    db: Session,
) -> None:
    """Stage on a bulk import's job what it did to each activity, in the transaction that stores them.

    Args:
        source: The bulk import, or ``None`` for a file that came another way, which records nothing.
        results: The outcomes of the ingestion, after any recompute or attach of a better source.
        db: The ingestion's session; the caller commits.
    """
    if source is None or source.job_id is None:
        return
    for result in results:
        if (outcome := _ITEM_OUTCOMES.get(result.outcome)) is not None:
            activity_ids = [activity.id for activity in result.activities if activity.id is not None]
            activity_ingestion_import_item_crud.record_activities(source.job_id, activity_ids, outcome, db)


def _added_something(result: activity_contracts.IngestResult) -> bool:
    """Say whether storing one activity added to the owner's data.

    Args:
        result: The outcome of the ingestion, after any recompute or attach of a better source.

    Returns:
        True for a stored activity, a regroup, or a better source recomputed into the stored activity; False for an
        activity that already existed or whose source was only attached.
    """
    return result.outcome in (
        activity_contracts.IngestOutcome.CREATED,
        activity_contracts.IngestOutcome.REGROUPED,
        activity_contracts.IngestOutcome.BETTER_SOURCE,
    )


def _linked_sources(
    activity_metadata: activity_ingestion_contracts.BulkImportMetadata,
    *,
    session_start: datetime | None,
    file_precedence: int,
    leg_metadata: Sequence[activity_ingestion_contracts.BulkImportMetadata] = (),
) -> tuple[activity_contracts.NewSource, ...]:
    """Name the identities a bulk import's metadata says the recording also has.

    Args:
        activity_metadata: Metadata from the source's ``metadata_for``.
        session_start: The recording's start in whole seconds, or ``None`` for a whole file (a multisport activity).
        file_precedence: The precedence of the imported file.
        leg_metadata: The metadata of the legs of a multisport file, whose Strava activities are also the file's.

    Returns:
        The Strava activities the export lists the recording under, each as a Strava source of the bulk import's
        channel: those of its legs first, in leg order, then the recording's own (a multisport file's own row, when no
        leg took it). The first leg's Strava activity is the one a multisport activity links to, as the activity reads
        its first source of a kind,
        and the Garmin Connect activity, as a Garmin source with the start a Garmin Connect sync stores it at, so
        either recognises the activity by its id; empty when the metadata names neither. The Garmin source supplies
        no data of its own, so it ranks with the file, and a better file later still recomputes the activity.
    """
    linked: list[activity_contracts.NewSource] = []
    strava_activity_ids = dict.fromkeys(
        strava_activity_id
        for metadata in (*leg_metadata, activity_metadata)
        if (strava_activity_id := metadata.strava_activity_id) is not None
    )
    for strava_activity_id in strava_activity_ids:
        linked.append(
            activity_contracts.NewSource(
                kind=activity_constants.SOURCE_KIND_STRAVA,
                external_id=strava_activity_id,
                file_sha256=None,
                session_start=None,
                precedence=activity_constants.SOURCE_PRECEDENCE_API,
                channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT,
            )
        )
    garmin_activity_id = activity_metadata.garmin_activity_id
    if garmin_activity_id is not None:
        linked.append(
            activity_contracts.NewSource(
                kind=activity_constants.SOURCE_KIND_GARMIN,
                external_id=garmin_activity_id,
                file_sha256=None,
                session_start=session_start,
                precedence=file_precedence,
                channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT,
            )
        )
    return tuple(linked)


def _mark_strava_sources(
    source: activity_contracts.ImportSource | None, result: activity_contracts.IngestResult, db: Session
) -> None:
    """Make the Strava activities of a bulk import's entry the owner's own once the entry is on its activity.

    Runs after the entry is stored, recomputed from or attached, so unlinking Strava keeps the ids of Strava activities
    a sync stored. It names each activity the result holds: the top-level one, or the stand-alone legs a file's
    sessions were stored as before groups existed. Only a source an activity already holds changes.

    Args:
        source: The entry's source, whose linked sources are the Strava activities the export lists it under.
        result: The final outcome of storing the entry, after any recompute or attach.
        db: The ingestion's session; the caller commits.
    """
    if source is None:
        return
    external_ids = [
        linked.external_id
        for linked in source.linked_sources
        if linked.kind == activity_constants.SOURCE_KIND_STRAVA
        and linked.channel == activity_constants.SOURCE_CHANNEL_BULK_IMPORT
        and linked.external_id is not None
    ]
    if not external_ids:
        return
    for activity in result.activities:
        if activity.id is not None and activity.user_id is not None:
            activity_integration.mark_strava_sources_bulk_imported(activity.id, activity.user_id, external_ids, db)


def _recompute_or_attach(
    result: activity_contracts.IngestResult,
    parsed: activity_contracts.ParsedActivity,
    parsed_file: activity_contracts.ParsedFile,
    db: Session,
) -> activity_contracts.IngestResult:
    """Recompute the activity a better source matched from the source, or attach the source when that cannot be.

    Runs in the transaction, under the lock, that matched. The recompute is refused when the activity changed since or
    its structure differs from the file's; the source is then attached, and the activity keeps its data.

    Args:
        result: The ``BETTER_SOURCE`` outcome naming the activity and the source.
        parsed: The recording: the session, for a multisport file its parent, or the leg a stored activity became.
        parsed_file: The file.
        db: The ingestion's session; the caller commits.

    Returns:
        ``BETTER_SOURCE`` with the replaced file row when recomputed, ``ATTACHED`` when the source was attached.
    """
    activity = result.activity
    source = result.source
    if source is None or activity.user_id is None or activity.id is None:
        raise core_exceptions.ProcessingError("Error recomputing an activity")
    new_file_id = parsed.source.retained_file_id if parsed.source is not None else None
    if activity_ingestion_recompute_service.stage_recompute(
        activity.id, parsed, parsed_file, source, result.replaced_file_id, new_file_id, db
    ):
        recomputed = activity_integration.get_activity(activity.id, db)
        return dataclasses.replace(result, activities=[recomputed if recomputed is not None else activity])
    attached = activity_integration.attach_source(activity.id, activity.user_id, source, db)
    return activity_contracts.IngestResult([attached], activity_contracts.IngestOutcome.ATTACHED, source=source)


def _fill_existing(
    result: activity_contracts.IngestResult,
    file_id: uuid.UUID | None,
    parsed_file: activity_contracts.ParsedFile,
    db: Session,
) -> None:
    """Stage what the activities a file was imported as before lack of it, now that it is parsed again.

    Args:
        result: The outcome of the ingestion; one other than ``EXISTING`` changes nothing.
        file_id: The row the file is retained as, ``None`` when the server keeps no original files.
        parsed_file: The file.
        db: The ingestion's session; the caller commits.
    """
    if result.outcome is not activity_contracts.IngestOutcome.EXISTING or file_id is None:
        return
    for activity in result.activities:
        activity_ingestion_recompute_service.stage_missing_values(activity, file_id, parsed_file, db)


def _release_replaced_file(
    result: activity_contracts.IngestResult, storage: platform_providers.StorageProvider
) -> None:
    """Remove the file a recompute replaced, now that the recompute is committed.

    The recompute marked the file's row ``deleting`` unless another activity references it. An unreachable storage is
    logged, not raised.

    Args:
        result: The outcome of the ingestion.
        storage: The blob-storage provider.
    """
    if result.outcome is not activity_contracts.IngestOutcome.BETTER_SOURCE or result.replaced_file_id is None:
        return
    try:
        activity_file_storage_integration.delete_deleting_file(result.replaced_file_id, storage)
    except platform_providers.StorageBackendUnavailableError as err:
        # The recording is stored: the replaced row stays ``deleting`` for the sweep.
        logger.warning(
            "Could not delete the file a better source replaced",
            exc_info=err,
            extra=core_logger.context(activity_id=result.activity.id, file_id=result.replaced_file_id),
        )


def _leg_gear(
    garmin_source: activity_ingestion_contracts.GarminSource | None, leg_count: int
) -> tuple[activity_ingestion_contracts.LegGear, ...]:
    """Pair each leg of a multisport file with the gear the Garmin sync resolved for it.

    Args:
        garmin_source: The Garmin source of the file, when it came from the sync.
        leg_count: How many legs the file holds.

    Returns:
        One entry per leg, in leg order; entries without gear for a file that is not from the sync, or when the
        sync's count differs from the legs' (none at all included, as Garmin then named no legs).
    """
    no_gear = (activity_ingestion_contracts.LegGear(),) * leg_count
    if garmin_source is None:
        return no_gear
    if len(garmin_source.leg_gear) != leg_count:
        logger.warning(
            "Garmin leg gear does not match the legs of the file, so no leg takes Garmin gear",
            extra=core_logger.context(
                activity_id=garmin_source.activity_id,
                leg_gear_count=len(garmin_source.leg_gear),
                leg_count=leg_count,
            ),
        )
        return no_gear
    return garmin_source.leg_gear


def _finish_bulk_import_file(
    source: activity_ingestion_contracts.BulkImportSource,
    created_activities: list[activity_schema.ActivityRead],
    file_base_name: str,
    db: Session,
) -> None:
    """Log completion of one bulk-import file and import its side artifacts.

    Args:
        source: The bulk-import source, which owns any source-specific follow-up.
        created_activities: Activities persisted from the file.
        file_base_name: The file's original base name.
        db: Database session.
    """
    ids_to_filename = "_".join(str(activity.id) for activity in created_activities)
    logger.debug(
        "Bulk file import: file processed and stored",
        extra=core_logger.context(
            file=file_base_name,
            activity_ids=ids_to_filename,
            activity_count=len(created_activities),
        ),
    )

    # Anything that shipped alongside the file rather than inside it (a Strava
    # export's photos today). The source decides what that means — the pipeline
    # stays format- and provider-agnostic.
    source.import_side_artifacts(created_activities, file_base_name, db)


def store_fileless_entry(
    token_user_id: uuid.UUID,
    entry_id: str,
    db: Session,
    *,
    source: activity_ingestion_contracts.BulkImportSource,
) -> activity_ingestion_contracts.StoredFile:
    """Store an activity a bulk import's manifest lists without a file, as a manual entry that links its identity.

    The activity is built by the source from what the manifest says, given the owner's privacy defaults and the gear the
    manifest names, and stored with the manual source, so a recording of the effort that arrives later replaces its
    numbers. The identities the manifest gives it, such as a Strava activity id, are stored beside the manual source on
    the bulk import's channel, and its ``activity.created`` event carries that channel.

    An entry the owner has already (its identity, or an activity of its effort) is not stored again: the result names
    that activity, gains the identities it lacked (none when it is live Strava data), has any Strava source a sync
    stored for the entry's ids marked as the import's when the activity holds a file, and says nothing was added. The
    activity is committed, and the source's side artifacts, such as photos, follow it, whether it was stored now or
    before, so a rerun heals a photo import that failed.

    Args:
        token_user_id: ID of the importing user.
        entry_id: The id of the entry, one of the source's ``fileless_entries``.
        db: SQLAlchemy database session.
        source: The bulk-import source that lists the entry.

    Returns:
        The stored activity, or the one the owner has already, and whether it was added.

    Raises:
        NotFoundError: When the user, their privacy settings or the entry cannot be found.
        InvalidInputError: When the entry lacks what an activity needs, or has it invalid.
        ProcessingError: On an internal persist failure.
    """
    user = users_integration.get_user(token_user_id, db)
    if user is None:
        raise core_exceptions.NotFoundError("User not found")
    user_privacy_settings = users_privacy_settings_integration.get_privacy_settings(user.id, db)
    if user_privacy_settings is None:
        raise core_exceptions.NotFoundError("User privacy settings not found")

    entry = source.build_fileless_activity(entry_id, user.timezone)
    activity_ingestion_enrichment_service.enrich_parsed_activity(
        entry.activity,
        user_id=token_user_id,
        user_privacy_settings=user_privacy_settings,
        db=db,
        provider_gear_ids=activity_ingestion_contracts.bulk_import_gear_ids(entry.metadata),
    )
    parsed = activity_contracts.ParsedActivity(
        activity=entry.activity,
        source=activity_contracts.ImportSource(
            channel=source.channel,
            precedence=activity_constants.SOURCE_PRECEDENCE_MANUAL,
            linked_sources=_linked_sources(
                entry.metadata, session_start=None, file_precedence=activity_constants.SOURCE_PRECEDENCE_MANUAL
            ),
        ),
    )
    result = activity_integration.ingest_unrecorded_activity(parsed, db)
    _mark_strava_sources(parsed.source, result, db)
    _record_import_items(source, [result], db)
    db.commit()
    logger.debug(
        "Bulk file-less import: entry stored",
        extra=core_logger.context(entry=entry_id, outcome=result.outcome.value, activity_id=result.activity.id),
    )
    # The activity the owner has already is offered too, as a file's is: the media store skips what it has, so a photo
    # a failed run missed is attached by the rerun.
    source.import_side_artifacts(result.activities, entry_id, db)
    return activity_ingestion_contracts.StoredFile(result.activities, _added_something(result))


def validate_prepare_and_store_file(
    token_user_id: uuid.UUID,
    file_path: str,
    db: Session,
    *,
    source: activity_ingestion_contracts.IngestionSource,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> activity_ingestion_contracts.StoredFile | None:
    """Validate, decompress, and store one on-disk activity file — **raising** on failure.

    The shared raising core behind the provider entry
    (:func:`~modules.activities.activity_ingestion.provider_entry_service.store_activity_file`,
    which logs a refused file and returns ``None``) and the bulk import's per-file step, which
    counts the failure and keeps the file. Does no failure handling itself — the
    caller owns the policy.

    A ``.gz`` is decompressed to a temp file that is always removed here; the
    ``.gz`` itself is removed only after a successful import.

    Args:
        token_user_id: ID of the authenticated user performing the import.
        file_path: Absolute path to the activity file to parse.
        db: SQLAlchemy database session.
        source: Where the file came from, and any source-specific metadata.
        storage: The blob-storage provider the source file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        The activities stored from the file and whether it added anything; ``None`` if the file yielded no
        parseable activity.

    Raises:
        UnsupportedFormatError: For an unsupported extension, that of the file inside a ``.gz`` included.
    """
    _, file_extension = os.path.splitext(file_path)
    file_extension = file_extension.lower()

    if file_extension not in core_config.SUPPORTED_FILE_FORMATS:
        raise core_exceptions.UnsupportedFormatError(
            "File extension not supported. Supported file extensions are .gpx, .fit, .tcx and .gz"
        )

    # Defense-in-depth signature check on files queued for
    # processing (Garmin / Strava import paths).
    core_file_uploads.validate_local_file_sync(
        file_path,
        kind=(core_file_uploads.UploadKind.GZIP if file_extension == ".gz" else core_file_uploads.UploadKind.ACTIVITY),
    )

    # The Strava bulk-import metadata is keyed by the original
    # (pre-decompression) base filename — capture it before any ``.gz``
    # handling rewrites the path.
    _, file_base_name = os.path.split(file_path)

    original_path = file_path
    decompressed_path: str | None = None
    try:
        if file_extension == ".gz":
            file_path, file_extension = core_file_uploads.decompress_gzip(original_path)
            decompressed_path = file_path
            file_extension = file_extension.lower()
            if file_extension not in core_config.SUPPORTED_FILE_FORMATS or file_extension == ".gz":
                raise core_exceptions.UnsupportedFormatError("Decompressed file extension is not supported")
            core_file_uploads.validate_local_file_sync(
                file_path,
                kind=core_file_uploads.UploadKind.ACTIVITY,
            )

        created = store_activities_from_file(
            token_user_id,
            file_path,
            file_extension,
            file_base_name,
            db,
            source=source,
            storage=storage,
            isolation=isolation,
        )
        if decompressed_path is not None:
            # The archive is consumed only once its contents are imported, so a
            # failure leaves it for the caller to deal with.
            core_file_uploads.remove_files([original_path])
        return created
    finally:
        if decompressed_path is not None:
            core_file_uploads.remove_files([decompressed_path])
