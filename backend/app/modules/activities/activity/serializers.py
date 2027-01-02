"""ORM↔schema transformation and visibility masking for activities.

The single place that maps between the ``Activity`` ORM row and the API
``Activity`` schema, in both directions: serializing a row (resolving the stored
thumbnail key to a servable URL), masking the fields a non-owner may not see, and
building the row a write persists. ``crud`` calls these at its edges, so ORM
instances never leave the persistence layer and no other file needs to know the
field-by-field mapping.

Datetimes cross the API as timezone-aware UTC instants, paired with the
activity's IANA ``timezone``; localizing for display is the client's job
(``Intl.DateTimeFormat`` with an explicit ``timeZone``). The server does not ship
pre-formatted wall clocks — those carried no offset, so their meaning depended on
server configuration, they could not be round-tripped, and they duplicated an
instant that then had to be masked in two places.
"""

import uuid
from datetime import timedelta

import pydantic
from sqlalchemy import func

import core.sanitization as core_sanitization
import core.stored_enum as core_stored_enum
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.models as activity_models
import modules.activities.activity.schema as activity_schema


def to_read_schema(
    activity: activity_models.Activity,
) -> activity_schema.ActivityRead:
    """Convert an ORM Activity to its API schema.

    Does NOT mutate the ORM object. The sources are read from the row's loaded collection, oldest first.

    Args:
        activity: The ORM Activity instance.

    Returns:
        An Activity schema.
    """
    read = activity_schema.ActivityRead.model_validate(activity)
    read.sources = [
        activity_schema.ActivitySourceRead.model_validate(source)
        for source in sorted(activity.sources, key=lambda source: (source.received_at, source.id))
    ]
    return read


def hides_calories(schema: activity_schema.ActivityRead) -> bool:
    """Return whether only the owner of an activity may learn its calories.

    The rule of :func:`~modules.activities.activity.query.hides_calories`, for an activity already read.

    Args:
        schema: The activity.

    Returns:
        True when it hides its calories, or the metric they were estimated from.
    """
    if schema.hide_calories:
        return True
    if schema.calories_method is None:
        return False
    is_sum = schema.activity_type is activity_constants.ActivityType.MULTISPORT
    return any(
        getattr(schema, flag)
        and (schema.calories_method is method or (is_sum and schema.calories_method.stored > method.stored))
        for method, flag in activity_constants.CALORIES_METHOD_HIDE_FLAGS.items()
    )


def apply_visibility_mask(
    schema: activity_schema.ActivityRead,
    *,
    is_owner: bool,
    mask_private_notes: bool = True,
) -> activity_schema.ActivityRead:
    """Mask hidden activity fields for non-owners.

    Mutates and returns the provided Pydantic schema instance.
    For owners no masking is applied.

    Args:
        schema: Activity schema to potentially mask.
        is_owner: Whether the requesting user owns the
            activity.
        mask_private_notes: Whether to clear private_notes
            for non-owners. Defaults to True.

    Returns:
        The (possibly mutated) Activity schema.
    """
    if is_owner:
        return schema
    if mask_private_notes:
        schema.private_notes = None
    schema.excluded_from_thresholds = None
    # The athlete's own ratings of the session are for the athlete alone.
    schema.workout_rpe = None
    schema.workout_feeling = None
    # Provider and import identifiers belong to the owner's accounts and files, never to a viewer.
    schema.garminconnect_activity_id = None
    schema.strava_activity_id = None
    schema.garminconnect_gear_ids = []
    schema.strava_gear_id = None
    schema.sources = []
    if schema.hide_start_time:
        # One representation of the instant means one place to mask it. The import time
        # places the start within minutes, and so does the update time, which the server
        # bumps minutes later when it derives the thumbnail or media, so both go with it.
        schema.start_time = None
        schema.end_time = None
        schema.created_at = None
        schema.updated_at = None
    if schema.hide_location:
        schema.city = None
        schema.town = None
        schema.country = None
        # The zone names where the activity happened, so it goes with the place.
        schema.timezone = None
    if schema.hide_gear:
        schema.gear_ids = []
    if schema.hide_map:
        # The map thumbnail is a rendered picture of the route, so hide_map must
        # suppress it for non-owners (the GPS map stream is masked separately via
        # activity_streams.service). The service derives the thumbnail URL from this
        # key, so clearing it here means a non-owner never receives one.
        schema.map_thumbnail_path = None
    if schema.hide_hr:
        schema.average_hr = None
        schema.max_hr = None
        schema.heart_rate_source = None
    if hides_calories(schema):
        schema.calories = None
        schema.calories_method = None
    if schema.hide_power:
        schema.average_power = None
        schema.max_power = None
        schema.normalized_power = None
    if schema.hide_cadence:
        schema.average_cad = None
        schema.max_cad = None
        # The cycles over the active time are the average cadence.
        schema.total_cycles = None
    if schema.hide_speed or schema.hide_pace:
        # Pace is the inverse of speed, so the one left visible would give the hidden one away.
        schema.average_speed = None
        schema.max_speed = None
        schema.pace = None
    if schema.hide_elevation:
        schema.elevation_gain = None
        schema.elevation_loss = None
    return schema


def as_served(
    schema: activity_schema.ActivityRead, *, first_retained_offset_ms: int | None = None
) -> activity_schema.ActivityRead:
    """Return a copy of a stored activity in the frame it is served in: its trim window cut into the recording.

    A trim shortens the recording, so the activity it names starts at the first kept sample rather than where the file's
    session started. Its row keeps that earlier instant: the stored samples are offsets from it, and a retained file or
    provider record is matched on it. Only what the activity is served as moves. The offsets served alongside count from
    the first kept sample too, so the pair stays honest: ``start_time`` plus a served offset is when the sample was
    recorded. The row's ``end_time`` was computed from the kept samples, so it is already the activity's own.

    Args:
        schema: The activity, in the frame its row stores.
        first_retained_offset_ms: The first sample offset the trim actually keeps. When omitted, the stored bound is
            used, as it is normalized for every newly written trim.

    Returns:
        The activity itself when it is not trimmed, else a copy with its start moved.
    """
    if schema.trim_start_ms is None or schema.start_time is None:
        return schema
    offset = schema.trim_start_ms if first_retained_offset_ms is None else first_retained_offset_ms
    return schema.model_copy(update={"start_time": schema.start_time + timedelta(milliseconds=offset)})


def for_anonymous_viewer(schema: activity_schema.ActivityRead) -> activity_schema.ActivityRead:
    """Return a copy of an activity without the id of the account that owns it, for a viewer of a shared link.

    A shared link shows its owner's name and photo only when the server shares user info, and never the account id,
    which a signed-in stranger could look up. The copy leaves the activity the service works with intact, since the
    visibility checks need its owner.

    Args:
        schema: The activity, already masked for a non-owner.

    Returns:
        The copy, with ``user_id`` cleared.
    """
    return schema.model_copy(update={"user_id": None})


def serialize_and_mask(
    activities: list[activity_models.Activity],
    *,
    requester_user_id: uuid.UUID | None = None,
    force_non_owner: bool = False,
    mask_private_notes: bool = True,
) -> list[activity_schema.ActivityRead]:
    """Serialize ORM rows and apply visibility masking.

    Args:
        activities: ORM Activity rows.
        requester_user_id: ID of requesting user; treated as
            owner when matches the row's user_id. Ignored when
            ``force_non_owner`` is True.
        force_non_owner: When True, every row is masked as if
            the requester is not the owner.
        mask_private_notes: Whether to mask ``private_notes``
            for non-owners.

    Returns:
        List of Activity schema instances with visibility
        masking applied.
    """
    result: list[activity_schema.ActivityRead] = []
    for orm_activity in activities:
        schema = to_read_schema(orm_activity)
        is_owner = not force_non_owner and requester_user_id is not None and orm_activity.user_id == requester_user_id
        apply_visibility_mask(
            schema,
            is_owner=is_owner,
            mask_private_notes=mask_private_notes,
        )
        result.append(schema)
    return result


def to_update_values(activity_attributes: pydantic.BaseModel) -> dict[str, object]:
    """Build the column values an edit writes from the fields the caller set.

    Only fields the caller explicitly set are returned, so a nullable field can be
    cleared (``private_notes=None``) without unset fields being overwritten. The
    markdown fields are sanitized on the way in, as :func:`to_orm` does for a new
    row, and the primary key is never written. ``duration_seconds`` of an edit is not a column, so it is left out: the
    service that accepts it derives the columns it stands for.

    Args:
        activity_attributes: The edit (or read model) carrying the new values.

    Returns:
        Column name -> value for the fields to update.
    """
    values = core_stored_enum.to_stored(activity_attributes.model_dump(exclude_unset=True))
    for markdown_field in ("description", "private_notes"):
        if markdown_field in values:
            values[markdown_field] = core_sanitization.sanitize_markdown(values[markdown_field])
    values.pop("id", None)
    values.pop("duration_seconds", None)
    return values


def _calories_method(activity: activity_schema.ActivityFields) -> int | None:
    """Return the stored method of the calories an activity is written with.

    Calories a parser hands over are the file's or the provider's; a restored activity names the method it had.

    Args:
        activity: The activity being written.

    Returns:
        The stored method, or ``None`` when the activity has no calories.
    """
    if activity.calories is None:
        return None
    method = activity.calories_method or activity_constants.CaloriesMethod.RECORDED
    return method.stored


def to_orm(
    activity: activity_schema.ActivityBase | activity_contracts.ActivityCore,
) -> activity_models.Activity:
    """Build the ORM row a write persists from its API schema.

    Args:
        activity: The activity to persist.

    Returns:
        An unpersisted ORM Activity, not yet added to a session.
    """
    # Use an explicit UTC-aware created_at when provided,
    # otherwise let the database stamp the row with now().
    created_date = core_timezone.to_utc_aware(activity.created_at) if activity.created_at is not None else func.now()

    # Sanitize markdown fields to prevent XSS
    sanitized_description = core_sanitization.sanitize_markdown(activity.description)
    sanitized_private_notes = core_sanitization.sanitize_markdown(activity.private_notes)

    # Create a new activity object
    new_activity = activity_models.Activity(
        user_id=activity.user_id,
        description=sanitized_description,
        private_notes=sanitized_private_notes,
        distance=activity.distance,
        name=activity.name,
        activity_type=activity.activity_type.stored,
        start_time=core_timezone.to_utc_aware(activity.start_time),
        end_time=core_timezone.to_utc_aware(activity.end_time),
        timezone=activity.timezone,
        total_elapsed_time=activity.total_elapsed_time,
        total_timer_time=(
            activity.total_timer_time if activity.total_timer_time is not None else activity.total_elapsed_time
        ),
        city=activity.city,
        town=activity.town,
        country=activity.country,
        created_at=created_date,
        elevation_gain=activity.elevation_gain,
        elevation_loss=activity.elevation_loss,
        pace=activity.pace,
        average_speed=activity.average_speed,
        max_speed=activity.max_speed,
        average_power=activity.average_power,
        max_power=activity.max_power,
        normalized_power=activity.normalized_power,
        average_hr=activity.average_hr,
        max_hr=activity.max_hr,
        average_cad=activity.average_cad,
        max_cad=activity.max_cad,
        workout_feeling=activity.workout_feeling,
        workout_rpe=activity.workout_rpe,
        calories=activity.calories,
        calories_method=_calories_method(activity),
        visibility=activity.visibility.stored if activity.visibility is not None else None,
        gear_ids=activity.gear_ids,
        strava_gear_id=activity.strava_gear_id,
        garminconnect_gear_ids=activity.garminconnect_gear_ids,
        is_hidden=activity.is_hidden if activity.is_hidden is not None else False,
        excluded_from_thresholds=bool(activity.excluded_from_thresholds),
        hide_start_time=activity.hide_start_time,
        hide_location=activity.hide_location,
        hide_map=activity.hide_map,
        hide_hr=activity.hide_hr,
        # An activity archived before calories could be hidden showed them.
        hide_calories=bool(activity.hide_calories),
        hide_power=activity.hide_power,
        hide_cadence=activity.hide_cadence,
        hide_elevation=activity.hide_elevation,
        hide_speed=activity.hide_speed,
        hide_pace=activity.hide_pace,
        hide_laps=activity.hide_laps,
        hide_workout_sets_steps=activity.hide_workout_sets_steps,
        hide_gear=activity.hide_gear,
        # An activity archived before photos could be shared showed them to its owner alone.
        hide_photos=activity.hide_photos is not False,
        tracker_manufacturer=activity.tracker_manufacturer,
        tracker_model=activity.tracker_model,
        heart_rate_source=activity.heart_rate_source.stored if activity.heart_rate_source is not None else None,
        total_cycles=activity.total_cycles,
        pool_length=activity.pool_length,
        pool_length_unit=activity.pool_length_unit.stored if activity.pool_length_unit is not None else None,
        length_count=activity.length_count,
        swim_stroke=activity.swim_stroke.stored if activity.swim_stroke is not None else None,
    )

    return new_activity


def to_derived_values(activity: activity_contracts.ActivityCore) -> dict[str, object]:
    """Pick the columns a file analysis computes from a freshly parsed activity.

    The same conversions as :func:`to_orm`, for the columns a reprocess rewrites in place. Perceived exertion and
    feeling are the athlete's input and never computed from samples, so they are not among them; see
    :func:`to_athlete_rating_fills`.

    Args:
        activity: The parsed activity.

    Returns:
        The value of each column in :data:`~modules.activities.activity.constants.DERIVED_FIELDS`, and the method of
        the calories.
    """
    values: dict[str, object] = core_stored_enum.to_stored(
        {field: getattr(activity, field) for field in activity_constants.DERIVED_FIELDS}
    )
    values["end_time"] = core_timezone.to_utc_aware(activity.end_time)
    values["calories_method"] = _calories_method(activity)
    if activity.total_timer_time is None:
        values["total_timer_time"] = activity.total_elapsed_time
    return values


def to_athlete_rating_fills(activity: activity_contracts.ActivityCore) -> dict[str, object]:
    """Pick the athlete's ratings a better source of an activity records, as values that only fill an empty column.

    Each rating the source records is ``COALESCE(stored column, source value)``, so a stored one stays; a rating the
    source does not record is left out and its column is not written.

    Args:
        activity: The activity as the better source parsed it.

    Returns:
        The fill of each of :data:`~modules.activities.activity.constants.ATHLETE_RATING_FIELDS` the source records.
    """
    return {
        field: func.coalesce(getattr(activity_models.Activity, field), getattr(activity, field))
        for field in activity_constants.ATHLETE_RATING_FIELDS
        if getattr(activity, field) is not None
    }
