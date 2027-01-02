"""Cut a stretch out of a stored activity, or hand back the recording a trim cut short.

A trim records two sample offsets on the activity and rewrites what the activity says about itself from the samples
inside them. It never touches the stored file: files are deduplicated by content and a multisport activity's legs share
one, so rewriting it would corrupt another activity's recording. Every sample stays where it is and the window narrows
each read of them, which is what makes the operation reversible.

The rewritten values come from the same analysis a file goes through, run over the kept samples rather than a file. The
stretch's totals are then computed the way an imported activity's are, and a lap the stretch cuts into keeps its start
and takes the values of the samples left inside it. Calories are left out of that and re-estimated, since no sum of
samples says what a device claimed it burned.
"""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.integration_service as activity_file_import
import modules.activities.activity_ingestion.schema as activity_ingestion_schema
import modules.activities.activity_laps.integration_service as activity_laps_integration
import modules.activities.activity_sets.integration_service as activity_sets_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.activities.activity_workout_steps.integration_service as activity_workout_steps_integration
import modules.activities.contributor_registry as activities_contributor_registry
import modules.server_settings.schema as server_settings_schema
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)


def _refusal(activity: activity_schema.ActivityRead, db: Session) -> str | None:
    """Return why this activity holds nothing a cut could be applied to, or ``None`` when it does.

    Args:
        activity: The activity, in the frame its row stores.
        db: Database session.

    Returns:
        The reason, in the words an API client reads.
    """
    # A leg's trim would leave its parent's totals wrong: legs only ever add up into a parent's calories, and nothing
    # would take the cut stretch back out of them.
    if activity.activity_type is activity_constants.ActivityType.MULTISPORT or activity.parent_activity_id is not None:
        return "A multisport activity and its legs cannot be trimmed"
    # A set carries the instant it started and a workout step only the index of its message in the file. Neither can be
    # moved, dropped or rebuilt from the samples that are kept, so the activity would keep showing what was cut out.
    if activity_sets_integration.count_for_activity(activity.id, db):
        return "An activity with workout sets cannot be trimmed"
    if activity_workout_steps_integration.count_for_activity(activity.id, db):
        return "An activity with workout steps cannot be trimmed"
    return None


def _analysable(
    user_id: uuid.UUID, activity_id: uuid.UUID, db: Session
) -> tuple[activity_file_import_contracts.StoredSession, activity_streams_contracts.ParsedSamples, datetime]:
    """Return the session to analyse, its every sample and the recording's start, refusing what a cut cannot apply to.

    The samples and the start come back on their own because a caller takes them as arguments rather than reading them
    off a session — a route is redriven from the samples, and a day is counted from the start — and this is the place
    that knows the activity has either. A read masked of its start cannot be cut either: every sample offset, and so
    every bound, is measured from it.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to trim or preview a trim of.
        db: Database session.

    Returns:
        The session — the activity in the frame its row stores, with its samples and laps — its every sample, and the
        instant the recording began, which is what a trim leaves where it is.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        ConflictError: When the activity is multisport or a leg, holds no samples, or holds workout sets or steps.
        ProcessingError: When the activity is read without its start.
    """
    stored = activity_integration.get_activity(activity_id, db)
    if stored is None or stored.user_id != user_id:
        raise core_exceptions.NotFoundError("Activity not found")
    reason = _refusal(stored, db)
    if reason is not None:
        raise core_exceptions.ConflictError(reason)
    if stored.start_time is None:
        raise core_exceptions.ProcessingError("The activity has no start to measure its samples from")
    samples = activity_streams_integration.get_all_samples(activity_id, db)
    if samples is None or not samples.offsets_ms:
        raise core_exceptions.ConflictError("The activity has no samples to trim")
    return (
        activity_file_import_contracts.StoredSession(
            activity=stored, samples=samples, laps=activity_laps_integration.list_laps(activity_id, db)
        ),
        samples,
        stored.start_time,
    )


def _recompute(
    user_id: uuid.UUID,
    session: activity_file_import_contracts.StoredSession,
    window: tuple[int, int] | None,
    db: Session,
) -> activity_file_import_contracts.RecomputedSession:
    """Run today's analysis over the stretch of a stored activity a trim would keep.

    Args:
        user_id: The owner, whose units decide the auto-lap distance and whose timezone names the stretch's.
        session: The stored activity with its samples and laps.
        window: The first and last sample offset to keep; ``None`` for every sample.
        db: Database session.

    Returns:
        The activity as the analysis computed it, with the lap rows it produced.

    Raises:
        NotFoundError: When the owner is gone, which an analysis needs as the owner of what it computes.
        InvalidInputError: When the window keeps no sample of the activity.
    """
    owner = users_integration.get_user(user_id, db)
    if owner is None:
        raise core_exceptions.NotFoundError("Activity owner not found")
    return activity_file_import.analyse_stored_activity(
        session,
        window,
        session.activity.timezone or owner.timezone or core_config.settings.TZ,
        activity_file_import.auto_lap_distance_km(owner.units is server_settings_schema.Units.IMPERIAL),
    )


def trim_activity(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    trim: activity_ingestion_schema.TrimActivity,
    db: Session,
    *,
    if_match: str,
) -> activity_schema.ActivityRead:
    """Cut an activity to a stretch of its recording, or hand back the recording a trim cut short.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to trim.
        trim: The first and last sample offset to keep; nothing at all to keep every sample.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The committed activity, with its settled values, thumbnail URL and likes and comment summary.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: When the activity is multisport or a leg, holds no samples, or holds workout sets or steps.
        InvalidInputError: When the window keeps no sample of the activity.
    """
    session, samples, _ = _analysable(user_id, activity_id, db)
    # The route a card's static map was rendered from, read the way a render reads it, before the window moves.
    route_before = activity_streams_integration.get_routes_for_activities([activity_id], db).get(activity_id)
    # The analysis refuses a window that keeps no sample of the session, which is what lets the writes below be staged
    # on its word: the activity is left keeping a stretch that has samples in it.
    requested = trim.window_ms
    window = (
        None
        if requested is None
        else activity_streams_integration.retained_trim_window(
            samples, keep_from_ms=requested[0], keep_to_ms=requested[1]
        )
    )
    if requested is not None and window is None:
        raise core_exceptions.InvalidInputError("The trim window keeps no sample of the activity")
    recomputed = _recompute(user_id, session, window, db)
    activity_integration.trim_activity(user_id, activity_id, window, recomputed.activity, db, if_match=if_match)
    # The laps the analysis drew over the kept stretch replace the ones the recording wrote.
    activity_laps_integration.stage_replace_laps(activity_id, recomputed.laps, db)
    # A cleared window brings the recording's whole route back, since every sample is the activity's again.
    activity_streams_integration.rebuild_derived_samples(activity_id, samples, window, db)
    # A card's static map says nothing about the window, so a render of a route the activity no longer keeps is cleared
    # the way a reprocessed one is, rather than served for the new stretch until the backfill renders it again.
    route_after = activity_streams_integration.get_routes_for_activities([activity_id], db).get(activity_id)
    stored_key = activity_integration.get_thumbnail_key(activity_id, db)
    if stored_key is not None and route_before != route_after:
        activity_integration.set_thumbnail_key(activity_id, None, db, expected_key=stored_key)
        logger.debug(
            "Cleared the thumbnail of an activity whose route changed",
            extra=core_logger.context(activity_id=activity_id),
        )
    activities_contributor_registry.stage_estimated_calories(activity_id, user_id, db)
    db.commit()
    logger.info(
        "Trimmed an activity" if window is not None else "Cleared an activity's trim window",
        extra=core_logger.context(activity_id=activity_id, user_id=user_id, window=list(window) if window else None),
    )
    return activity_integration.get_activity_with_social(activity_id, user_id, db)


def preview_trim(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    window: tuple[int, int] | None,
    db: Session,
) -> activity_ingestion_schema.TrimPreview:
    """Return what an activity would say about itself if it kept a stretch of its recording.

    The same analysis :func:`trim_activity` runs, over the same samples, and nothing is written: a client asking
    between two handle movements gets the answer twice.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to preview a trim of.
        window: The first and last sample offset to keep; ``None`` for every sample.
        db: Database session.

    Returns:
        The values the trim would store, with the calories it would settle.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        ConflictError: When the activity is multisport or a leg, holds no samples, or holds workout sets or steps.
        InvalidInputError: When the window keeps no sample of the activity.
    """
    session, samples, recording_start = _analysable(user_id, activity_id, db)
    requested = window
    window = (
        None
        if requested is None
        else activity_streams_integration.retained_trim_window(
            samples, keep_from_ms=requested[0], keep_to_ms=requested[1]
        )
    )
    if requested is not None and window is None:
        raise core_exceptions.InvalidInputError("The trim window keeps no sample of the activity")
    previewed = _recompute(user_id, session, window, db).activity
    # The trim leaves the stretch without recorded calories and lets the estimator settle them, so the preview answers
    # with that estimate rather than the recording's figure for a stretch about to be cut away. The estimator settles
    # the row as the trim will have it, and a trim rewrites the row's timezone but never its start, so the preview
    # names the day that write leaves behind and the timed seconds it reads.
    estimate = activities_contributor_registry.estimate_calories(
        user_id,
        activity_type=previewed.activity_type,
        # A trimmed row with no timed seconds is written with its elapsed seconds, which is what the estimator reads.
        active_seconds=previewed.total_timer_time or previewed.total_elapsed_time,
        average_power=previewed.average_power,
        average_hr=previewed.average_hr,
        local_date=recording_start.astimezone(ZoneInfo(previewed.timezone or "UTC")).date(),
        db=db,
    )
    return activity_ingestion_schema.TrimPreview(
        distance=previewed.distance,
        total_elapsed_time=previewed.total_elapsed_time,
        total_timer_time=previewed.total_timer_time,
        pace=previewed.pace,
        average_speed=previewed.average_speed,
        max_speed=previewed.max_speed,
        elevation_gain=previewed.elevation_gain,
        elevation_loss=previewed.elevation_loss,
        average_hr=previewed.average_hr,
        max_hr=previewed.max_hr,
        average_power=previewed.average_power,
        max_power=previewed.max_power,
        normalized_power=previewed.normalized_power,
        average_cadence=previewed.average_cad,
        max_cadence=previewed.max_cad,
        total_cycles=previewed.total_cycles,
        calories=estimate.calories if estimate is not None else None,
        calories_method=estimate.method if estimate is not None else None,
    )
