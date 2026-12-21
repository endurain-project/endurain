"""Reprocess one stored activity in place from its retained source file.

A reprocess runs the file through today's parsers and analysis again and writes the result over what an older
analysis stored: the parser-derived columns, the samples, laps, sets and workout steps. It never touches what the
owner, a provider or geocoding owns, so the activity keeps its id, media, comments and public links, and an activity it
only rewrites keeps its ``version`` (an open edit's ``ETag`` stays valid). The one exception is a multi-session file
whose sessions were stored as activities of their own: the reprocess creates the multisport activity they are the legs
of, and each leg's ``version`` moves as it takes the parent's privacy, a changed visibility audited.

It publishes no event, as :func:`~modules.activities.activity.integration_service.restore_activity` does not: the
activity is not new, so ``activity.created`` would notify the owner again, and the one derived artifact a change can
invalidate, the map thumbnail, is cleared and left for the thumbnail backfill to render again.

No database session is open while the file is read or parsed. A short session reads what the parse needs, then one
transaction writes the activity (a multisport activity with the legs it holds the file of, as they were stored
together) and commits. A leg with a retained file of its own, the owner's recording of it that a regroup kept, is
reprocessed from that file alone, and its parent's reprocess leaves it out, so which file a leg's values come from
does not depend on which of the two the walk visits first.

A leg can also keep a file under its own id from before file rows existed. One that differs from its parent's file is
the leg's own recording, a stored activity a regroup in place made a leg: the leg adopts it as its own file row,
whether the walk reaches the leg or its parent first. One with the same SHA-256 is a copy of the multisport file a
regroup of legacy legs left behind: it is deleted, and the leg takes its values from the parent's file.
"""

import dataclasses
import os
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.hashing as core_hashing
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_storage.contracts as activity_file_storage_contracts
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.pipeline_service as activity_ingestion_pipeline_service
import modules.activities.activity_ingestion.recompute_service as activity_ingestion_recompute_service
import modules.activities.computation as activities_computation
import modules.server_settings.schema as server_settings_schema
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)

#: The only retained format whose parser reads the sensors a file names.
_SENSOR_FILE_EXTENSION = ".fit"


def _apply_reprocess(item: activity_ingestion_recompute_service.Work, db: Session) -> bool:
    """Write the derived values a fresh analysis of an activity's file computed, while it still has that file.

    Args:
        item: The stored activity and what its file yields for it.
        db: Database session.

    Returns:
        ``True`` when the activity exists, still references the file that was read and took the values.
    """
    return activity_integration.apply_reprocessed_analysis(
        item.activity_id,
        item.parsed.activity,
        activities_computation.ANALYSIS_VERSION,
        item.expected_file_id,
        db,
    )


def _apply_restored(item: activity_ingestion_recompute_service.Work, db: Session) -> bool:
    """Write what a file fetched again computes for an activity, whatever analysis its values came from.

    The activity is staged as not analysed yet first, so the derived write's version check passes; it still holds
    only while the activity references the file row the caller attached in the same transaction.

    Args:
        item: The stored activity and what the file yields for it.
        db: Database session, in the transaction that attached the file.

    Returns:
        ``True`` when the activity exists, references that file and took the values.
    """
    activity_integration.reset_analysis_version(item.activity_id, db)
    return _apply_reprocess(item, db)


class ReprocessOutcome(StrEnum):
    """What a reprocess did with one activity.

    Attributes:
        REPROCESSED: The activity was recomputed from its file and written.
        NO_FILE: There is no activity to read or it has no retained file (a Strava API import, a manual entry, a leg
            of a multisport activity whose file is kept under its parent), or the activity was deleted, recomputed
            from a better source or reprocessed while its file was read.
        NO_SESSION: The file holds no session that starts where the activity does; nothing was written.
        FAILED: The file could not be parsed; nothing was written.
    """

    REPROCESSED = "reprocessed"
    NO_FILE = "no_file"
    NO_SESSION = "no_session"
    FAILED = "failed"


@dataclass(frozen=True)
class _Target:
    """What the parse and the match need to know about the stored activity.

    Attributes:
        user_id: The owner.
        start_time: When the activity starts.
        is_parent: Whether the activity is a multisport activity.
        legs: The ID and start of each leg the parent's file is reprocessed for, in start order: every leg without a
            retained file of its own.
        is_leg: Whether the activity is a leg of a multisport activity.
        timezone: The parser's fallback timezone: the activity's stored one, which is the owner's at import for a file
            without a zone of its own, so an owner who moved since does not shift the activity's local times; the
            owner's current one only for an activity stored without a zone.
        units: The owner's measurement units.
        file: The retained file row the activity references, ``None`` for an activity whose file has no row.
        parent_sha256: For a leg, the SHA-256 of the file row its parent references; ``None`` for any other activity
            and for a leg whose parent has no file row.
        garminconnect_activity_id: The Garmin Connect activity the activity was synced from, ``None`` for any other.
    """

    user_id: uuid.UUID
    start_time: datetime
    is_parent: bool
    legs: tuple[tuple[uuid.UUID, datetime], ...]
    is_leg: bool
    timezone: str | None
    units: server_settings_schema.Units
    file: activity_file_storage_contracts.ActivityFileRef | None
    parent_sha256: str | None
    garminconnect_activity_id: int | None


def _read_target(activity_id: uuid.UUID) -> _Target | None:
    """Read what a reprocess needs of an activity and its owner in one short session.

    Args:
        activity_id: The activity.

    Returns:
        The target, or ``None`` when the activity or its owner does not exist.
    """
    with core_database.SessionLocal() as db:
        activity = activity_integration.get_activity(activity_id, db)
        if activity is None or activity.user_id is None:
            return None
        owner = users_integration.get_user(activity.user_id, db)
        if owner is None:
            return None
        leg_ids = activity_integration.get_leg_ids_by_parent([activity_id], db).get(activity_id, [])
        legs_with_a_file = activity_integration.get_file_ids(leg_ids, db)
        legs = []
        for leg_id in leg_ids:
            leg = activity_integration.get_activity(leg_id, db)
            if leg is not None and leg_id not in legs_with_a_file:
                legs.append((leg_id, activity_ingestion_recompute_service.start_of(leg)))
        parent_id = activity.parent_activity_id
        file_ids = activity_integration.get_file_ids(
            [activity_id] if parent_id is None else [activity_id, parent_id], db
        )
        refs = activity_file_storage_integration.resolve_refs(list(file_ids.values()), db)
        file = refs.get(file_ids[activity_id]) if activity_id in file_ids else None
        parent_file = refs.get(file_ids[parent_id]) if parent_id is not None and parent_id in file_ids else None
        return _Target(
            user_id=activity.user_id,
            start_time=activity_ingestion_recompute_service.start_of(activity),
            is_parent=bool(leg_ids),
            legs=tuple(legs),
            is_leg=parent_id is not None,
            timezone=activity.timezone or owner.timezone,
            units=server_settings_schema.Units(owner.units),
            file=file,
            parent_sha256=parent_file.sha256 if parent_file is not None else None,
            garminconnect_activity_id=activity.garminconnect_activity_id,
        )


def _parse(
    target: _Target, extension: str, data: bytes, isolation: platform_providers.IsolationProvider
) -> activity_contracts.ParsedFile | None:
    """Parse a retained file as an upload by its owner would have been.

    Args:
        target: The stored activity.
        extension: The retained file's extension, which names its format.
        data: The retained file's bytes.
        isolation: The isolation provider the file is parsed on.

    Returns:
        The parsed file.

    Raises:
        DomainError: When the file cannot be parsed.
    """
    with tempfile.TemporaryDirectory(prefix="activity-reprocess-") as work_dir:
        path = os.path.join(work_dir, f"activity{extension}")
        with open(path, "wb") as file:
            file.write(data)
        return activity_ingestion_pipeline_service.parse_file(
            target.user_id, extension, path, isolation, None, target.timezone, target.units
        )


def fill_heart_rate_source(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> bool:
    """Read the heart-rate source an activity's retained file names and store it where the file serves an activity.

    The source is the whole file's, so the sessions of the file are not matched to the stored activities: the activity
    takes it with its legs that have no file of their own, in one transaction, each only while it has an average heart
    rate and no source. No session is open while the file is read and parsed, and nothing is written when the activity
    references another file by then.

    Args:
        activity_id: The activity that references the file.
        storage: The blob-storage provider the file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        ``True`` when an activity took the source; ``False`` when the activity is gone or references no file, its file
        is of a format that names no sensor or names none, or nothing was left to write.

    Raises:
        OriginalFileMissingError: When the file's bytes are gone from storage.
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
        DomainError: When the file cannot be parsed.
    """
    target = _read_target(activity_id)
    if target is None or target.file is None or target.file.extension.lower() != _SENSOR_FILE_EXTENSION:
        return False
    stored_file = activity_file_storage_integration.read_file(activity_id, target.file, storage)
    if stored_file is None:
        raise core_exceptions.OriginalFileMissingError("The retained file of the activity is gone from storage")
    parsed_file = _parse(target, *stored_file, isolation)
    if parsed_file is None:
        return False
    recordings = parsed_file.activities if parsed_file.parent is None else [parsed_file.parent, *parsed_file.activities]
    source = next(
        (
            recording.activity.heart_rate_source
            for recording in recordings
            if recording.activity.heart_rate_source is not None
        ),
        None,
    )
    if source is None:
        return False
    with core_database.SessionLocal() as db:
        filled = activity_integration.fill_heart_rate_source(activity_id, target.file.file_id, source, db)
        db.commit()
    logger.debug(
        "Read the heart-rate source of an activity from its file",
        extra=core_logger.context(activity_id=activity_id, count=filled),
    )
    return filled > 0


def _match(
    activity_id: uuid.UUID, target: _Target, parsed_file: activity_contracts.ParsedFile
) -> list[tuple[uuid.UUID, activity_contracts.ParsedActivity]] | None:
    """Pair each stored activity with the parsed one it was stored from.

    A multisport activity takes the file's parent and each of its legs without a file of their own the file's leg that
    starts where it does. Any other activity, a leg stored on its own before groups existed and a leg with a file of
    its own included, takes the session of its file that starts where it does.

    Args:
        activity_id: The stored activity.
        target: What is known of it.
        parsed_file: What its file yields.

    Returns:
        The pairs, or ``None`` when any stored activity has no session to match.
    """
    sessions = list(parsed_file.activities)
    if not target.is_parent:
        session = activity_ingestion_recompute_service.take_session(target.start_time, sessions)
        return None if session is None else [(activity_id, session)]
    if parsed_file.parent is None:
        return None
    pairs = [(activity_id, parsed_file.parent)]
    for leg_id, leg_start in target.legs:
        session = activity_ingestion_recompute_service.take_session(leg_start, sessions)
        if session is None:
            return None
        pairs.append((leg_id, session))
    return pairs


def _write_regrouped(
    user_id: uuid.UUID,
    parent_id: uuid.UUID,
    parent: activity_contracts.ParsedActivity,
    work: Sequence[activity_ingestion_recompute_service.Work],
    file_id: uuid.UUID,
    source: activity_contracts.ImportSource,
    apply: activity_ingestion_recompute_service.Apply,
) -> uuid.UUID | None:
    """Write the new parent, its adopted legs and their reprocessed values in one transaction.

    The transaction takes the owner's matching lock first, as an import does, so an import of the same file that is
    matching commits first and its parent is seen here, or it waits and matches the regrouped one.

    Args:
        user_id: The owner.
        parent_id: The ID the parent is stored under.
        parent: The parsed multisport activity, with the hash of its file as its source.
        work: The stored legs and what the file yields for each, in start order.
        file_id: The retained file row the parent references, attached in the same transaction.
        source: The parent's source, whose hash is the file's and whose precedence is its format's; each leg's file
            source of that file takes the precedence.
        apply: Writes one leg's values, and says whether it was there to take them.

    Returns:
        The new parent's ID when committed, ``None`` when nothing was written because a leg is gone or no longer
        standalone, or the parent's key is already stored.
    """
    parent_components = activity_ingestion_recompute_service.components_of(parent)
    with core_database.SessionLocal() as db:
        activity_integration.lock_user_matching(user_id, db)
        staged = activity_integration.regroup_legs(
            parent, [item.activity_id for item in work], db, activity_id=parent_id, file_id=file_id
        )
        if staged is None:
            db.rollback()
            return None
        activity_file_storage_integration.mark_attached(file_id, db)
        # A leg's file is its parent's: a leg that references the parent's row, as legs a profile restore gave the
        # multisport file do, leaves it to the parent before its derived write, which expects no file row.
        activity_integration.detach_file([item.activity_id for item in work], file_id, db)
        if source.content_hash is not None:
            for item in work:
                activity_integration.set_file_source_precedence(
                    item.activity_id, source.content_hash, source.precedence, db
                )
        for contributor, data in parent_components:
            contributor.persist(data, staged, db)
        if not activity_ingestion_recompute_service.stage(work, apply, db):
            db.rollback()
            return None
        db.commit()
    logger.debug(
        "Committed a regrouped multisport activity",
        extra=core_logger.context(activity_id=staged.id, count=len(work)),
    )
    return staged.id


def _candidates(
    target: _Target, parsed_file: activity_contracts.ParsedFile, db: Session
) -> dict[uuid.UUID, activity_schema.ActivityRead]:
    """Return the owner's activities that could have been stored for a leg of a file.

    A candidate has no parent and no legs, and starts within the tolerance of a leg's start.

    Args:
        target: The activity whose file it is.
        parsed_file: What the file yields.
        db: Database session.

    Returns:
        The candidates by id.
    """
    return {
        candidate.id: candidate
        for leg in parsed_file.activities
        for candidate in activity_integration.list_standalone_activities_starting_between(
            target.user_id,
            leg.activity.start_time - activity_ingestion_recompute_service.START_TOLERANCE,
            leg.activity.start_time + activity_ingestion_recompute_service.START_TOLERANCE,
            db,
        )
    }


def _pair_legs(starts: dict[uuid.UUID, datetime], parsed_file: activity_contracts.ParsedFile) -> list[uuid.UUID] | None:
    """Pair each leg of a file with the stored activity that starts closest to it, each activity at most once.

    Args:
        starts: The start of each stored activity that recorded the file.
        parsed_file: What the file yields.

    Returns:
        The activity of each leg, in the legs' order, or ``None`` when a leg has none within the tolerance.
    """
    unpaired = dict(starts)
    siblings = []
    for leg in parsed_file.activities:
        closest = min(
            unpaired,
            key=lambda candidate_id: abs(unpaired[candidate_id] - leg.activity.start_time),
            default=None,
        )
        if (
            closest is None
            or abs(unpaired[closest] - leg.activity.start_time) > activity_ingestion_recompute_service.START_TOLERANCE
        ):
            return None
        siblings.append(closest)
        del unpaired[closest]
    return siblings


def _find_siblings(
    target: _Target,
    parsed_file: activity_contracts.ParsedFile,
    content_hash: str,
    storage: platform_providers.StorageProvider,
) -> list[uuid.UUID] | None:
    """Find the stored activity each parsed leg was stored as, from a copy of the file each keeps.

    A sibling belongs to the same user, has no parent and no legs, starts within the tolerance of its leg and
    retains a file with the same SHA-256 as the one being reprocessed. A file with a row is compared by the row's
    SHA-256; one without is read and hashed, with no session open.

    Args:
        target: The activity being reprocessed.
        parsed_file: What its file yields.
        content_hash: The SHA-256 of the file.
        storage: The blob-storage provider the files are retained in.

    Returns:
        The sibling of each leg of the file, in the legs' order, or ``None`` when any leg has none.
    """
    with core_database.SessionLocal() as db:
        candidates = {
            candidate_id: activity_ingestion_recompute_service.start_of(candidate)
            for candidate_id, candidate in _candidates(target, parsed_file, db).items()
        }
        file_ids = activity_integration.get_file_ids(list(candidates), db)
        refs = activity_file_storage_integration.resolve_refs(list(file_ids.values()), db)
    same_file = {}
    for candidate_id, start in candidates.items():
        ref = refs.get(file_ids[candidate_id]) if candidate_id in file_ids else None
        if ref is not None:
            matches = ref.sha256 == content_hash
        else:
            stored_file = activity_file_storage_integration.read_file(candidate_id, None, storage)
            matches = stored_file is not None and core_hashing.sha256_hex(stored_file[1]) == content_hash
        if matches:
            same_file[candidate_id] = start
    return _pair_legs(same_file, parsed_file)


def _find_synced_siblings(target: _Target, parsed_file: activity_contracts.ParsedFile) -> list[uuid.UUID] | None:
    """Find the stored activity each parsed leg was synced as, from the Garmin Connect activity they share.

    The Garmin sync stored each session of a multisport activity under the multisport activity's Garmin id before
    groups existed, and kept no file a sibling could be told by. A sibling belongs to the same user, has no parent and
    no legs, starts within the tolerance of its leg and was synced from the same Garmin Connect activity as the target.

    Args:
        target: The activity whose file was fetched again.
        parsed_file: What the file yields.

    Returns:
        The sibling of each leg of the file, in the legs' order, or ``None`` when the target was not synced from Garmin
        Connect or any leg has none.
    """
    if target.garminconnect_activity_id is None:
        return None
    with core_database.SessionLocal() as db:
        candidates = _candidates(target, parsed_file, db)
    return _pair_legs(
        {
            candidate_id: activity_ingestion_recompute_service.start_of(candidate)
            for candidate_id, candidate in candidates.items()
            if candidate.garminconnect_activity_id == target.garminconnect_activity_id
        },
        parsed_file,
    )


def _write_group(
    target: _Target,
    siblings: Sequence[uuid.UUID],
    parsed_file: activity_contracts.ParsedFile,
    parent: activity_contracts.ParsedActivity,
    extension: str,
    data: bytes,
    source: activity_contracts.ImportSource,
    apply: activity_ingestion_recompute_service.Apply,
    storage: platform_providers.StorageProvider,
) -> uuid.UUID | None:
    """Stage a multi-session file and write a new multisport activity over the activities its legs were stored as.

    The file is staged as a retained file row first, with no session open, so the parent never exists without it, and
    attached in the transaction that writes the group. If that stages nothing or raises, a row this call created is
    removed again. A crash after staging leaves a ``pending`` row the daily sweep removes.

    Args:
        target: The activity whose file it is, one of the legs.
        siblings: The stored activity of each leg of the file, in the legs' order.
        parsed_file: What the file yields.
        parent: The file's multisport activity.
        extension: The file's extension.
        data: The file's bytes.
        source: The parent's source, with the file's hash and its format's precedence.
        apply: Writes one leg's values, and says whether it was there to take them.
        storage: The blob-storage provider the file is retained in.

    Returns:
        The new parent's ID when committed, ``None`` when nothing was written because the group changed or its key
        is taken.

    Raises:
        DomainError: When a component has no registered contributor.
    """
    work = activity_ingestion_recompute_service.plan(list(zip(siblings, parsed_file.activities, strict=True)))
    parent_id = uuid.uuid4()
    content_hash = core_hashing.sha256_hex(data)
    staged_file = activity_file_storage_integration.stage_file(target.user_id, content_hash, extension, data, storage)
    try:
        written = _write_regrouped(
            target.user_id,
            parent_id,
            dataclasses.replace(parent, source=source),
            work,
            staged_file.ref.file_id,
            source,
            apply,
        )
    except BaseException:
        if staged_file.created:
            activity_file_storage_integration.release_unattached(staged_file.ref.file_id, storage)
        raise
    if written is None and staged_file.created:
        activity_file_storage_integration.release_unattached(staged_file.ref.file_id, storage)
    return written


def _regroup(
    activity_id: uuid.UUID,
    target: _Target,
    parsed_file: activity_contracts.ParsedFile,
    parent: activity_contracts.ParsedActivity,
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> ReprocessOutcome | None:
    """Regroup the legs a multi-session file was stored as under a new multisport activity, and reprocess them.

    The group is written as :func:`_write_group` says. Only after the commit are the legs' copies, which the legs hold
    under their own IDs while their file has no row, deleted. A crash after the commit leaves spare leg copies, which
    the sweep of the ``processed`` files keeps, as it keeps every leg's, and the release that removes that layout
    deletes.

    Args:
        activity_id: The activity being reprocessed, one of the legs.
        target: What is known of it.
        parsed_file: What its file yields.
        parent: The file's multisport activity.
        extension: The retained file's extension.
        data: The retained file's bytes.
        storage: The blob-storage provider the files are retained in.

    Returns:
        What was done, or ``None`` when the legs cannot be regrouped and the activity is to be reprocessed alone.

    Raises:
        DomainError: When a component has no registered contributor.
    """
    content_hash = core_hashing.sha256_hex(data)
    siblings = _find_siblings(target, parsed_file, content_hash, storage)
    if siblings is None or activity_id not in siblings:
        logger.warning(
            "Not regrouping a legacy multisport leg: a leg of its file has no stored sibling with the same file",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return None
    source = activity_contracts.ImportSource(
        channel="reprocess", content_hash=content_hash, precedence=activity_constants.file_source_precedence(extension)
    )
    parent_id = _write_group(target, siblings, parsed_file, parent, extension, data, source, _apply_reprocess, storage)
    if parent_id is None:
        logger.warning(
            "Not regrouping a legacy multisport leg: the group changed or its key is taken",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return None
    for sibling in siblings:
        activity_file_storage_integration.delete_legacy_activity_file(sibling, storage)
    logger.info(
        "Regrouped legacy multisport legs under a new parent",
        extra=core_logger.context(activity_id=parent_id, user_id=target.user_id, count=len(siblings)),
    )
    return ReprocessOutcome.REPROCESSED


def _adopt(
    activity_id: uuid.UUID,
    target: _Target,
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> activity_file_storage_contracts.ActivityFileRef | None:
    """Adopt the file an activity stored before file rows existed, at the key it already has.

    One transaction under the owner's matching lock, so an import that is matching sees the activity either without
    the row or with it, never a recompute refused halfway: the row (the user's live row of the same bytes when there
    is one), the activity's reference to it, the precedence of the activity's file source from the file's format and,
    for an activity with no source, the file's. The reference is set only while the activity has no file row and is
    below the current analysis version, the condition the derived write holds to: a better source that recomputed it
    since stamped that version, and may have kept no file and deleted this one. Then, with no session open, the
    activity's own blob is resolved: the row names it, or names the blob of the same bytes that came first and this
    one is deleted.

    Args:
        activity_id: The activity.
        target: What is known of it.
        extension: The file's extension.
        data: The file's bytes.
        storage: The blob-storage provider.

    Returns:
        The file row the activity references now, or ``None`` when it was deleted, took a file row or was recomputed
        meanwhile, and nothing was adopted.
    """
    sha256 = core_hashing.sha256_hex(data)
    with core_database.SessionLocal() as db:
        activity_integration.lock_user_matching(target.user_id, db)
        staged = activity_file_storage_integration.stage_adoption(
            activity_id, target.user_id, sha256, extension, len(data), db
        )
        if not activity_integration.set_file_id(
            activity_id, staged.ref.file_id, db, below_analysis_version=activities_computation.ANALYSIS_VERSION
        ):
            # The rollback also drops a row this adoption created.
            db.rollback()
            return None
        activity_file_storage_integration.mark_attached(staged.ref.file_id, db)
        activity_integration.set_file_source_precedence(
            activity_id, sha256, activity_constants.file_source_precedence(extension), db
        )
        activity_integration.add_restored_file_source(activity_id, extension, sha256, db)
        db.commit()
    activity_file_storage_integration.settle_adopted_file(activity_id, staged, data, storage)
    logger.debug(
        "Adopted the retained file of an activity",
        extra=core_logger.context(activity_id=activity_id, file_id=staged.ref.file_id, shared=not staged.created),
    )
    return staged.ref


def _settle_leg_files(
    target: _Target, parent_sha256: str, storage: platform_providers.StorageProvider
) -> tuple[_Target, list[uuid.UUID]]:
    """Tell the file each leg without a file row keeps under its own id, if any, as its own recording or a spare copy.

    Reads the files with no session open. A file that differs from the parent's is the leg's own recording: it is
    adopted as the leg's file row (see :func:`_adopt`), and the leg leaves the parent's reprocess, to be reprocessed
    from that file on its own visit. A copy of the parent's file leaves the leg in, and is deleted once the parent's
    reprocess commits.

    Args:
        target: The multisport activity.
        parent_sha256: The SHA-256 of its file.
        storage: The blob-storage provider.

    Returns:
        The target without the legs that keep a recording of their own, and the legs that keep a spare copy.
    """
    legs = []
    spare = []
    for leg_id, leg_start in target.legs:
        stored_file = activity_file_storage_integration.read_file(leg_id, None, storage)
        if stored_file is not None and core_hashing.sha256_hex(stored_file[1]) != parent_sha256:
            _adopt(leg_id, target, *stored_file, storage)
            continue
        if stored_file is not None:
            spare.append(leg_id)
        legs.append((leg_id, leg_start))
    return dataclasses.replace(target, legs=tuple(legs)), spare


def _refused(activity_id: uuid.UUID, target: _Target, err: core_exceptions.DomainError) -> ReprocessOutcome:
    """Log a file the analysis refused and say so.

    Args:
        activity_id: The activity.
        target: What is known of it.
        err: The refusal.

    Returns:
        ``FAILED``.
    """
    logger.warning(
        "Could not reprocess an activity: its retained file was refused",
        exc_info=err,
        extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
    )
    return ReprocessOutcome.FAILED


def reprocess_activity(
    activity_id: uuid.UUID,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> ReprocessOutcome:
    """Recompute one activity from its retained file and write it over the stored values.

    An activity whose file has no row yet is adopted first (see :func:`_adopt`), unless the file regroups its legs
    under a parent, which keeps the file in a row of its own. Adoption is independent of what the file yields: a
    file that cannot be parsed, or holds no session for the activity, is adopted all the same. It commits before the
    write, which then expects the adopted row, so the write is not refused by the reference adoption just set. A leg
    whose file without a row is a copy of its parent's adopts nothing: the copy is deleted, as the parent keeps the
    file. Any other such file of a leg is its own recording and is adopted, by the leg's visit or its parent's
    (see :func:`_settle_leg_files`). A leg with a file row of its own is reprocessed from it as one session.

    The write holds only while the activity is below the current analysis version and references the file that was
    read, so a better source that recomputed it meanwhile is not overwritten.

    Args:
        activity_id: The activity to reprocess.
        storage: The blob-storage provider the source file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        What was done; for anything but ``REPROCESSED`` no derived value was written.

    Raises:
        ServiceUnavailableError: When the parse could not run (its process crashed or could not start), which says
            nothing of the file, so the walk retries the activity.
    """
    target = _read_target(activity_id)
    stored_file = (
        activity_file_storage_integration.read_file(activity_id, target.file, storage) if target is not None else None
    )
    if target is None or stored_file is None:
        logger.debug(
            "Nothing to reprocess: no activity or no retained file", extra=core_logger.context(activity_id=activity_id)
        )
        return ReprocessOutcome.NO_FILE
    extension, data = stored_file
    sha256 = core_hashing.sha256_hex(data)
    if target.file is None and target.is_leg and sha256 == target.parent_sha256:
        activity_file_storage_integration.delete_legacy_activity_file(activity_id, storage)
        logger.debug(
            "Deleted a leg's spare copy of its multisport activity's file",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return ReprocessOutcome.NO_FILE
    spare_legs: list[uuid.UUID] = []
    if target.is_parent:
        target, spare_legs = _settle_leg_files(target, sha256, storage)

    parsed_file = None
    refusal: core_exceptions.DomainError | None = None
    try:
        parsed_file = _parse(target, extension, data, isolation)
        if parsed_file is not None and parsed_file.parent is not None and not target.is_parent and not target.is_leg:
            regrouped = _regroup(activity_id, target, parsed_file, parsed_file.parent, extension, data, storage)
            if regrouped is not None:
                return regrouped
    except core_exceptions.ServiceUnavailableError:
        raise
    except core_exceptions.DomainError as err:
        refusal = err

    file = target.file
    if file is None:
        file = _adopt(activity_id, target, extension, data, storage)
        if file is None:
            logger.debug(
                "Nothing was adopted: the activity was deleted, took a file or was recomputed meanwhile",
                extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
            )
            return ReprocessOutcome.NO_FILE
    if refusal is not None:
        return _refused(activity_id, target, refusal)

    try:
        pairs = None if parsed_file is None else _match(activity_id, target, parsed_file)
        plan = (
            None
            if pairs is None or parsed_file is None
            else activity_ingestion_recompute_service.plan(pairs, {activity_id: file.file_id})
        )
    except core_exceptions.DomainError as err:
        return _refused(activity_id, target, err)
    if plan is None:
        logger.warning(
            "Could not reprocess an activity: its file has no session that starts where it does",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return ReprocessOutcome.NO_SESSION

    if not activity_ingestion_recompute_service.write(plan, _apply_reprocess):
        logger.warning(
            "Nothing was reprocessed: an activity was deleted, recomputed or reprocessed meanwhile",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return ReprocessOutcome.NO_FILE
    for leg_id in spare_legs:
        activity_file_storage_integration.delete_legacy_activity_file(leg_id, storage)
    return ReprocessOutcome.REPROCESSED


def _attach(
    target: _Target,
    pairs: Sequence[tuple[uuid.UUID, activity_contracts.ParsedActivity]],
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> activity_ingestion_constants.RestoreOutcome:
    """Stage a file fetched again, attach it to the activity it records and write what it computes.

    The file is staged with no session open. One transaction under the owner's matching lock then points the activity
    at it, while the activity still has no file row or still references the row whose blob was lost, which is marked
    for deletion unless another activity references it; marks it attached; and writes the activity, and the legs of a
    multisport activity, from it. A row this call created is removed again when nothing was written.

    Args:
        target: The activity, as read before the file was parsed.
        pairs: The stored activity, first, and each of its legs with what the file yields for it.
        extension: The file's extension.
        data: The file's bytes.
        storage: The blob-storage provider the file is retained in.

    Returns:
        ``RESTORED`` when committed, ``CHANGED`` when the activity was deleted or took another file meanwhile.

    Raises:
        DomainError: When a component has no registered contributor.
    """
    activity_id = pairs[0][0]
    replaced = target.file.file_id if target.file is not None else None
    content_hash = core_hashing.sha256_hex(data)
    staged_file = activity_file_storage_integration.stage_file(target.user_id, content_hash, extension, data, storage)
    file_id = staged_file.ref.file_id
    try:
        work = activity_ingestion_recompute_service.plan(pairs, {activity_id: file_id})
        with core_database.SessionLocal() as db:
            activity_integration.lock_user_matching(target.user_id, db)
            if replaced is None:
                attached = activity_integration.set_file_id(activity_id, file_id, db)
            else:
                attached = activity_integration.replace_file_id(activity_id, replaced, file_id, db)
            if attached:
                if replaced is not None:
                    activity_file_storage_integration.mark_unreferenced(replaced, db)
                activity_file_storage_integration.mark_attached(file_id, db)
                attached = activity_ingestion_recompute_service.stage(work, _apply_restored, db)
            if attached:
                db.commit()
            else:
                db.rollback()
    except BaseException:
        if staged_file.created:
            activity_file_storage_integration.release_unattached(file_id, storage)
        raise
    if not attached:
        if staged_file.created:
            activity_file_storage_integration.release_unattached(file_id, storage)
        return activity_ingestion_constants.RestoreOutcome.CHANGED
    if replaced is not None:
        activity_file_storage_integration.delete_deleting_file(replaced, storage)
    logger.info(
        "Restored the original file of an activity",
        extra=core_logger.context(activity_id=activity_id, user_id=target.user_id, file_id=file_id),
    )
    return activity_ingestion_constants.RestoreOutcome.RESTORED


def restore_file(
    activity_id: uuid.UUID,
    extension: str,
    data: bytes,
    channel: str,
    storage: platform_providers.StorageProvider,
    isolation: platform_providers.IsolationProvider,
) -> activity_ingestion_constants.RestoreOutcome:
    """Retain again the original file of an activity, fetched again from where it came from.

    A file row whose blob is in storage, or a file stored before rows existed, is the activity's still: nothing is
    written. A row whose blob was lost takes the same bytes back under its key and nothing else changes. Any other
    file is parsed with no session open: the legs of a multisport file that were synced on their own before groups
    existed, which share the target's Garmin Connect activity, are regrouped under a new multisport activity that
    keeps the file; otherwise the activity takes the file, replacing the row whose blob was lost, and is recomputed
    from it. Values the owner, a provider or geocoding owns stay as they are, and ``version`` does not move.

    Args:
        activity_id: The activity, which must not be a leg: a leg's file is its multisport activity's.
        extension: The file's extension, which names its format.
        data: The file's bytes.
        channel: How the file arrived, one of the ``SOURCE_CHANNEL_*`` constants, recorded on a regrouped parent's
            source.
        storage: The blob-storage provider the file is retained in.
        isolation: The isolation provider the file is parsed on.

    Returns:
        What was done.

    Raises:
        ServiceUnavailableError: When the parse could not run, which says nothing of the file.
        DomainError: When a component has no registered contributor.
    """
    target = _read_target(activity_id)
    if target is None or target.is_leg:
        return activity_ingestion_constants.RestoreOutcome.CHANGED
    if target.file is not None:
        if activity_file_storage_integration.has_blob(target.file, storage):
            return activity_ingestion_constants.RestoreOutcome.PRESENT
        if activity_file_storage_integration.restore_blob(target.file, data, storage):
            return activity_ingestion_constants.RestoreOutcome.RESTORED
    elif activity_file_storage_integration.read_file(activity_id, None, storage) is not None:
        return activity_ingestion_constants.RestoreOutcome.PRESENT
    try:
        parsed_file = _parse(target, extension, data, isolation)
    except core_exceptions.ServiceUnavailableError:
        raise
    except core_exceptions.DomainError as err:
        logger.warning(
            "Could not restore the original file of an activity: the file was refused",
            exc_info=err,
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return activity_ingestion_constants.RestoreOutcome.NO_MATCH
    if parsed_file is None:
        return activity_ingestion_constants.RestoreOutcome.NO_MATCH
    if parsed_file.parent is not None and not target.is_parent:
        siblings = _find_synced_siblings(target, parsed_file)
        if siblings is not None and activity_id in siblings:
            source = activity_contracts.ImportSource(
                channel=channel,
                content_hash=core_hashing.sha256_hex(data),
                precedence=activity_constants.file_source_precedence(extension),
            )
            parent_id = _write_group(
                target, siblings, parsed_file, parsed_file.parent, extension, data, source, _apply_restored, storage
            )
            if parent_id is None:
                return activity_ingestion_constants.RestoreOutcome.CHANGED
            logger.info(
                "Regrouped synced multisport legs under a new parent that keeps their restored file",
                extra=core_logger.context(activity_id=parent_id, user_id=target.user_id, count=len(siblings)),
            )
            return activity_ingestion_constants.RestoreOutcome.RESTORED
    pairs = _match(activity_id, target, parsed_file)
    if pairs is None:
        logger.warning(
            "Could not restore the original file of an activity: the file has no session that starts where it does",
            extra=core_logger.context(activity_id=activity_id, user_id=target.user_id),
        )
        return activity_ingestion_constants.RestoreOutcome.NO_MATCH
    return _attach(target, pairs, extension, data, storage)
