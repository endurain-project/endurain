"""Recompute stored activities from a parsed file: the shared steps of a reprocess and of a better source.

A reprocess runs a retained file through today's parsers again; a better source is a file, just parsed, of an effort
the owner already has. Both write the same things over a stored activity: its derived columns, its streams, laps,
sets and workout steps, and clear a map thumbnail whose route changed. They differ in what else changes and who owns the
transaction, so the steps are here and the two callers stay apart: the reprocess imports the pipeline to parse, the
pipeline imports this to recompute, and neither imports the other.

The recompute of an activity from a better source (:func:`stage_recompute`) runs on the pipeline's own session,
under the owner's matching lock, and the pipeline commits. It publishes no event and writes no audit row, as the
reprocess does: the activity is not new, and a client refetches by ``updated_at``.

A file that is already an activity's own changes no value it has. What the activity lacks of it, because it was stored
before that was read, is filled in: the heart-rate source (:func:`stage_missing_heart_rate_source`) and the pool
lengths (:func:`stage_missing_pool_lengths`).
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.timezone as core_timezone
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_storage.integration_service as activity_file_storage_integration
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.computation as activities_computation
import modules.activities.contributor_registry as activities_contributor_registry
import modules.activities.contributors as activities_contributors

logger = core_logger.get_logger(__name__)

#: How far a stored start may be from the parsed one and still be the same session: activities imported before
#: sub-second times were kept stored whole seconds.
START_TOLERANCE = timedelta(seconds=1)


#: Writes the new values of one stored activity and says whether it was there to take them.
Apply = Callable[["Work", Session], bool]


@dataclass(frozen=True)
class Work:
    """One stored activity, its freshly parsed counterpart and the contributors that store its components.

    Attributes:
        activity_id: The stored activity.
        parsed: What the file yields for it.
        components: The contributor and data of each parsed component that has data.
        expected_file_id: The retained file row the stored activity referenced when its file was read, ``None`` for one
            with no file row; a reprocess writes only while the activity still references it.
    """

    activity_id: uuid.UUID
    parsed: activity_contracts.ParsedActivity
    components: tuple[tuple[activities_contributors.ActivityIngestionContributor, object], ...]
    expected_file_id: uuid.UUID | None = None


def start_of(activity: activity_schema.ActivityRead) -> datetime:
    """Return an activity's start as an aware UTC instant.

    Args:
        activity: The stored activity.

    Returns:
        Its start time.
    """
    start = core_timezone.to_utc_aware(activity.start_time)
    if start is None:
        raise core_exceptions.ProcessingError("The activity has no start time")
    return start


def take_session(
    start_time: datetime, candidates: list[activity_contracts.ParsedActivity]
) -> activity_contracts.ParsedActivity | None:
    """Remove and return the candidate that starts where a stored activity does.

    Args:
        start_time: The stored activity's start.
        candidates: The parsed activities not yet matched.

    Returns:
        The closest candidate within the tolerance, or ``None`` when none starts there.
    """
    closest = min(candidates, key=lambda candidate: abs(candidate.activity.start_time - start_time), default=None)
    if closest is None or abs(closest.activity.start_time - start_time) > START_TOLERANCE:
        return None
    candidates.remove(closest)
    return closest


def get_served_legs(leg_ids: Sequence[uuid.UUID], db: Session) -> tuple[tuple[uuid.UUID, datetime], ...]:
    """Return the legs whose values come from their multisport activity's file: those without a file of their own.

    Args:
        leg_ids: The legs of one multisport activity.
        db: Database session.

    Returns:
        The id and start of each, in the given order.
    """
    legs_with_a_file = activity_integration.get_file_ids(leg_ids, db)
    legs = []
    for leg_id in leg_ids:
        leg = activity_integration.get_activity(leg_id, db)
        if leg is not None and leg_id not in legs_with_a_file:
            legs.append((leg_id, start_of(leg)))
    return tuple(legs)


def match_file(
    activity_id: uuid.UUID,
    start_time: datetime,
    legs: Sequence[tuple[uuid.UUID, datetime]] | None,
    parsed_file: activity_contracts.ParsedFile,
) -> list[tuple[uuid.UUID, activity_contracts.ParsedActivity]] | None:
    """Pair a stored activity with the parsed one its own file was stored from.

    A multisport activity takes the file's parent and each of its served legs the file's leg that starts where it does.
    Any other activity, a leg stored on its own before groups existed and a leg with a file of its own included, takes
    the session of its file that starts where it does.

    Args:
        activity_id: The stored activity.
        start_time: When it starts.
        legs: The served legs of a multisport activity (:func:`get_served_legs`); ``None`` for any other activity.
        parsed_file: What its file yields.

    Returns:
        The pairs, or ``None`` when any stored activity has no session to match.
    """
    sessions = list(parsed_file.activities)
    if legs is None:
        session = take_session(start_time, sessions)
        return None if session is None else [(activity_id, session)]
    if parsed_file.parent is None:
        return None
    pairs = [(activity_id, parsed_file.parent)]
    for leg_id, leg_start in legs:
        session = take_session(leg_start, sessions)
        if session is None:
            return None
        pairs.append((leg_id, session))
    return pairs


def components_of(
    parsed: activity_contracts.ParsedActivity,
) -> tuple[tuple[activities_contributors.ActivityIngestionContributor, object], ...]:
    """Resolve the contributor of every component of a parsed activity before anything is written.

    Args:
        parsed: The parsed activity.

    Returns:
        The contributor and data of each component that has data.

    Raises:
        ProcessingError: When a component has no registered contributor, so parsed data is never dropped silently.
    """
    components = []
    for key, data in parsed.components.items():
        if data is None:
            continue
        contributor = activities_contributor_registry.get_activity_ingestion_contributor(key)
        if contributor is None:
            raise core_exceptions.ProcessingError(f"No contributor stores the {key} component")
        components.append((contributor, data))
    return tuple(components)


def plan(
    pairs: Sequence[tuple[uuid.UUID, activity_contracts.ParsedActivity]],
    expected_file_ids: Mapping[uuid.UUID, uuid.UUID | None] | None = None,
) -> list[Work]:
    """Resolve the contributor of every component before anything is written.

    Args:
        pairs: The stored activities and their parsed counterparts.
        expected_file_ids: The file row each stored activity referenced when read; an activity absent has none.

    Returns:
        The work per activity.

    Raises:
        ProcessingError: When a component has no registered contributor, so parsed data is never dropped silently.
    """
    expected = expected_file_ids or {}
    return [
        Work(activity_id, parsed, components_of(parsed), expected.get(activity_id)) for activity_id, parsed in pairs
    ]


def stage(
    work: Sequence[Work],
    apply: Apply,
    db: Session,
) -> bool:
    """Stage the reprocessed activities in the caller's transaction.

    Each activity takes the values ``apply`` writes and has its components replaced. The thumbnail key of an activity
    whose route changed is cleared, a multisport activity's route being its legs' joined, so a render of the old
    track is never served for the new one.

    Args:
        work: The stored activities and what the file yields for each.
        apply: Writes one activity's new values, and says whether the activity was there to take them.
        db: Database session; the caller commits.

    Returns:
        ``True`` when staged, ``False`` when an activity no longer exists.
    """
    activity_ids = [item.activity_id for item in work]
    routes_before = activity_streams_integration.get_routes_for_activities(activity_ids, db)
    for item in work:
        activity = activity_integration.get_activity(item.activity_id, db)
        if activity is None or not apply(item, db):
            return False
        for contributor in activities_contributor_registry.activity_ingestion_contributors():
            contributor.clear(item.activity_id, db)
        for contributor, data in item.components:
            contributor.persist(data, activity, db)
    routes_after = activity_streams_integration.get_routes_for_activities(activity_ids, db)
    for activity_id in activity_ids:
        if routes_before.get(activity_id) == routes_after.get(activity_id):
            continue
        stored_key = activity_integration.get_thumbnail_key(activity_id, db)
        if stored_key is not None:
            activity_integration.set_thumbnail_key(activity_id, None, db, expected_key=stored_key)
            logger.debug(
                "Cleared the thumbnail of an activity whose route changed",
                extra=core_logger.context(activity_id=activity_id),
            )
    return True


def write(
    work: Sequence[Work],
    apply: Apply,
) -> bool:
    """Write the reprocessed activities in one transaction.

    Args:
        work: The stored activities and what the file yields for each.
        apply: Writes one activity's new values.

    Returns:
        ``True`` when committed, ``False`` when an activity no longer exists, or no longer references the file its
        values were computed from, and nothing was written.
    """
    with core_database.SessionLocal() as db:
        if not stage(work, apply, db):
            db.rollback()
            return False
        db.commit()
    logger.debug(
        "Committed a reprocessed activity", extra=core_logger.context(activity_id=work[0].activity_id, count=len(work))
    )
    return True


def _recompute_pairs(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ParsedActivity,
    parsed_file: activity_contracts.ParsedFile,
    db: Session,
) -> list[tuple[uuid.UUID, activity_contracts.ParsedActivity]] | None:
    """Pair the stored activity, and for a multisport one its legs, with what the better source holds for them.

    Args:
        activity_id: The stored activity.
        parsed: Its counterpart in the file: the session, or for a multisport activity the file's parent.
        parsed_file: The file.
        db: Database session.

    Returns:
        The pairs, or ``None`` for a multisport activity whose legs are not the file's sessions, which is attached to
        and not recomputed.
    """
    leg_ids = activity_integration.get_leg_ids_by_parent([activity_id], db).get(activity_id, [])
    if not leg_ids:
        return [(activity_id, parsed)]
    sessions = list(parsed_file.activities)
    pairs = [(activity_id, parsed)]
    for leg_id in leg_ids:
        leg = activity_integration.get_activity(leg_id, db)
        session = take_session(start_of(leg), sessions) if leg is not None else None
        if session is None:
            return None
        pairs.append((leg_id, session))
    return pairs if not sessions else None


def stage_recompute(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ParsedActivity,
    parsed_file: activity_contracts.ParsedFile,
    source: activity_contracts.NewSource,
    expected_file_id: uuid.UUID | None,
    new_file_id: uuid.UUID | None,
    db: Session,
) -> bool:
    """Stage the recompute of an activity from a better source of the same effort, on the caller's session.

    Under the owner's matching lock, in the transaction that matched. Locks are taken the activity first, then its
    file rows (the order the retention expiry follows), so the two never wait on each other in a cycle. The activity
    is locked and must still reference the file row the match saw and hold no source as good as this one; otherwise
    nothing is staged and the caller attaches the source instead. Then:

    - the activity references the new file row, which is marked attached, or none when the source retains none; the
      old file row is marked ``deleting`` unless another activity references it;
    - every derived column and the start take the source's values, an empty one included;
    - the components are cleared and stored again, and a thumbnail whose route changed is cleared;
    - an activity whose only sources are Strava's also takes the source's name and description, and its ``version``
      moves, so a client mid-edit is refused; otherwise ``version`` stays;
    - the source is added, as the one the activity's data comes from.

    Everything the owner, a provider or geocoding owns stays.

    Args:
        activity_id: The activity to recompute.
        parsed: Its counterpart in the file: the session, or for a multisport activity the file's parent.
        parsed_file: The file.
        source: The better source, as the recording identifies.
        expected_file_id: The file row the activity referenced when matched.
        new_file_id: The file row the better source's file was retained as, or ``None`` when it retains none.
        db: Database session; the caller commits, then deletes the replaced file's blob and row.

    Returns:
        ``True`` when staged, ``False`` when the activity changed since it was matched or its structure differs.

    Raises:
        ProcessingError: When a component has no contributor, or an activity vanished.
    """
    user_id = parsed.activity.user_id
    if user_id is None or not activity_integration.lock_for_recompute(
        activity_id, expected_file_id, source.precedence, db
    ):
        return False
    pairs = _recompute_pairs(activity_id, parsed, parsed_file, db)
    if pairs is None:
        return False
    work = plan(pairs)
    # An activity recomputed from a source that retains no file drops the old file too: the retained file would
    # no longer be the record its values come from, and a later analysis would write them back from it.
    if not activity_integration.replace_file_id(activity_id, expected_file_id, new_file_id, db):
        return False
    if new_file_id is not None:
        activity_file_storage_integration.mark_attached(new_file_id, db)
    if expected_file_id is not None:
        # The old file leaves the activity in this transaction, so it leaves the row ``deleting`` when no activity
        # references it: a crash after the commit then leaves nothing the sweep cannot finish.
        activity_file_storage_integration.mark_unreferenced(expected_file_id, db)
    # Read before the source is added: the question is what the activity was.
    take_text = activity_integration.is_live_strava_activity(activity_id, db)

    def apply(item: Work, session: Session) -> bool:
        return activity_integration.apply_recomputed_analysis(
            item.activity_id,
            item.parsed.activity,
            activities_computation.ANALYSIS_VERSION,
            take_text=take_text and item.activity_id == activity_id,
            db=session,
        )

    if not stage(work, apply, db):
        raise core_exceptions.ProcessingError("Error recomputing an activity")
    activity_integration.attach_source(activity_id, user_id, source, db, is_primary=True)
    logger.debug(
        "Staged the recompute of an activity from a better source",
        extra=core_logger.context(activity_id=activity_id, user_id=user_id, text_taken=take_text),
    )
    return True


def stage_missing_heart_rate_source(
    activity_id: uuid.UUID, file_id: uuid.UUID, parsed_file: activity_contracts.ParsedFile, db: Session
) -> int:
    """Stage the heart-rate source a retained file names on the activities it serves that have none.

    The source is the whole file's, so the sessions of the file are not matched to the stored activities.

    Args:
        activity_id: The activity that references the file.
        file_id: Its file row; nothing is written when the activity references another by now.
        parsed_file: What the file yields.
        db: Database session; the caller commits.

    Returns:
        How many activities took the source; 0 when the file names none.
    """
    recordings = parsed_file.activities if parsed_file.parent is None else [parsed_file.parent, *parsed_file.activities]
    source = next(
        (
            recording.activity.heart_rate_source
            for recording in recordings
            if recording.activity.heart_rate_source is not None
        ),
        None,
    )
    return 0 if source is None else activity_integration.fill_heart_rate_source(activity_id, file_id, source, db)


def stage_missing_pool_lengths(
    activity_id: uuid.UUID,
    file_id: uuid.UUID,
    pairs: Sequence[tuple[uuid.UUID, activity_contracts.ParsedActivity]],
    db: Session,
) -> int:
    """Stage the pool lengths a retained file records, with the pool, length count and stroke, on the swims without.

    Args:
        activity_id: The activity that references the file.
        file_id: Its file row; nothing is written when the activity references another by now.
        pairs: The activities the file serves and what it yields for each (:func:`match_file`).
        db: Database session; the caller commits.

    Returns:
        How many swims took their lengths; 0 when the file records none.

    Raises:
        ProcessingError: When a component has no registered contributor.
    """
    lengths = {
        swim_id: (parsed, contributor, data)
        for swim_id, parsed in pairs
        for contributor, data in components_of(parsed)
        if contributor.key == "lengths"
    }
    if not lengths:
        return 0
    filled = activity_integration.fill_pool_swims(
        activity_id, file_id, {swim_id: parsed.activity for swim_id, (parsed, _, _) in lengths.items()}, db
    )
    for swim_id in filled:
        _, contributor, data = lengths[swim_id]
        swim = activity_integration.get_activity(swim_id, db)
        if swim is not None:
            contributor.clear(swim_id, db)
            contributor.persist(data, swim, db)
    return len(filled)


def stage_missing_values(
    activity: activity_schema.ActivityRead,
    file_id: uuid.UUID,
    parsed_file: activity_contracts.ParsedFile,
    db: Session,
) -> None:
    """Stage what a stored activity lacks of its own file, imported again, on the caller's session.

    Args:
        activity: The stored, top-level activity.
        file_id: The row of the imported file; nothing is written when the activity references another.
        parsed_file: What the file yields.
        db: Database session; the caller commits.

    Raises:
        ProcessingError: When a component has no registered contributor.
    """
    if activity.id is None:
        return
    leg_ids = activity_integration.get_leg_ids_by_parent([activity.id], db).get(activity.id, [])
    legs = get_served_legs(leg_ids, db) if leg_ids else None
    pairs = match_file(activity.id, start_of(activity), legs, parsed_file)
    sources = stage_missing_heart_rate_source(activity.id, file_id, parsed_file, db)
    swims = stage_missing_pool_lengths(activity.id, file_id, pairs or [], db)
    if sources or swims:
        logger.debug(
            "Filled in what an activity lacked of its file, imported again",
            extra=core_logger.context(activity_id=activity.id, heart_rate_sources=sources, swims=swims),
        )
