"""Reusable SQL building blocks for querying activities.

The activities table is queried from more than one persistence layer — the
activities CRUD itself, the summary aggregations, and gear-component usage
totals. The rules those queries must agree on (above all: *which local day did
this activity happen on?*) live here as an explicit public surface, instead of
each caller reaching into ``activity/crud.py`` for a helper that reads as
private.

Only SQL expressions and conditions belong here — no sessions opened, no rows
fetched, no ORM instances returned.
"""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import ColumnElement, DateTime, and_, cast, exists, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, aliased

import core.sanitization as core_sanitization
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models

#: Re-exported for the callers that reason about the widened pre-filter below.
MAX_UTC_OFFSET = core_timezone.MAX_UTC_OFFSET


def is_top_level() -> ColumnElement[bool]:
    """Match the activities a reader lists: every one that is not a leg of a multisport activity.

    Returns:
        The condition; a multisport activity matches and its legs do not.
    """
    return activity_models.Activity.parent_activity_id.is_(None)


def has_no_legs() -> ColumnElement[bool]:
    """Match the activities no leg names as its multisport activity.

    Correlated on the activity's id, so it reads only that activity's legs through the ``parent_activity_id`` index.

    Returns:
        The condition; a multisport activity with legs does not match.
    """
    leg = aliased(activity_models.Activity)
    return ~exists(select(leg.id).where(leg.parent_activity_id == activity_models.Activity.id))


def is_live_strava_data() -> ColumnElement[bool]:
    """Match the activities whose data is live Strava API data: they have a Strava source and no other source.

    A Strava source whose channel is a bulk import records the id of a Strava export's activity, whose data is the
    user's own file, so it is never live Strava data. An activity a device file also recorded is the file's data, with
    the Strava activity merely attached, and so is one whose recording is unknown (its ``unknown`` source): it was not
    Strava's before the Strava activity was attached.

    Returns:
        The condition.
    """
    source = activity_models.ActivitySource
    has_strava = exists(
        select(source.id).where(
            source.activity_id == activity_models.Activity.id,
            source.kind == activity_constants.SOURCE_KIND_STRAVA,
            source.channel.is_distinct_from(activity_constants.SOURCE_CHANNEL_BULK_IMPORT),
        )
    )
    has_other = exists(
        select(source.id).where(
            source.activity_id == activity_models.Activity.id,
            or_(
                source.kind != activity_constants.SOURCE_KIND_STRAVA,
                source.channel == activity_constants.SOURCE_CHANNEL_BULK_IMPORT,
            ),
        )
    )
    return and_(has_strava, ~has_other)


def is_leaf() -> ColumnElement[bool]:
    """Match the activities that carry their own measurements: every one that is not a multisport activity.

    A multisport activity holds the sums of its legs, so adding it up beside them counts everything twice.

    Returns:
        The condition; a leg and a stand-alone activity match and a multisport activity does not.
    """
    return activity_models.Activity.activity_type != activity_constants.ActivityType.MULTISPORT.stored


def hides_calories() -> ColumnElement[bool]:
    """Match the activities whose calories only their owner may learn.

    They hide them, or hide the metric they were estimated from. A multisport activity's method is the least direct of
    its legs', so its sum may also hold a leg estimated by any more direct one. The rule of
    :func:`~modules.activities.activity.serializers.hides_calories`, for the queries that order by calories or add
    them up.

    Returns:
        The condition; it is not true, and may be NULL, for an activity whose calories are shown.
    """
    activity = activity_models.Activity
    is_sum = activity.activity_type == activity_constants.ActivityType.MULTISPORT.stored
    return or_(
        activity.hide_calories.is_(True),
        *(
            and_(
                getattr(activity, flag).is_(True),
                or_(activity.calories_method == method.stored, and_(is_sum, activity.calories_method > method.stored)),
            )
            for method, flag in activity_constants.CALORIES_METHOD_HIDE_FLAGS.items()
        ),
    )


def name_search_condition(name_search: str, *, mask_hidden_location: bool) -> ColumnElement[bool]:
    """A case-insensitive search across an activity's name and location.

    Args:
        name_search: The search term, already URL-decoded by the framework, so ``+`` and ``%`` are literal text.
        mask_hidden_location: Whether the reader must not learn a hidden location. The term then matches
            the town, city or country only of activities that show their location, because a match on a
            hidden one would reveal where it took place.

    Returns:
        A SQLAlchemy condition matching the term against name, town, city or
        country; ``%`` and ``_`` in the term match literally.
    """
    location_match = or_(
        core_sanitization.contains_ignoring_case(activity_models.Activity.town, name_search),
        core_sanitization.contains_ignoring_case(activity_models.Activity.city, name_search),
        core_sanitization.contains_ignoring_case(activity_models.Activity.country, name_search),
    )
    if mask_hidden_location:
        location_match = and_(activity_models.Activity.hide_location.is_(False), location_match)
    return or_(core_sanitization.contains_ignoring_case(activity_models.Activity.name, name_search), location_match)


def local_time_expression(instant: InstrumentedAttribute[datetime]) -> ColumnElement[datetime]:
    """An instant of an activity as a naive wall clock in the activity's own timezone.

    "Which day did this activity happen on?" is a *local* question: a 07:00 ride
    in UTC+9 belongs to that local day, not to the previous UTC one. Instants are
    stored as ``timestamptz`` and the session runs in UTC, so comparing or
    truncating them directly (``func.date(...)``, ``extract(...)``) silently answers
    in UTC — which put early-morning activities in eastern timezones and late-night
    ones in western timezones into the wrong day, week, month and year.

    Converting through the activity's stored IANA ``timezone`` first makes date
    filters, summary buckets and the global map's dates match what the athlete
    actually experienced. Activities with no stored timezone (indoor imports that
    carried no GPS) fall back to UTC.

    Args:
        instant: The activity's column to read, such as ``Activity.start_time``.

    Returns:
        A SQL expression yielding the instant as each activity's local wall clock.
    """
    # ``timezone(zone, timestamptz) -> timestamp`` is Postgres' AT TIME ZONE.
    return func.timezone(func.coalesce(activity_models.Activity.timezone, "UTC"), instant)


def local_start_time_expression() -> ColumnElement[datetime]:
    """``Activity.start_time`` as a naive wall clock in the activity's own timezone (see ``local_time_expression``).

    Returns:
        A SQL expression yielding each activity's local start wall clock.
    """
    return local_time_expression(activity_models.Activity.start_time)


def local_date_between(start_date: ColumnElement[date], end_date: ColumnElement[date]) -> ColumnElement[bool]:
    """Match the activities that started, in their own timezone, on a day of a range another table's row gives.

    The counterpart of :func:`local_date_range_conditions` for a join, with the same pre-filter for the
    ``start_time`` index.

    Args:
        start_date: The first day.
        end_date: The last day.

    Returns:
        The condition.
    """
    start_time = activity_models.Activity.start_time
    first, after = cast(start_date, DateTime), cast(end_date, DateTime) + timedelta(days=1)
    local = local_start_time_expression()
    return and_(
        start_time >= func.timezone("UTC", first) - MAX_UTC_OFFSET,
        start_time < func.timezone("UTC", after) + MAX_UTC_OFFSET,
        local >= first,
        local < after,
    )


def local_date_range_conditions(
    start_date: date | None,
    end_date: date | None,
    *,
    end_exclusive: bool,
) -> list[ColumnElement[bool]]:
    """Restrict rows to a date range evaluated in each activity's *local* timezone.

    Pairs the exact local-time predicate with an indexable pre-filter on the raw
    ``start_time`` column, widened by the maximum real UTC offset so it can never
    exclude a row the exact predicate would keep. Without the pre-filter the
    functional timezone expression would stop the query using the ``start_time``
    index at all.

    Args:
        start_date: Inclusive local start of the range, or ``None`` for open-ended.
        end_date: End of the local range, or ``None`` for open-ended.
        end_exclusive: Whether ``end_date`` is excluded from the range.

    Returns:
        The conditions to apply to the statement. Empty when both bounds are
        ``None``.
    """
    local = local_start_time_expression()
    conditions: list[ColumnElement[bool]] = []

    if start_date is not None:
        start_dt = datetime.combine(start_date, time.min)
        conditions.append(activity_models.Activity.start_time >= start_dt.replace(tzinfo=UTC) - MAX_UTC_OFFSET)
        conditions.append(local >= start_dt)

    if end_date is not None:
        end_dt = datetime.combine(end_date if end_exclusive else end_date + timedelta(days=1), time.min)
        conditions.append(activity_models.Activity.start_time < end_dt.replace(tzinfo=UTC) + MAX_UTC_OFFSET)
        conditions.append(local < end_dt)

    return conditions
