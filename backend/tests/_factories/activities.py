"""Activities and the rows that hang off one, as the application stores them, for tests on the real database."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
from sqlalchemy import update
from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.activity_climbs.contracts as activity_climbs_contracts
import modules.activities.activity_climbs.crud as activity_climbs_crud
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_laps.crud as activity_laps_crud
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_lengths.contracts as activity_lengths_contracts
import modules.activities.activity_lengths.crud as activity_lengths_crud
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_media.constants as activity_media_constants
import modules.activities.activity_media.contracts as activity_media_contracts
import modules.activities.activity_media.crud as activity_media_crud
import modules.activities.activity_media.service as activity_media_service
import modules.activities.activity_sets.contracts as activity_sets_contracts
import modules.activities.activity_sets.crud as activity_sets_crud
import modules.activities.activity_sets.schema as activity_sets_schema
import modules.activities.activity_social.contracts as activity_social_contracts
import modules.activities.activity_social.crud as activity_social_crud
import modules.activities.activity_social.models as activity_social_models
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.crud as activity_streams_crud
import modules.activities.activity_streams.heatmap as activity_streams_heatmap
import modules.activities.activity_streams.models as activity_streams_models
import modules.activities.activity_workout_steps.contracts as activity_workout_steps_contracts
import modules.activities.activity_workout_steps.crud as activity_workout_steps_crud
import modules.activities.activity_workout_steps.schema as activity_workout_steps_schema

#: The start of an activity made without one.
DEFAULT_START = datetime(2025, 3, 10, 8, 0, tzinfo=UTC)


def make_activity(
    db: Session,
    user_id: uuid.UUID,
    *,
    visibility: activity_constants.ActivityVisibility = activity_constants.ActivityVisibility.PRIVATE,
    parent_activity_id: uuid.UUID | None = None,
    source: activity_contracts.NewSource | None = None,
    **overrides: object,
) -> activity_schema.ActivityRead:
    """Stage an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The activity's owner.
        visibility: Who may see the activity; private by default, as for a new account.
        parent_activity_id: The multisport activity the new activity is a leg of, when it is one.
        source: The source it was recorded from, stored before the provider sources its ids name; with neither the
            activity is stored with an unknown source.
        **overrides: Field values of :class:`~modules.activities.activity.contracts.ActivityCore`, which replace the
            defaults of a one-hour, 10 km run starting at :data:`DEFAULT_START` with nothing hidden.

    Returns:
        The staged activity.
    """
    values: dict[str, object] = {
        "user_id": user_id,
        "name": "Morning run",
        "distance": 10000,
        "activity_type": activity_constants.ActivityType.RUN.stored,
        "start_time": DEFAULT_START,
        "end_time": DEFAULT_START.replace(hour=9),
        "timezone": "UTC",
        "total_elapsed_time": 3600.0,
        "total_timer_time": 3600.0,
        "visibility": visibility.stored,
        "is_hidden": False,
        "hide_start_time": False,
        "hide_location": False,
        "hide_map": False,
        "hide_hr": False,
        "hide_power": False,
        "hide_cadence": False,
        "hide_elevation": False,
        "hide_speed": False,
        "hide_pace": False,
        "hide_laps": False,
        "hide_workout_sets_steps": False,
        "hide_gear": False,
        "hide_photos": False,
    }
    values.update(overrides)
    provider_sources = [] if source is None else [source]
    provider_sources += [
        activity_contracts.NewSource(kind, str(values[field]), None, None, precedence)
        for kind, field, precedence in (
            (activity_constants.SOURCE_KIND_STRAVA, "strava_activity_id", activity_constants.SOURCE_PRECEDENCE_API),
            (
                activity_constants.SOURCE_KIND_GARMIN,
                "garminconnect_activity_id",
                activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
            ),
        )
        if values.get(field) is not None
    ]
    # An activity with no provider id is stored with an unknown source, as every activity nothing identifies is.
    created = activity_crud.create_activity(
        activity_contracts.ActivityCore.model_validate(values),
        db,
        source=provider_sources[0] if provider_sources else None,
        parent_activity_id=parent_activity_id,
    )
    if len(provider_sources) < 2:
        return created
    row = db.get(activity_models.Activity, created.id)
    assert row is not None
    row.sources.extend(activity_source_crud.to_orm(user_id, source) for source in provider_sources[1:])
    db.flush()
    return activity_schema.ActivityRead.model_validate(row)


#: The legs of a triathlon as ``make_multisport`` lays them out: swim, transition, bike, transition, run.
TRIATHLON_LEGS: tuple[dict[str, object], ...] = (
    {"activity_type": activity_constants.ActivityType.OPEN_WATER_SWIMMING.stored, "distance": 1500, "minutes": 30},
    {"activity_type": activity_constants.ActivityType.TRANSITION.stored, "distance": 0, "minutes": 5},
    {"activity_type": activity_constants.ActivityType.RIDE.stored, "distance": 40000, "minutes": 60},
    {"activity_type": activity_constants.ActivityType.TRANSITION.stored, "distance": 0, "minutes": 3},
    {"activity_type": activity_constants.ActivityType.RUN.stored, "distance": 10000, "minutes": 45},
)


def make_source(
    db: Session,
    activity: activity_schema.ActivityRead,
    *,
    kind: str,
    external_id: str | None = None,
    file_sha256: str | None = None,
    session_start: datetime | None = None,
    precedence: int = activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
    channel: str | None = None,
) -> activity_models.ActivitySource:
    """Stage a source on a stored activity, as a merge of two recordings of one effort would (flushed, not committed).

    Args:
        db: Database session.
        activity: The activity the source belongs to.
        kind: ``file``, ``garmin``, ``strava`` or ``unknown``.
        external_id: The provider's activity id as text, for ``garmin`` and ``strava``.
        file_sha256: The file's SHA-256, for ``file``.
        session_start: The start of the recording, whole seconds, or ``None`` for a whole file or a Strava activity.
        precedence: The source's precedence.
        channel: How the source reached the activity, or ``None``.

    Returns:
        The staged source.
    """
    assert activity.id is not None and activity.user_id is not None
    source = activity_models.ActivitySource(
        activity_id=activity.id,
        user_id=activity.user_id,
        kind=kind,
        external_id=external_id,
        file_sha256=file_sha256,
        session_start=session_start,
        precedence=precedence,
        channel=channel,
    )
    db.add(source)
    db.flush()
    return source


def make_multisport(
    db: Session,
    user_id: uuid.UUID,
    *,
    start: datetime = DEFAULT_START,
    legs: Sequence[Mapping[str, object]] = TRIATHLON_LEGS,
    **overrides: object,
) -> tuple[activity_schema.ActivityRead, list[activity_schema.ActivityRead]]:
    """Stage a multisport activity and its legs, back to back from ``start`` (flushed, not committed).

    The parent carries the sums of its legs, as a multisport file reports them.

    Args:
        db: Database session.
        user_id: The activities' owner.
        start: Where the first leg and the parent start.
        legs: One mapping per leg: ``activity_type``, ``distance`` and ``minutes`` of duration, and any other
            field of :func:`make_activity` (``calories``, ``elevation_gain``, ``gear_ids`` ...) to set on the leg.
        **overrides: Field values as for :func:`make_activity`, set on the parent and on every leg.

    Returns:
        The parent and its legs, in order.
    """
    durations = [timedelta(minutes=int(str(leg["minutes"]))) for leg in legs]
    parent = make_activity(
        db,
        user_id,
        name="Triathlon",
        activity_type=activity_constants.ActivityType.MULTISPORT.stored,
        distance=sum(int(str(leg["distance"])) for leg in legs),
        start_time=start,
        end_time=start + sum(durations, timedelta()),
        total_elapsed_time=sum(duration.total_seconds() for duration in durations),
        total_timer_time=sum(duration.total_seconds() for duration in durations),
        **overrides,
    )
    leg_start = start
    stored: list[activity_schema.ActivityRead] = []
    for leg, duration in zip(legs, durations, strict=True):
        fields = {name: value for name, value in leg.items() if name != "minutes"}
        stored.append(
            make_activity(
                db,
                user_id,
                parent_activity_id=parent.id,
                start_time=leg_start,
                end_time=leg_start + duration,
                total_elapsed_time=duration.total_seconds(),
                total_timer_time=duration.total_seconds(),
                **{**overrides, **fields},
            )
        )
        leg_start += duration
    return parent, stored


def make_activity_children(db: Session, activity: activity_schema.ActivityRead) -> None:
    """Stage one lap, pool length, set, climb, workout step and heart-rate sample (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
    """
    activity_laps_crud.create_activity_laps([{"start_time": DEFAULT_START}], activity.id, db)
    activity_lengths_crud.create_activity_lengths(
        [activity_lengths_contracts.ActivityLengthsCreate(number=1)], activity.id, db
    )
    activity_sets_crud.create_activity_sets(
        [
            activity_sets_contracts.ActivitySetsCreate(
                activity_id=activity.id, start_time=DEFAULT_START.isoformat(), duration=30.0, set_type="active"
            )
        ],
        activity.id,
        db,
    )
    activity_climbs_crud.create_activity_climbs(
        [activity_climbs_contracts.ActivityClimbsCreate(start_time=DEFAULT_START)], activity.id, db
    )
    activity_workout_steps_crud.create_activity_workout_steps(
        [activity_workout_steps_contracts.ActivityWorkoutStepsCreate(message_index=0, duration_type="time")],
        activity.id,
        db,
    )
    make_samples(db, activity, [0], heart_rate=[120.0])


def make_activity_media(
    db: Session, activity: activity_schema.ActivityRead, media_key: str, *, content_hash: str | None = None
) -> activity_media_contracts.ActivityMediaRecord:
    """Stage a media record for an activity (flushed, not committed); no blob is stored.

    Args:
        db: Database session.
        activity: The parent activity.
        media_key: The storage key the record names.
        content_hash: The hash of the photo as it was uploaded, when known.

    Returns:
        The staged record.
    """
    return activity_media_crud.create_activity_media(activity.id, media_key, db, content_hash=content_hash)


def store_media_file(
    storage: platform_providers.StorageProvider, activity_id: uuid.UUID, file_name: str, data: bytes
) -> str:
    """Put a photo file in the media storage of an activity, without a media record.

    Args:
        storage: The storage provider.
        activity_id: The activity.
        file_name: The file name after the activity id.
        data: The file's bytes.

    Returns:
        The storage key.
    """
    key = activity_media_service.media_key(activity_id, file_name)
    storage.save(activity_media_constants.MEDIA_STORAGE_AREA, key, data)
    return key


def make_like(
    db: Session,
    activity: activity_schema.ActivityRead,
    user_id: uuid.UUID,
    *,
    created_at: datetime | None = None,
) -> activity_social_schema.ActivityLikeRead:
    """Stage a like through the module's create function (flushed, not committed).

    The database stamps ``created_at`` with the transaction's start, so likes staged in one transaction share it; a
    test of the listing order arranges the times itself.

    Args:
        db: Database session.
        activity: The activity receiving the like.
        user_id: The user giving it.
        created_at: When the like was added, instead of the transaction's start.

    Returns:
        The staged likes.
    """
    like = activity_social_crud.create_like(activity.id, activity.user_id, user_id, db)
    if created_at is None:
        return like
    db.execute(
        update(activity_social_models.ActivityLike)
        .where(activity_social_models.ActivityLike.id == like.id)
        .values(created_at=created_at)
    )
    db.expire_all()
    return like.model_copy(update={"created_at": created_at})


def make_comment(
    db: Session,
    activity: activity_schema.ActivityRead,
    user_id: uuid.UUID,
    body: str = "Nice run",
    *,
    created_at: datetime | None = None,
) -> activity_social_contracts.ActivityCommentRecord:
    """Stage a comment through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The activity receiving the comment.
        user_id: The comment's author.
        body: The comment text.
        created_at: When the comment was left, instead of the transaction's start.

    Returns:
        The staged comment.
    """
    comment = activity_social_crud.create_comment(activity.id, activity.user_id, user_id, body, db)
    if created_at is None:
        return comment
    db.execute(
        update(activity_social_models.ActivityComment)
        .where(activity_social_models.ActivityComment.id == comment.id)
        .values(created_at=created_at)
    )
    db.expire_all()
    return replace(comment, created_at=created_at)


def make_activity_at(
    db: Session,
    user_id: uuid.UUID,
    start: datetime,
    *,
    duration: timedelta = timedelta(hours=1),
    **overrides: object,
) -> activity_schema.ActivityRead:
    """Stage an activity that starts at a chosen instant (flushed, not committed).

    Args:
        db: Database session.
        user_id: The activity's owner.
        start: The start instant; the end follows it by ``duration``.
        duration: How long the activity lasts.
        **overrides: Field values as for :func:`make_activity`.

    Returns:
        The staged activity.
    """
    return make_activity(db, user_id, start_time=start, end_time=start + duration, **overrides)


def set_activity_trim_window(db: Session, activity_id: uuid.UUID, start_ms: int | None, end_ms: int | None) -> None:
    """Set the stretch of its recording an activity keeps (flushed, not committed).

    Args:
        db: Database session.
        activity_id: The activity to trim.
        start_ms: First sample offset to keep, in milliseconds from the recording's start; ``None`` with ``end_ms`` for
            an activity that keeps all of it.
        end_ms: Last sample offset to keep.
    """
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    row.trim_start_ms = start_ms
    row.trim_end_ms = end_ms
    db.flush()


def set_activity_created_at(db: Session, activity_id: uuid.UUID, created_at: datetime) -> None:
    """Move an activity's creation time (flushed, not committed), which the database stamps with the transaction start.

    Args:
        db: Database session.
        activity_id: The activity to change.
        created_at: When the activity was recorded.
    """
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id == activity_id).values(created_at=created_at)
    )
    db.flush()


def make_laps(
    db: Session, activity: activity_schema.ActivityRead, laps: Sequence[Mapping[str, object]]
) -> list[activity_laps_schema.ActivityLapsRead]:
    """Stage laps for an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
        laps: One mapping of lap fields per lap; a missing field is stored as null.

    Returns:
        The activity's laps as stored, in recorded order.
    """
    activity_laps_crud.create_activity_laps(laps, activity.id, db)
    return activity_laps_crud.get_activity_laps(activity.id, db)


def make_sets(
    db: Session, activity: activity_schema.ActivityRead, sets: Sequence[Mapping[str, object]]
) -> list[activity_sets_schema.ActivitySetsRead]:
    """Stage workout sets for an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
        sets: One mapping per set with the fields of ``ActivitySetsCreate`` except ``activity_id``.

    Returns:
        The activity's sets as stored, in recorded order.
    """
    activity_sets_crud.create_activity_sets(
        [activity_sets_contracts.ActivitySetsCreate(activity_id=activity.id, **values) for values in sets],
        activity.id,
        db,
    )
    return activity_sets_crud.get_activity_sets(activity.id, db)


def make_lengths(
    db: Session, activity: activity_schema.ActivityRead, lengths: Sequence[Mapping[str, object]]
) -> list[activity_lengths_schema.ActivityLengthsRead]:
    """Stage pool lengths for an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
        lengths: One mapping per length with the fields of ``ActivityLengthsCreate``.

    Returns:
        The activity's lengths as stored, in the order they were swum.
    """
    activity_lengths_crud.create_activity_lengths(
        [activity_lengths_contracts.ActivityLengthsCreate(**values) for values in lengths], activity.id, db
    )
    return activity_lengths_crud.get_activity_lengths(activity.id, db)


def make_climbs(
    db: Session, activity: activity_schema.ActivityRead, climbs: Sequence[Mapping[str, object]]
) -> list[activity_climbs_schema.ActivityClimbsRead]:
    """Stage climbs for an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
        climbs: One mapping per climb with the fields of ``ActivityClimbsCreate``.

    Returns:
        The activity's climbs as stored, in start order.
    """
    activity_climbs_crud.create_activity_climbs(
        [activity_climbs_contracts.ActivityClimbsCreate(**values) for values in climbs], activity.id, db
    )
    return activity_climbs_crud.get_activity_climbs(activity.id, db)


def make_workout_steps(
    db: Session, activity: activity_schema.ActivityRead, steps: Sequence[Mapping[str, object]]
) -> list[activity_workout_steps_schema.ActivityWorkoutStepsRead]:
    """Stage workout steps for an activity through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        activity: The parent activity.
        steps: One mapping per step with the fields of ``ActivityWorkoutStepsCreate``.

    Returns:
        The activity's steps as stored, in message-index order.
    """
    activity_workout_steps_crud.create_activity_workout_steps(
        [activity_workout_steps_contracts.ActivityWorkoutStepsCreate(**values) for values in steps],
        activity.id,
        db,
    )
    return activity_workout_steps_crud.get_activity_workout_steps(activity.id, db)


def make_samples(
    db: Session,
    activity: activity_schema.ActivityRead,
    offsets_ms: Sequence[int],
    **channels: list[float | None] | None,
) -> activity_streams_models.ActivitySamples:
    """Stage the columnar samples of an activity through the module's create function (flushed, not committed).

    Every samples row also gets its peaks and a positioned one its heatmap track, as stored samples do. Positioned
    samples set the activity's start point, and its multisport parent's when that has none yet, as an import does.

    Args:
        db: Database session.
        activity: The parent activity.
        offsets_ms: Each sample's time in milliseconds from the activity start time.
        **channels: The channels present, by name; any left out is absent.

    Returns:
        The samples row as staged.
    """
    row = activity_streams_crud.create_activity_samples(
        activity.id, activity_streams_contracts.ParsedSamples(offsets_ms=list(offsets_ms), **channels), db
    )
    track = activity_streams_heatmap.build_track(row.latitude, row.longitude)
    if track is not None:
        activity_streams_crud.create_heatmap_track(activity.id, track, db)
    start = next(
        (
            (lat, lon)
            for lat, lon in zip(row.latitude or [], row.longitude or [], strict=True)
            if lat is not None and lon is not None
        ),
        None,
    )
    if start is not None:
        model = activity_models.Activity
        point = {"start_latitude": start[0], "start_longitude": start[1]}
        db.execute(update(model).where(model.id == activity.id).values(**point))
        if activity.parent_activity_id is not None:
            db.execute(
                update(model)
                .where(model.id == activity.parent_activity_id, model.start_latitude.is_(None))
                .values(**point)
            )
        db.flush()
    return row


def make_best_efforts(
    db: Session,
    activity: activity_schema.ActivityRead,
    values: Mapping[activity_streams_constants.EffortKind, float],
) -> None:
    """Stage samples without channels for an activity, and best efforts of chosen values (flushed, not committed).

    Each effort starts one second into the activity; a fastest distance lasts its value and a power window its length.

    Args:
        db: Database session.
        activity: The parent activity.
        values: The elapsed seconds of each distance and the mean watts of each power window.
    """
    make_samples(db, activity, [0, 1000])
    powers = activity_streams_constants.EFFORT_POWER_SECONDS
    activity_streams_crud.create_best_efforts(
        activity.id,
        [
            activity_streams_contracts.BestEffort(kind, value, 1000, 1000 + round(powers.get(kind, value) * 1000))
            for kind, value in values.items()
        ],
        db,
    )


def make_stored_media(
    db: Session, activity: activity_schema.ActivityRead, data: bytes, filename: str = "photo.jpg"
) -> activity_media_contracts.ActivityMediaRecord:
    """Store an image for an activity through the media service, blob and row (committed, as the service commits).

    The blob goes to the active platform's storage.

    Args:
        db: Database session.
        activity: The parent activity.
        data: The image bytes.
        filename: The uploaded file name, which fixes the stored extension.

    Returns:
        The stored media record.
    """
    return activity_media_service.store_activity_media_bytes(
        activity.id, filename, data, platform_runtime.get_active_platform().storage, db
    )


def make_parsed_activity(
    user_id: uuid.UUID,
    *,
    components: dict[str, object] | None = None,
    source: activity_contracts.ImportSource | None = None,
    start: datetime = DEFAULT_START,
    **overrides: object,
) -> activity_contracts.ParsedActivity:
    """Build the parsed activity an ingestion source hands to the core (nothing is stored).

    Args:
        user_id: The activity's owner.
        components: Parsed child data keyed by contributor key.
        source: Where the activity came from.
        start: The start instant; the end follows it by an hour.
        **overrides: Field values of :class:`~modules.activities.activity.contracts.ActivityCore`, which replace the
            defaults of a one-hour, 1 km ride with nothing hidden.

    Returns:
        The parsed activity.
    """
    values: dict[str, object] = {
        "user_id": user_id,
        "name": "Imported ride",
        "distance": 1000,
        "activity_type": activity_constants.ActivityType.RIDE.stored,
        "start_time": start,
        "end_time": start + timedelta(hours=1),
        "total_elapsed_time": 3600.0,
        "total_timer_time": 3540.0,
        **{name: False for name in activity_schema.ActivityBase.model_fields if name.startswith("hide_")},
    }
    values.update(overrides)
    return activity_contracts.ParsedActivity(
        activity=activity_contracts.ActivityCore.model_validate(values),
        components=components or {},
        source=source,
    )
