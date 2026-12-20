"""Core activity ingestion — persist a canonical :class:`ParsedActivity`.

This is the seam that makes parsing irrelevant to the activities core. It accepts
a format-agnostic :class:`~modules.activities.activity.contracts.ParsedActivity`,
persists its contributed components, and publishes ``activity.created``.
"""

import dataclasses
import uuid
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.partial_update as core_partial_update
import core.sanitization as core_sanitization
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.event_publishers as activity_event_publishers
import modules.activities.activity.privacy_service as activity_privacy_service
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.serializers as activity_serializers
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.computation as activities_computation
import modules.activities.contributor_registry as activities_contributor_registry
import modules.activities.contributors as activities_contributors

logger = core_logger.get_logger(__name__)


def _channel(source: activity_contracts.ImportSource | None) -> str | None:
    """Name how a recording arrived.

    Args:
        source: The recording's provenance, or ``None``.

    Returns:
        The channel the provenance names, or ``None`` for a file read again and for a recording with no provenance.
    """
    return source.channel if source is not None and source.channel in activity_constants.SOURCE_CHANNELS else None


def _identity(
    parsed: activity_contracts.ParsedActivity, *, whole_file: bool = False
) -> activity_contracts.NewSource | None:
    """Pick the source an activity is identified by.

    Precedence:

    1. **Strava id**, kept as it is: a Strava activity is stored once.
    2. **Garmin Connect id.** One multi-activity ``.fit`` splits into several activities that all carry the same Garmin
       id, so the id is paired with the recording's start, whole seconds. Without the start every activity after the
       first would be discarded as already stored.
    3. **File hash**, for file sources that carry no provider id (upload, bulk import), paired with the start for the
       same reason.
    4. ``None`` when there is nothing to identify the activity by; it is stored with an unknown source.

    A multisport activity is the only one of its file, so its source stands for the whole file and has no start
    (``whole_file=True``).

    Stays free of any file-format or provider-module coupling: it reads only the core schema and the ``ImportSource``
    contract.

    Args:
        parsed: The parsed activity.
        whole_file: Whether the source stands for the whole file.

    Returns:
        The source to store with the activity, or ``None``.
    """
    activity = parsed.activity
    source = parsed.source
    channel = _channel(source)
    start = core_timezone.to_utc_aware(activity.start_time)
    session_start = None if whole_file or start is None else activity_source_crud.floor_to_second(start)
    if activity.strava_activity_id is not None:
        return activity_contracts.NewSource(
            activity_constants.SOURCE_KIND_STRAVA,
            str(activity.strava_activity_id),
            None,
            None,
            activity_constants.SOURCE_PRECEDENCE_API,
            channel,
        )
    if activity.garminconnect_activity_id is not None:
        return activity_contracts.NewSource(
            activity_constants.SOURCE_KIND_GARMIN,
            str(activity.garminconnect_activity_id),
            None,
            session_start,
            activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
            channel,
        )
    if source is not None and source.content_hash and (whole_file or session_start is not None):
        return activity_contracts.NewSource(
            activity_constants.SOURCE_KIND_FILE, None, source.content_hash, session_start, source.precedence, channel
        )
    return None


def parent_source(parsed: activity_contracts.ParsedActivity) -> activity_contracts.NewSource | None:
    """Pick the source of a multisport activity: the file's alone, with no start.

    Args:
        parsed: The parsed multisport activity.

    Returns:
        The source, or ``None`` when there is nothing to identify the activity by.
    """
    return _identity(parsed, whole_file=True)


def _component_work(
    parsed: activity_contracts.ParsedActivity,
) -> list[tuple[activities_contributors.ActivityIngestionContributor, object]]:
    """Resolve the contributor of each parsed component, before anything is stored.

    Args:
        parsed: The parsed activity.

    Returns:
        The contributor and data of each component that has data.

    Raises:
        ProcessingError: When a component has no registered contributor, so no parsed data is dropped silently.
    """
    work = []
    for key, data in parsed.components.items():
        if data is None:
            continue
        contributor = activities_contributor_registry.get_activity_ingestion_contributor(key)
        if contributor is None:
            logger.debug(
                "No activity ingestion contributor is registered for a parsed component",
                extra=core_logger.context(component=key),
            )
            raise core_exceptions.ProcessingError()
        work.append((contributor, data))
    return work


def _stage_activity(
    parsed: activity_contracts.ParsedActivity,
    component_work: list[tuple[activities_contributors.ActivityIngestionContributor, object]],
    identity: activity_contracts.NewSource | None,
    db: Session,
    *,
    parent: activity_schema.ActivityRead | None = None,
) -> activity_schema.ActivityRead:
    """Stage an activity row, its components and ``activity.created``.

    Args:
        parsed: The parsed activity.
        component_work: The contributors and data from :func:`_component_work`.
        identity: The source stored with the activity, ``None`` for an activity with nothing to identify it, which is
            stored with an unknown source that carries the channel it arrived by.
        db: Database session.
        parent: The stored multisport activity the new activity is a leg of. The leg takes the parent's privacy
            fields.

    Returns:
        The staged activity.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    source = parsed.source
    activity = parsed.activity
    if parent is not None:
        activity = activity.model_copy(
            update={field: getattr(parent, field) for field in activity_constants.PRIVACY_FIELDS}
        )
    created_activity = activity_crud.create_activity(
        activity,
        db,
        source=identity
        if identity is not None
        else dataclasses.replace(activity_contracts.UNKNOWN_SOURCE, channel=_channel(source)),
        parent_activity_id=parent.id if parent is not None else None,
        analysis_version=activities_computation.ANALYSIS_VERSION,
        file_id=source.retained_file_id if source is not None and parent is None else None,
    )

    if created_activity is None:
        logger.debug(
            "store_parsed_activity: create_activity returned no activity",
            extra=core_logger.context(user_id=parsed.activity.user_id),
        )
        raise core_exceptions.ProcessingError("Error creating activity")

    if created_activity.user_id is None:
        logger.debug(
            "store_parsed_activity: created activity has no owner",
            extra=core_logger.context(activity_id=created_activity.id),
        )
        raise core_exceptions.ProcessingError("Error creating activity")

    if source is not None:
        channel = source.channel
    else:
        channel = identity.channel if identity is not None and identity.channel is not None else "unknown"
    logger.debug(
        "Created activity from parsed file",
        extra=core_logger.context(activity_id=created_activity.id, user_id=created_activity.user_id, channel=channel),
    )

    # Contributors only stage, so the parent and children land in one
    # transaction. Unknown keys fail closed before this rather
    # than silently dropping parsed data.
    for contributor, data in component_work:
        contributor.persist(data, created_activity, db)

    logger.debug(
        "Stored parsed activity components",
        extra=core_logger.context(
            activity_id=created_activity.id,
            component_keys=tuple(contributor.key for contributor, _data in component_work),
        ),
    )

    # Stage the domain fact with the rows. Derived work reacts by subscribing to
    # ``activity.created``; this service has no knowledge of what consumes it.
    # When durable jobs are enabled the outbox row joins the caller's
    # transaction and commits with the domain rows; otherwise the event
    # dispatches on the bus after the caller's commit (best-effort — the stored
    # activity is the source of truth).
    activity_event_publishers.publish_activity_created(
        created_activity.id,
        created_activity.user_id,
        db=db,
        source=f"ingest:{channel}",
        parent_activity_id=created_activity.parent_activity_id,
    )
    return created_activity


def _existing_activity(
    identity: activity_contracts.NewSource | None, user_id: uuid.UUID | None, db: Session
) -> activity_schema.ActivityRead | None:
    """Look up the activity a source identity already belongs to.

    Args:
        identity: The source identity, or None.
        user_id: The owner.
        db: Database session.

    Returns:
        The stored activity, or None when there is no identity or it is unused.
    """
    if identity is None or user_id is None:
        return None
    activity_id = activity_source_crud.get_activity_id_by_source(user_id, identity, db)
    existing = activity_crud.get_activity_by_id(activity_id, db) if activity_id is not None else None
    if existing is not None:
        logger.debug(
            "Skipping re-import: source already ingested",
            extra=core_logger.context(source_kind=identity.kind, activity_id=existing.id, user_id=user_id),
        )
    return existing


def _winner_of_the_race(
    err: IntegrityError, identity: activity_contracts.NewSource | None, user_id: uuid.UUID | None, db: Session
) -> activity_schema.ActivityRead:
    """Resolve an insert that lost the race for a source identity: roll back and return the activity that won it.

    The pre-insert lookup is read-then-write, so a concurrent import of the same activity can pass it and both
    inserts race. The unique indexes on ``activity_sources`` are what actually guarantee idempotency; losing that race
    means the other worker stored it, which is precisely the outcome the caller wanted.

    Args:
        err: The integrity error the insert raised.
        identity: The source identity of the activity being stored.
        user_id: The owner.
        db: Database session.

    Returns:
        The activity that won the race.

    Raises:
        ProcessingError: When there is no identity to resolve the conflict by, or the error was another constraint.
    """
    db.rollback()
    if identity is None or user_id is None:
        logger.debug(
            "Integrity error storing a parsed activity: no source to resolve the conflict",
            exc_info=err,
            extra=core_logger.context(user_id=user_id),
        )
        raise core_exceptions.ProcessingError("Error creating activity") from err

    winner = _existing_activity(identity, user_id, db)
    if winner is None:
        # The integrity error was not the source race (some other constraint).
        logger.debug(
            "Integrity error storing a parsed activity: not a source race",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, source_kind=identity.kind),
        )
        raise core_exceptions.ProcessingError("Error creating activity") from err

    logger.debug(
        "Lost the insert race for a source; treating re-import as a no-op",
        extra=core_logger.context(source_kind=identity.kind, activity_id=winner.id, user_id=user_id),
    )
    return winner


def _candidates(
    user_id: uuid.UUID | None, start: datetime | None, end: datetime | None, db: Session
) -> list[activity_contracts.EffortCandidate]:
    """List the owner's top-level activities a recording may be of the same effort as, earliest start first.

    Args:
        user_id: The owner.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        db: Database session.

    Returns:
        The candidates; none for a recording with no owner or no interval.
    """
    if user_id is None or start is None or end is None:
        return []
    return activity_crud.list_effort_candidates(user_id, start, end, activity_constants.EFFORT_LOOKBACK, db)


def _rank(start: datetime, end: datetime, candidate: activity_contracts.EffortCandidate) -> tuple[bool, float]:
    """Rank a candidate that is of the same effort as a recording: the higher, the better the match.

    A visible activity ranks above a hidden one, whatever their overlap, so a duplicate stored hidden before v0.22 is
    matched only when no visible activity is; then the greater overlap ranks higher.

    Args:
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        candidate: The candidate.

    Returns:
        The rank.
    """
    return (
        not candidate.is_hidden,
        activities_computation.overlap_seconds(start, end, candidate.start_time, candidate.end_time),
    )


def _is_match(sport: int, start: datetime, end: datetime, candidate: activity_contracts.EffortCandidate) -> bool:
    """Return whether a candidate is of the same effort as a recording: a compatible sport and the 80 % overlap.

    Args:
        sport: The recording's stored sport type.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        candidate: The candidate.

    Returns:
        ``True`` when it is.
    """
    return activity_constants.sports_compatible(sport, candidate.activity_type) and (
        activities_computation.is_same_effort(start, end, candidate.start_time, candidate.end_time)
    )


def _best_match[CandidateT: activity_contracts.EffortCandidate](
    sport: int,
    start: datetime | None,
    end: datetime | None,
    candidates: Sequence[CandidateT],
) -> CandidateT | None:
    """Pick the candidate a recording is of the same effort as.

    The best ranked match wins (see :func:`_rank`): a visible activity before a hidden one, then the greatest overlap,
    then the earliest start.

    Args:
        sport: The recording's stored sport type.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        candidates: The candidates, earliest start first.

    Returns:
        The matching activity, or ``None``.
    """
    if start is None or end is None:
        return None
    matches = [
        (_rank(start, end, candidate), candidate) for candidate in candidates if _is_match(sport, start, end, candidate)
    ]
    if not matches:
        return None
    return max(matches, key=lambda match: match[0])[1]


def _find_same_effort(
    user_id: uuid.UUID | None,
    sport: int,
    start: datetime | None,
    end: datetime | None,
    db: Session,
    *,
    exclude: Collection[uuid.UUID] = (),
) -> activity_contracts.EffortCandidate | None:
    """Find the owner's activity a recording is of the same effort as.

    Only top-level activities are looked at: a multisport leg is stood for by its parent. The sport must be
    compatible and the recordings must overlap by at least 80 % of the shorter. A visible activity is matched before a
    hidden one; among those the greatest overlap wins.

    Args:
        user_id: The owner.
        sport: The recording's stored sport type.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        db: Database session.
        exclude: Activities that do not count, such as those a profile restore has just stored.

    Returns:
        The matching activity, or ``None`` when the owner has none.
    """
    candidates = [candidate for candidate in _candidates(user_id, start, end, db) if candidate.id not in exclude]
    return _best_match(sport, start, end, candidates)


def _effort_of(parsed: activity_contracts.ParsedActivity, db: Session) -> activity_contracts.EffortCandidate | None:
    """Find the owner's activity a parsed recording is of the same effort as.

    Args:
        parsed: The parsed activity.
        db: Database session.

    Returns:
        The matching activity, or ``None``.
    """
    activity = parsed.activity
    return _find_same_effort(
        activity.user_id,
        activity.activity_type.stored,
        core_timezone.to_utc_aware(activity.start_time),
        core_timezone.to_utc_aware(activity.end_time),
        db,
    )


def refuse_same_effort(
    user_id: uuid.UUID,
    sport: int,
    start: datetime,
    end: datetime,
    db: Session,
    *,
    exclude: Collection[uuid.UUID] = (),
) -> None:
    """Refuse an activity of a time and a sport when the owner already has an activity of the same effort.

    The caller holds the owner's matching lock, so the answer is not outdated before the caller writes.

    Args:
        user_id: The owner.
        sport: The activity's stored sport type.
        start: When the activity starts, aware.
        end: When the activity ends, aware.
        db: Database session.
        exclude: Activities that do not count, such as the one being edited.

    Raises:
        SameEffortExistsError: When the owner has an activity of the same effort; it names that activity.
    """
    candidate = _find_same_effort(user_id, sport, start, end, db, exclude=exclude)
    if candidate is not None:
        raise core_exceptions.SameEffortExistsError(activity_id=candidate.id)


def _is_multisport(parsed: activity_contracts.ParsedActivity) -> bool:
    """Return whether the recording is a multisport activity."""
    return parsed.activity.activity_type is activity_constants.ActivityType.MULTISPORT


def _settle_effort(
    parsed: activity_contracts.ParsedActivity,
    identity: activity_contracts.NewSource | None,
    candidate: activity_contracts.EffortCandidate,
    db: Session,
    *,
    allow_recompute: bool,
) -> activity_contracts.IngestResult:
    """Decide what a recording of an effort the owner already has adds to it.

    A source that is a better record than any the activity holds asks for a recompute (when the caller can do one and
    the recording has the activity's structure); any other source is attached; a recording with no source adds nothing.

    Args:
        parsed: The parsed activity.
        identity: The recording's source, or ``None``.
        candidate: The activity it is of the same effort as.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome.

    Raises:
        ProcessingError: When the activity is gone.
    """
    existing = activity_crud.get_activity_by_id(candidate.id, db)
    if existing is None or existing.user_id is None:
        raise core_exceptions.ProcessingError("Error attaching a source")
    if identity is None:
        return activity_contracts.IngestResult([existing], activity_contracts.IngestOutcome.EXISTING)
    best = activity_source_crud.best_precedence(candidate.id, db)
    same_structure = _is_multisport(parsed) == (
        candidate.activity_type == activity_constants.ActivityType.MULTISPORT.stored
    )
    if allow_recompute and same_structure and identity.precedence > best:
        return activity_contracts.IngestResult(
            [existing],
            activity_contracts.IngestOutcome.BETTER_SOURCE,
            source=identity,
            replaced_file_id=activity_crud.get_file_ids([candidate.id], db).get(candidate.id),
            best_precedence=best,
        )
    attached = activity_privacy_service.attach_source(candidate.id, existing.user_id, identity, db)
    return activity_contracts.IngestResult([attached], activity_contracts.IngestOutcome.ATTACHED, source=identity)


def _stage_linked_sources(
    parsed: activity_contracts.ParsedActivity, result: activity_contracts.IngestResult, db: Session
) -> None:
    """Stage the identities the importer knows the recording also has, on the activity it ended in.

    Whatever the outcome, the sources go on the top-level activity: the stored one, the one matched or the group's
    parent. A recording that ended in several stored activities (the legs of a group stored before groups existed) has
    no one activity to name, so nothing is staged. An identity the user holds already is left where it is.

    Args:
        parsed: The recording; for a group, its parent.
        result: What storing the recording did.
        db: Database session; the caller commits.
    """
    linked = parsed.source.linked_sources if parsed.source is not None else ()
    if not linked or len(result.activities) != 1:
        return
    activity = result.activities[0]
    if activity.id is None or activity.user_id is None:
        return
    staged = False
    for source in linked:
        staged |= activity_source_crud.add_source_if_absent(activity.id, activity.user_id, source, db)
    if staged:
        activity_crud.touch_activity(activity.id, db)


def ingest(
    parsed: activity_contracts.ParsedActivity, db: Session, *, allow_recompute: bool = False
) -> activity_contracts.IngestResult:
    """Stage a parsed activity, or merge it into the effort of the owner's it records.

    Nothing is committed: the caller commits, and the event follows that commit. The owner's matching lock is taken
    first and held to the end of the transaction, so two imports of one user take turns.

    In this order:

    1. The owner already holds the recording's source (the same file or provider activity): ``EXISTING``.
    2. The recording is of the same effort as an activity the owner has: its source is attached to it (``ATTACHED``),
       or, when it is a better record than any the activity holds and ``allow_recompute`` is set, nothing is
       staged and ``BETTER_SOURCE`` asks the caller to recompute.
    3. Otherwise the activity, its components and ``activity.created`` are staged: ``CREATED``.

    Args:
        parsed: The canonical parsed activity to store.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activity it concerns.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    result = _ingest(parsed, db, allow_recompute=allow_recompute)
    _stage_linked_sources(parsed, result, db)
    return result


def _ingest(
    parsed: activity_contracts.ParsedActivity, db: Session, *, allow_recompute: bool
) -> activity_contracts.IngestResult:
    """Stage a parsed activity, or merge it into the effort of the owner's it records, without its linked sources.

    Args:
        parsed: The canonical parsed activity to store.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activity it concerns.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    # Bound before the try so the IntegrityError handler can always read it.
    identity: activity_contracts.NewSource | None = None
    user_id = parsed.activity.user_id
    try:
        if user_id is not None:
            activity_source_crud.lock_user_matching(user_id, db)
        identity = _identity(parsed)
        component_work = _component_work(parsed)
        existing = _existing_activity(identity, user_id, db)
        if existing is not None:
            return activity_contracts.IngestResult(
                [existing], activity_contracts.IngestOutcome.EXISTING, source=identity
            )
        candidate = _effort_of(parsed, db)
        if candidate is not None:
            return _settle_effort(parsed, identity, candidate, db, allow_recompute=allow_recompute)
        created = _stage_activity(parsed, component_work, identity, db)
        return activity_contracts.IngestResult([created], activity_contracts.IngestOutcome.CREATED, source=identity)
    except IntegrityError as err:
        winner = _winner_of_the_race(err, identity, user_id, db)
        return activity_contracts.IngestResult([winner], activity_contracts.IngestOutcome.EXISTING, source=identity)
    except core_exceptions.DomainError:
        # Roll back the in-flight unit of work so no partial rows survive and the
        # session stays clean for the caller (bulk import reuses one session).
        # Caught only to clean up — this layer never constructs the error, and
        # never decides its status.
        db.rollback()
        raise


def ingest_manual(parsed: activity_contracts.ParsedActivity, db: Session) -> activity_schema.ActivityRead:
    """Stage an activity the athlete entered by hand, or refuse it when the owner already has the effort.

    Nothing is committed: the caller commits, and the event follows that commit. The owner's matching lock is taken
    first and held to the end of the transaction, so a manual entry and an import of one user take turns. An entry is
    never attached to an activity of the same effort, as a recording is: the athlete decides what to do with the
    duplicate, so it does not go through :func:`ingest`. It is stored with the manual source, which any later recording
    of the effort outranks. A refusal stages nothing, so the session needs no rollback and the caller's transaction is
    left as it was.

    Args:
        parsed: The canonical parsed activity, with no recording source and no components.
        db: Database session.

    Returns:
        The staged activity.

    Raises:
        SameEffortExistsError: When the owner has an activity of the same effort; it names that activity.
        ProcessingError: When the activity could not be created.
    """
    activity = parsed.activity
    activity_source_crud.lock_user_matching(activity.user_id, db)
    refuse_same_effort(
        activity.user_id,
        activity.activity_type.stored,
        core_timezone.to_utc_aware(activity.start_time),
        core_timezone.to_utc_aware(activity.end_time),
        db,
    )
    return _stage_activity(parsed, _component_work(parsed), activity_contracts.MANUAL_SOURCE, db)


def store_parsed_activity(
    parsed: activity_contracts.ParsedActivity,
    db: Session,
) -> activity_schema.ActivityRead:
    """Stage a parsed activity, or return the activity it is a recording of; see :func:`ingest`.

    A better source of an effort is attached, not recomputed: the caller cannot recompute.

    Args:
        parsed: The canonical parsed activity to store.
        db: Database session.

    Returns:
        The created activity, or the one the recording was merged into.

    Raises:
        ProcessingError: When the activity could not be created.
    """
    return ingest(parsed, db).activity


def ingest_group(
    parent: activity_contracts.ParsedActivity,
    legs: list[activity_contracts.ParsedActivity],
    db: Session,
    *,
    allow_recompute: bool = False,
) -> activity_contracts.IngestResult:
    """Stage a multisport activity with its legs in one unit of work, or merge it into the effort it records.

    Nothing is committed: the caller commits once, so the group lands whole or not at all, and the events follow that
    commit. The parent holds the file's source, a Garmin id or a file hash with no start, and each leg the source of its
    own session, with its start. The legs copy the parent's privacy.

    A group already stored stages nothing and returns its parent, also when another import committed it between this
    one's look for the parent and its look for the legs. A file whose legs were stored on their own before groups
    existed stages nothing either and returns those legs, which a later pass can regroup. A group that records a
    multisport activity the owner has is merged into it like any recording, by its parent's source. A group some of
    whose legs record activities the owner has stored on their own is stored around them: each of those becomes the
    leg it records (``REGROUPED``, see :func:`_regroup_in_place`). A stored activity of the group's time that no leg
    records is not the same effort and stays as it is.

    Args:
        parent: The multisport activity.
        legs: Its legs, in time order.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activities the athlete sees: the stored parent, or the legs found stored on their own.

    Raises:
        ProcessingError: When an activity could not be created.
    """
    result = _ingest_group(parent, legs, db, allow_recompute=allow_recompute)
    _stage_linked_sources(parent, result, db)
    return result


def _ingest_group(
    parent: activity_contracts.ParsedActivity,
    legs: list[activity_contracts.ParsedActivity],
    db: Session,
    *,
    allow_recompute: bool,
) -> activity_contracts.IngestResult:
    """Stage a multisport activity with its legs, or merge it into the effort it records, without linked sources.

    Args:
        parent: The multisport activity.
        legs: Its legs, in time order.
        db: Database session.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        The outcome and the activities the athlete sees.

    Raises:
        ProcessingError: When an activity could not be created.
    """
    # Bound before the try so the IntegrityError handler can always read it.
    parent_identity: activity_contracts.NewSource | None = None
    user_id = parent.activity.user_id
    existing_outcome = activity_contracts.IngestOutcome.EXISTING
    try:
        if user_id is not None:
            activity_source_crud.lock_user_matching(user_id, db)
        parent_identity = parent_source(parent)
        parent_work = _component_work(parent)
        leg_work = [(leg, _identity(leg), _component_work(leg)) for leg in legs]

        existing_parent = _existing_activity(parent_identity, user_id, db)
        if existing_parent is not None:
            return activity_contracts.IngestResult([existing_parent], existing_outcome, source=parent_identity)
        # A leg holds the source of its session, so legs stored on their own before groups existed are found too.
        stored_legs = [
            existing
            for leg, identity, _work in leg_work
            if (existing := _existing_activity(identity, leg.activity.user_id, db)) is not None
        ]
        # A stored leg with a parent is a group another import committed after this one looked for the parent.
        stored_parent_id = next((leg.parent_activity_id for leg in stored_legs if leg.parent_activity_id), None)
        if stored_parent_id is not None:
            stored_parent = activity_crud.get_activity_by_id(stored_parent_id, db)
            return activity_contracts.IngestResult(
                [stored_parent] if stored_parent is not None else [], existing_outcome, source=parent_identity
            )
        if stored_legs:
            return activity_contracts.IngestResult(stored_legs, existing_outcome, source=parent_identity)

        start = core_timezone.to_utc_aware(parent.activity.start_time)
        end = core_timezone.to_utc_aware(parent.activity.end_time)
        multisport = activity_constants.ActivityType.MULTISPORT.stored
        candidates = _candidates(user_id, start, end, db)
        stored_group = _best_match(
            multisport, start, end, [candidate for candidate in candidates if candidate.activity_type == multisport]
        )
        if stored_group is not None:
            return _settle_effort(parent, parent_identity, stored_group, db, allow_recompute=allow_recompute)
        stored_legs_of_effort = _lock_leg_matches(
            user_id, legs, [candidate for candidate in candidates if candidate.activity_type != multisport], db
        )
        if stored_legs_of_effort:
            return _regroup_in_place(
                parent,
                parent_identity,
                parent_work,
                leg_work,
                stored_legs_of_effort,
                db,
                allow_recompute=allow_recompute,
            )

        staged_parent = _stage_activity(parent, parent_work, parent_identity, db)
        for leg, leg_identity, work in leg_work:
            _stage_activity(leg, work, leg_identity, db, parent=staged_parent)
        return activity_contracts.IngestResult(
            [staged_parent], activity_contracts.IngestOutcome.CREATED, source=parent_identity
        )
    except IntegrityError as err:
        winner = _winner_of_the_race(err, parent_identity, user_id, db)
        return activity_contracts.IngestResult([winner], existing_outcome, source=parent_identity)
    except core_exceptions.DomainError:
        db.rollback()
        raise


def _lock_leg_matches(
    user_id: uuid.UUID | None,
    legs: Sequence[activity_contracts.ParsedActivity],
    candidates: Sequence[activity_contracts.EffortCandidate],
    db: Session,
) -> dict[int, activity_schema.ActivityRead]:
    """Find, and lock, the activities stored on their own that legs of a multisport recording are recordings of.

    A stored activity corresponds to the leg of a compatible sport it is of the same effort as, best ranked first (see
    :func:`_rank`), one leg per activity and one activity per leg. Those still on their own when locked are kept.

    Args:
        user_id: The owner.
        legs: The recording's legs, in time order.
        candidates: The owner's top-level activities of the recording's time that are not multisport ones.
        db: Database session.

    Returns:
        The locked stored activity by the index of the leg it records.
    """
    pairs: list[tuple[tuple[bool, float], int, activity_contracts.EffortCandidate]] = []
    for index, leg in enumerate(legs):
        start = core_timezone.to_utc_aware(leg.activity.start_time)
        end = core_timezone.to_utc_aware(leg.activity.end_time)
        if start is None or end is None:
            continue
        pairs.extend(
            (_rank(start, end, candidate), index, candidate)
            for candidate in candidates
            if _is_match(leg.activity.activity_type.stored, start, end, candidate)
        )
    # A stable sort: equal ranks keep the legs' order, then the candidates' start order.
    pairs.sort(key=lambda pair: pair[0], reverse=True)
    matched: dict[int, uuid.UUID] = {}
    for _rank_of_pair, index, candidate in pairs:
        if index not in matched and candidate.id not in matched.values():
            matched[index] = candidate.id
    if user_id is None or not matched:
        return {}
    locked = {
        activity.id: activity for activity in activity_crud.lock_standalone_activities(user_id, matched.values(), db)
    }
    return {index: locked[activity_id] for index, activity_id in matched.items() if activity_id in locked}


def _regroup_in_place(
    parent: activity_contracts.ParsedActivity,
    parent_identity: activity_contracts.NewSource | None,
    parent_work: list[tuple[activities_contributors.ActivityIngestionContributor, object]],
    leg_work: list[
        tuple[
            activity_contracts.ParsedActivity,
            activity_contracts.NewSource | None,
            list[tuple[activities_contributors.ActivityIngestionContributor, object]],
        ]
    ],
    stored: dict[int, activity_schema.ActivityRead],
    db: Session,
    *,
    allow_recompute: bool,
) -> activity_contracts.IngestResult:
    """Stage a multisport recording around the activities of its legs the owner stored on their own.

    The parent is stored from the file, with the file's source, and so is every leg the owner does not have, each with
    ``activity.created``. Each stored activity becomes the leg it records, keeping its id, its edits, media, gear and
    sources, while its likes and comments move to the parent: it takes the parent and its privacy (its ``version``
    moves, a change of who can see it is audited) and ``activity.updated`` names what changed. The group takes the
    strictest privacy of the stored activities and of the owner's defaults the recording carries, so nothing becomes
    more visible than it was.

    The leg's source is attached to its stored activity, unless it is a better record than any the activity holds and
    the caller can recompute: it is then handed back in ``better_legs``, and nothing of it is staged.

    Args:
        parent: The multisport recording.
        parent_identity: The parent's source.
        parent_work: The parent's components.
        leg_work: Each leg with its source and components, in time order.
        stored: The locked stored activity by the index of the leg it records.
        db: Database session; the caller commits.
        allow_recompute: Whether the caller can recompute an activity from a better source.

    Returns:
        ``REGROUPED`` with the new parent.

    Raises:
        ProcessingError: When an activity could not be created.
    """
    privacy = activity_privacy_service.most_private([*stored.values(), parent.activity])
    staged_parent = _stage_activity(
        dataclasses.replace(parent, activity=parent.activity.model_copy(update=privacy.model_dump(exclude_unset=True))),
        parent_work,
        parent_identity,
        db,
    )
    if staged_parent.user_id is None:
        raise core_exceptions.ProcessingError("Error creating activity")
    user_id = staged_parent.user_id
    for index, (leg, identity, work) in enumerate(leg_work):
        if index not in stored:
            _stage_activity(leg, work, identity, db, parent=staged_parent)
    adopted = {}
    for before, after in activity_privacy_service.adopt_legs(
        user_id, [activity.id for activity in stored.values()], staged_parent.id, privacy, db
    ):
        changed = sorted(core_partial_update.changed_field_names(before, after, activity_constants.PRIVACY_FIELDS))
        activity_event_publishers.publish_activity_updated(
            after.id,
            user_id,
            db,
            changed_fields=["parent_activity_id", *changed],
            source=f"ingest:{parent.source.channel if parent.source is not None else 'unknown'}",
        )
        adopted[after.id] = after
    file_ids = activity_crud.get_file_ids(list(adopted), db)
    better_legs = []
    for index, activity in stored.items():
        leg, identity, _work = leg_work[index]
        if identity is None:
            continue
        best = activity_source_crud.best_precedence(activity.id, db)
        if allow_recompute and identity.precedence > best:
            result = activity_contracts.IngestResult(
                [adopted[activity.id]],
                activity_contracts.IngestOutcome.BETTER_SOURCE,
                source=identity,
                replaced_file_id=file_ids.get(activity.id),
                best_precedence=best,
            )
            better_legs.append(activity_contracts.BetterLeg(leg, result))
        else:
            activity_privacy_service.attach_source(activity.id, user_id, identity, db)
    logger.debug(
        "Stored a multisport recording around activities of its legs stored on their own",
        extra=core_logger.context(activity_id=staged_parent.id, user_id=user_id, count=len(stored)),
    )
    return activity_contracts.IngestResult(
        [staged_parent],
        activity_contracts.IngestOutcome.REGROUPED,
        source=parent_identity,
        better_legs=tuple(better_legs),
    )


def attach_if_same_effort(
    user_id: uuid.UUID, source: activity_contracts.NewSource, sport: int, start: datetime, end: datetime, db: Session
) -> bool:
    """Attach a source to the owner's activity of the same effort, if there is one, before its data is fetched.

    For a provider whose data costs calls to fetch: the summary says enough to know the owner has the effort. Takes
    the matching lock, so it is not at odds with an import running at the same time. Nothing is committed.

    Args:
        user_id: The owner.
        source: The recording's source.
        sport: The recording's stored sport type.
        start: When the recording starts, aware.
        end: When the recording ends, aware.
        db: Database session; the caller commits.

    Returns:
        ``True`` when the owner already held the source or it was attached; ``False`` when the effort is new to them.
    """
    activity_source_crud.lock_user_matching(user_id, db)
    if activity_source_crud.get_activity_id_by_source(user_id, source, db) is not None:
        return True
    candidate = _find_same_effort(user_id, sport, start, end, db)
    if candidate is None:
        return False
    activity_privacy_service.attach_source(candidate.id, user_id, source, db)
    return True


def restore_match(
    user_id: uuid.UUID,
    activity: activity_contracts.ActivityCore,
    sources: Collection[activity_contracts.NewSource],
    db: Session,
    *,
    exclude: Collection[uuid.UUID] = (),
) -> uuid.UUID | None:
    """Return the owner's activity an archive restores again, by a source or by the same effort.

    A multisport activity is matched by effort only against multisport activities: activities of its legs stored on
    their own are not the group, which is restored around them.

    Args:
        user_id: The owner.
        activity: The archived activity.
        sources: Its archived sources.
        db: Database session.
        exclude: Activities the restore has stored itself, which do not count.

    Returns:
        The activity's id, or ``None`` when the owner has none.
    """
    for source in sources:
        found = activity_source_crud.get_activity_id_by_source(user_id, source, db)
        if found is not None and found not in exclude:
            return found
    start = core_timezone.to_utc_aware(activity.start_time)
    end = core_timezone.to_utc_aware(activity.end_time)
    multisport = activity_constants.ActivityType.MULTISPORT.stored
    is_group = activity.activity_type is activity_constants.ActivityType.MULTISPORT
    candidates = [
        candidate
        for candidate in _candidates(user_id, start, end, db)
        if candidate.id not in exclude and (not is_group or candidate.activity_type == multisport)
    ]
    match = _best_match(activity.activity_type.stored, start, end, candidates)
    return None if match is None else match.id


def _holds(value: object) -> bool:
    """Return whether an owner-filled field holds a value: an empty text or gear list holds none."""
    return value not in (None, "", ())


def _carried_fields(
    kept: activity_contracts.MergeCandidate, merged: activity_contracts.MergeCandidate
) -> tuple[str, ...]:
    """Return the owner-filled fields a merge carries from the merged activity to the kept one.

    The description of live Strava data is Strava API data, which only its owner may see. A kept activity that is
    not live Strava data is not after the merge either, so others may see it: it does not take such a description,
    and one that differs from its own is no conflict. Two live Strava copies merge into live Strava data, which stays
    its owner's only, so their fields carry as any pair's do.

    Args:
        kept: The activity the merge keeps.
        merged: The activity merged into it.

    Returns:
        The fields, in the order of :data:`~modules.activities.activity.constants.MERGE_CARRIED_FIELDS`.
    """
    if merged.is_live_strava and not kept.is_live_strava:
        return tuple(field for field in activity_constants.MERGE_CARRIED_FIELDS if field != "description")
    return activity_constants.MERGE_CARRIED_FIELDS


def _merge_plan_of(
    first: activity_contracts.MergeCandidate, second: activity_contracts.MergeCandidate
) -> activity_contracts.MergePlan | None:
    """Return how two activities would merge, when they are of one effort and of the same structure.

    The kept activity is the one with the better source, then a visible one before a hidden one (a duplicate stored
    hidden before v0.22), then the one stored first. A multisport activity merges only with a multisport activity.

    Args:
        first: One activity.
        second: The other.

    Returns:
        The plan, with the carried fields (:func:`_carried_fields`) both hold with different values; ``None`` when
        they do not merge.
    """
    multisport = activity_constants.ActivityType.MULTISPORT.stored
    if (first.activity_type == multisport) != (second.activity_type == multisport):
        return None
    if not _is_match(first.activity_type, first.start_time, first.end_time, second):
        return None
    kept, merged = sorted(
        (first, second),
        key=lambda candidate: (-candidate.precedence, candidate.is_hidden, candidate.created_at, candidate.id),
    )
    conflicts = tuple(
        field
        for field in _carried_fields(kept, merged)
        if _holds(getattr(kept, field))
        and _holds(getattr(merged, field))
        and getattr(kept, field) != getattr(merged, field)
    )
    return activity_contracts.MergePlan(kept.id, merged.id, conflicts)


@dataclasses.dataclass(frozen=True)
class _MergeWork:
    """A merge of two activities, and the owner-filled fields it writes.

    Attributes:
        plan: The pair.
        values: The fields the kept activity and its legs take, by activity.
    """

    plan: activity_contracts.MergePlan
    values: dict[uuid.UUID, dict[str, object]]


def _missing_fields(
    kept: activity_contracts.MergeCandidate, merged: activity_contracts.MergeCandidate
) -> dict[str, object]:
    """Return the owner-filled fields the merged activity holds and the kept one does not.

    Args:
        kept: The activity the merge keeps.
        merged: The activity merged into it.

    Returns:
        The carried fields (:func:`_carried_fields`) the kept activity takes.
    """
    return {
        field: getattr(merged, field)
        for field in _carried_fields(kept, merged)
        if not _holds(getattr(kept, field)) and _holds(getattr(merged, field))
    }


def _add_leg_texts(
    into: activity_contracts.MergeCandidate,
    leg: activity_contracts.MergeCandidate,
    values: dict[str, object],
) -> None:
    """Add a deleted leg's description and private notes to what an activity takes, after any other text it has.

    Args:
        into: The activity that takes the texts.
        leg: The leg.
        values: The fields ``into`` takes so far; changed in place.
    """
    for field in _carried_fields(into, leg):
        text = getattr(leg, field)
        if field == "gear_ids" or not _holds(text):
            continue
        held = values.get(field, getattr(into, field))
        if held != text:
            values[field] = f"{held}\n\n{text}" if _holds(held) else text


def _merge_work(
    first: activity_contracts.MergeCandidate,
    second: activity_contracts.MergeCandidate,
    user_id: uuid.UUID,
    db: Session,
) -> _MergeWork | None:
    """Return the merge of two activities with that of their legs, when they merge.

    The kept activity takes the fields it lacks. Each leg of the merged activity goes with it, so the kept leg it is a
    recording of (a compatible sport and the 80 % overlap, one leg each) takes its texts, and its gear when it has
    none. A leg the kept activity has no recording of leaves its texts to the kept activity and no gear, as a
    multisport activity has one per leg. Different texts are kept one after the other.

    Args:
        first: One activity.
        second: The other.
        user_id: The owner.
        db: Database session.

    Returns:
        The merge, with a conflict for each text that would be longer than its field holds; ``None`` when the two do
        not merge.
    """
    plan = _merge_plan_of(first, second)
    if plan is None:
        return None
    kept, merged = (first, second) if plan.kept_id == first.id else (second, first)
    values = {kept.id: _missing_fields(kept, merged)}
    if plan.conflicts or kept.activity_type != activity_constants.ActivityType.MULTISPORT.stored:
        return _MergeWork(plan, values)
    kept_legs = activity_crud.list_leg_merge_candidates(user_id, kept.id, db)
    legs: list[activity_contracts.LegMerge] = []
    for leg in activity_crud.list_leg_merge_candidates(user_id, merged.id, db):
        kept_leg = _best_match(leg.activity_type, leg.start_time, leg.end_time, kept_legs)
        into = kept if kept_leg is None else kept_leg
        taken = values.setdefault(into.id, {})
        if kept_leg is not None:
            kept_legs.remove(kept_leg)
            taken.update(_missing_fields(kept_leg, leg))
        _add_leg_texts(into, leg, taken)
        legs.append(activity_contracts.LegMerge(leg.id, into.id))
    too_long = {
        field
        for taken in values.values()
        for field, value in taken.items()
        if isinstance(value, str) and len(value) > core_sanitization.MAX_MARKDOWN_LENGTH
    }
    return _MergeWork(dataclasses.replace(plan, conflicts=tuple(sorted(too_long)), legs=tuple(legs)), values)


def plan_merges(user_id: uuid.UUID, db: Session) -> list[activity_contracts.MergePlan]:
    """Pair a user's top-level activities that are of one effort, each activity in one pair without a conflict at most.

    Each activity, earliest start first, is paired with the best of the later ones it merges with: one with no
    conflict before one with, then the same rank ingestion matches by. A pair with a conflict never merges, so its
    activities stay free to pair with another. An activity of more than two of one effort is paired again once its
    pair is merged.

    Args:
        user_id: The owner.
        db: Database session.

    Returns:
        The pairs, those with conflicts included.
    """
    candidates = activity_crud.list_merge_candidates(user_id, db)
    paired: set[uuid.UUID] = set()
    plans: list[activity_contracts.MergePlan] = []
    for index, first in enumerate(candidates):
        if first.id in paired:
            continue
        best: tuple[tuple[bool, bool, float], activity_contracts.MergeCandidate] | None = None
        for second in candidates[index + 1 :]:
            # Earliest start first: none after this one overlaps, and one of no length matches only within its second.
            if second.start_time.replace(microsecond=0) > first.end_time:
                break
            plan = None if second.id in paired else _merge_plan_of(first, second)
            if plan is None:
                continue
            rank = (not plan.conflicts, *_rank(first.start_time, first.end_time, second))
            if best is None or rank > best[0]:
                best = (rank, second)
        work = _merge_work(first, best[1], user_id, db) if best is not None else None
        if work is not None:
            plans.append(work.plan)
            if not work.plan.conflicts:
                paired.update((work.plan.kept_id, work.plan.merged_id))
    return plans


def _stored_as_duplicate_of(
    activity: activity_contracts.MergeCandidate, other: activity_contracts.MergeCandidate
) -> bool:
    """Return whether an activity was stored as a duplicate of the other before v0.22, which stored such one hidden.

    Before v0.22 an activity was stored hidden when another of its owner's activities already started at the same
    instant, so an activity hidden for that reason, and not by its owner, is one stored after the other at its start.

    Args:
        activity: The activity that may be the duplicate.
        other: The activity of the same effort it is merged with.

    Returns:
        True when the activity starts at the other's start and was stored after it.
    """
    return activity.start_time == other.start_time and activity.created_at > other.created_at


def merge(plan: activity_contracts.MergePlan, user_id: uuid.UUID, db: Session, *, source: str) -> bool:
    """Stage the merge of two activities of one effort, and publish what it changed.

    The pair is locked and planned again, so a merge only goes ahead while the activities still exist, are still of
    one effort, keep the same one and hold no conflicting owner-filled field. The kept activity takes each carried
    field (:func:`_carried_fields`) it has none of from the other, and the strictest privacy of the two: it is hidden
    when either is, unless that one is hidden only as a duplicate stored before v0.22 (:func:`_stored_as_duplicate_of`).
    The merged activity's likes and comments move to the kept one, a person's earliest like staying. Its legs, when it
    is a multisport activity, are deleted with it, and their texts and gear go where :func:`_merge_work` says. The
    legs of a kept multisport activity take its privacy, and each one that changed gets one ``activity.updated`` event.
    The caller holds the owner's matching lock and commits.

    Args:
        plan: The pair, as :func:`plan_merges` gave it.
        user_id: The owner.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        True when the activities were merged; False when the pair no longer merges as planned.
    """
    locked = activity_crud.lock_merge_candidates(user_id, (plan.kept_id, plan.merged_id), db)
    if len(locked) != 2:
        return False
    kept, merged = locked[plan.kept_id], locked[plan.merged_id]
    work = _merge_work(kept, merged, user_id, db)
    if work is None or work.plan != plan or plan.conflicts:
        return False
    values = work.values.pop(plan.kept_id)
    reads = [activity_crud.get_activity_by_id(activity_id, db) for activity_id in (plan.kept_id, plan.merged_id)]
    privacy = activity_serializers.to_update_values(
        activity_privacy_service.most_private([read for read in reads if read is not None])
    )
    values.update({field: value for field, value in privacy.items() if field in activity_constants.PRIVACY_FIELDS})
    values["is_hidden"] = any(
        activity.is_hidden and not _stored_as_duplicate_of(activity, other)
        for activity, other in ((kept, merged), (merged, kept))
    )
    before, after, deleted, legs = activity_privacy_service.merge(plan.kept_id, plan.merged_id, user_id, values, db)
    changed = sorted(core_partial_update.changed_field_names(before, after, values))
    if changed:
        activity_event_publishers.publish_activity_updated(
            plan.kept_id, user_id, db, changed_fields=changed, source=source
        )
    taken_by_leg = {leg_id: taken for leg_id, taken in work.values.items() if taken}
    leg_changes: dict[uuid.UUID, set[str]] = {}
    for leg_before, leg_after in [*legs, *activity_crud.write_leg_values(user_id, taken_by_leg, db)]:
        leg_changes.setdefault(leg_after.id, set()).update(
            field
            for field in (*activity_constants.PRIVACY_FIELDS, *activity_constants.MERGE_CARRIED_FIELDS)
            if getattr(leg_before, field) != getattr(leg_after, field)
        )
    for leg_id, leg_fields in sorted(leg_changes.items()):
        activity_event_publishers.publish_activity_updated(
            leg_id, user_id, db, changed_fields=sorted(leg_fields), source=source
        )
    activity_event_publishers.publish_activities_deleted(deleted, user_id, db, source=source)
    return True
