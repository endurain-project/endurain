"""CRUD operations for activities."""

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    Integer,
    Numeric,
    Row,
    Select,
    String,
    Uuid,
    all_,
    and_,
    any_,
    case,
    cast,
    distinct,
    exists,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
    union_all,
)
from sqlalchemy import (
    column as sa_column,
)
from sqlalchemy import (
    delete as sa_delete,
)
from sqlalchemy import (
    update as sa_update,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

import core.database as core_database
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.sanitization as core_sanitization
import core.sync as core_sync
import core.timezone as core_timezone
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.models as activity_models
import modules.activities.activity.query as activity_query
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.serializers as activity_serializers
import modules.activities.activity.source_crud as activity_source_crud
import modules.gears.contracts as gears_contracts
import modules.gears.gear.schema as gears_schema

logger = core_logger.get_logger(__name__)

# The order every writer locks a user's activities in: the top-level activities before any leg, each in id order, so
# two writers never each hold a row the other waits for. A writer that locks both in one statement orders by it.
_LOCK_ORDER = (activity_models.Activity.parent_activity_id.is_not(None), activity_models.Activity.id)

# Frontend sort keys resolved to their model columns. Derived from the single
# vocabulary in ``constants`` rather than restated, so a key the transport layer
# accepts always has an ordering here.
SORT_MAP: dict[str, tuple[Any, ...]] = {
    key: tuple(getattr(activity_models.Activity, name) for name in column_names)
    for key, column_names in activity_constants.ACTIVITY_SORT_FIELDS.items()
}

_DEFAULT_SORT_COLUMNS = SORT_MAP[activity_constants.DEFAULT_ACTIVITY_SORT_FIELD]

# Stands in for NULL in numeric sorts. Its sign follows the direction, so a NULL
# sorts after every real value both ascending and descending.
_NULL_SORT_SENTINEL = 999999

# Columns that need COALESCE-with-sentinel so NULLs sort last
_NUMERIC_SORT_COLUMNS = {
    activity_models.Activity.distance,
    activity_models.Activity.total_timer_time,
    activity_models.Activity.calories,
    activity_models.Activity.elevation_gain,
    activity_models.Activity.pace,
    activity_models.Activity.average_hr,
}

# Columns whose value an owner may hide from other readers, each with the ``hide_*`` flags or conditions that hide it.
# Pace answers to speed too, because the speed left visible would give it away.
_HIDEABLE_SORT_COLUMNS = {
    activity_models.Activity.start_time: (activity_models.Activity.hide_start_time,),
    activity_models.Activity.end_time: (activity_models.Activity.hide_start_time,),
    activity_models.Activity.country: (activity_models.Activity.hide_location,),
    activity_models.Activity.city: (activity_models.Activity.hide_location,),
    activity_models.Activity.town: (activity_models.Activity.hide_location,),
    activity_models.Activity.pace: (activity_models.Activity.hide_speed, activity_models.Activity.hide_pace),
    activity_models.Activity.elevation_gain: (activity_models.Activity.hide_elevation,),
    activity_models.Activity.average_hr: (activity_models.Activity.hide_hr,),
    activity_models.Activity.calories: (activity_query.hides_calories(),),
}

# Text columns coalesced to "" so an unset place name orders with the empty ones
# instead of wherever the backend happens to put NULL.
_TEXT_SORT_COLUMNS = {
    activity_models.Activity.country,
    activity_models.Activity.city,
    activity_models.Activity.town,
}


def _sort_order_by(
    sort_by: str | None, sort_order: str | None, *, mask_hidden_values: bool = False
) -> list[ColumnElement[Any]]:
    """Build the ORDER BY clauses for an activity list request.

    Args:
        sort_by: The requested sort key, already validated by the transport layer.
        sort_order: ``asc`` or ``desc``; anything else orders descending.
        mask_hidden_values: Whether the reader must not learn a hidden value. An activity whose owner hid
            the value a key orders by then sorts as if it had none, because its place in the order would
            otherwise reveal the value.

    Returns:
        One clause per column the key orders by, highest precedence first, then the id so pages are stable.
    """
    ascending = bool(sort_order and sort_order.lower() == "asc")
    columns = SORT_MAP.get(sort_by or "", _DEFAULT_SORT_COLUMNS)
    clauses: list[ColumnElement[Any]] = []
    for column in columns:
        ordered = column
        if mask_hidden_values and column in _HIDEABLE_SORT_COLUMNS:
            ordered = case((or_(*(flag.is_(True) for flag in _HIDEABLE_SORT_COLUMNS[column])), None), else_=column)
        if column in _NUMERIC_SORT_COLUMNS:
            ordered = func.coalesce(ordered, _NULL_SORT_SENTINEL if ascending else -_NULL_SORT_SENTINEL)
        elif column in _TEXT_SORT_COLUMNS:
            ordered = func.coalesce(ordered, "")
        clauses.append(ordered.asc() if ascending else ordered.desc())
    clauses.append(activity_models.Activity.id.asc() if ascending else activity_models.Activity.id.desc())
    return clauses


def _is_not_live_strava_api_activity() -> ColumnElement[bool]:
    """Return the policy predicate excluding live Strava API data.

    Returns:
        The SQL predicate.
    """
    return ~activity_query.is_live_strava_data()


def _visible_to_requester_condition(followee_ids: Sequence[uuid.UUID] | None) -> ColumnElement[bool]:
    """Build the non-owner activity visibility condition.

    Live Strava API data is owner-only under the Strava API Policy, regardless
    of the activity's Endurain visibility. That is an activity with a Strava
    source and no other: a Strava bulk-export file uploaded by the user is a file
    source and remains governed by the normal visibility rules, as is an activity
    a device file also recorded.

    Takes the requester's accepted followees already resolved, rather than a
    user id plus a session: answering "who does this person follow?" is a
    question for another bounded context, and a ``SELECT`` that has to ask it
    first is a service decision wearing a persistence layer's clothes.

    Args:
        followee_ids: The requester's accepted-followee user ids, or ``None``
            for an anonymous/public-only read.

    Returns:
        SQLAlchemy condition limiting rows to public or accepted
        follower-visible activities.
    """
    visibility_conditions = [activity_models.Activity.visibility == activity_constants.ActivityVisibility.PUBLIC.stored]
    if followee_ids:
        visibility_conditions.append(
            and_(
                activity_models.Activity.visibility == activity_constants.ActivityVisibility.FOLLOWERS.stored,
                activity_models.Activity.user_id.in_(followee_ids),
            )
        )

    return and_(
        activity_models.Activity.is_hidden.is_(False),
        _is_not_live_strava_api_activity(),
        or_(*visibility_conditions),
    )


def _apply_activity_visibility_filter[*Ts](
    stmt: Select[*Ts],
    *,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None,
) -> Select[*Ts]:
    """Apply non-owner visibility filtering to an activity query.

    Args:
        stmt: SQLAlchemy select statement.
        user_is_owner: Whether the requester owns all candidate
            rows.
        followee_ids: The requester's accepted-followee user ids, resolved by
            the caller.

    Returns:
        The original statement for owner reads, otherwise a
        filtered statement.
    """
    if user_is_owner:
        return stmt
    return stmt.where(_visible_to_requester_condition(followee_ids))


def _uses_gear(gear_id: uuid.UUID) -> ColumnElement[bool]:
    """Return the condition that an activity was done with a gear.

    Args:
        gear_id: The gear.

    Returns:
        The condition, over ``activities``.
    """
    return exists().where(
        activity_models.ActivityGear.activity_id == activity_models.Activity.id,
        activity_models.ActivityGear.gear_id == gear_id,
    )


def _apply_user_activity_filters[*Ts](
    stmt: Select[*Ts],
    *,
    activity_types: Sequence[activity_constants.ActivityType] | None,
    start_date: date | None,
    end_date: date | None,
    name_search: str | None,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None,
    gear_id: uuid.UUID | None = None,
    include_legs: bool = False,
) -> Select[*Ts]:
    """Apply the filters shared by the activity list, page and count queries.

    One definition, so a page and its total cannot disagree on what matched. A leg of a multisport activity is
    not listed, since its parent stands for it, except under a gear filter: a multisport activity carries no gear
    and its legs do.

    Args:
        stmt: SQLAlchemy select statement.
        activity_types: Optional activity types filter; an activity of any of them matches.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.
        name_search: Optional case-insensitive name search.
        user_is_owner: Whether the requester owns all candidate rows.
        followee_ids: The requester's accepted-followee user ids, resolved by
            the caller.
        gear_id: Optional gear filter.
        include_legs: Whether the legs of multisport activities are listed too; a gear filter always lists them.

    Returns:
        The filtered statement.
    """
    stmt = _apply_activity_visibility_filter(stmt, user_is_owner=user_is_owner, followee_ids=followee_ids)
    if not include_legs and gear_id is None:
        stmt = stmt.where(activity_query.is_top_level())
    if gear_id is not None:
        stmt = stmt.where(_uses_gear(gear_id))
    if activity_types:
        stmt = stmt.where(activity_models.Activity.activity_type.in_([t.stored for t in activity_types]))
    # Date filters are evaluated in each activity's own timezone, so a
    # user filtering "1 May" gets their 1 May, not UTC's.
    stmt = stmt.where(*activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=False))
    if not user_is_owner and (start_date is not None or end_date is not None):
        # A window that matched a hidden start time would reveal it: narrowing the window until the activity
        # drops out of the results pins down the date.
        stmt = stmt.where(activity_models.Activity.hide_start_time.is_(False))
    if name_search:
        stmt = stmt.where(activity_query.name_search_condition(name_search, mask_hidden_location=not user_is_owner))
    return stmt


def count_user_activities(
    user_id: uuid.UUID,
    db: Session,
    *,
    activity_types: Sequence[activity_constants.ActivityType] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    name_search: str | None = None,
    user_is_owner: bool,
    gear_id: uuid.UUID | None = None,
    followee_ids: Sequence[uuid.UUID] | None = None,
    exclude_hidden: bool = False,
) -> int:
    """Count activities owned by a user (with optional filters).

    Applies the same filters as the activity list with a SQL
    ``COUNT(*)`` so counting never loads or serializes rows.

    Args:
        user_id: Owner user ID.
        db: Database session.
        activity_types: Optional activity types filter; an activity of any of them matches.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.
        name_search: Optional case-insensitive name search.
        user_is_owner: When False, private (visibility=private) and
            hidden activities are excluded from the count.
        gear_id: Optional gear filter.
        followee_ids: The requester's accepted-followee user ids, resolved
            by the caller; ``None`` for an owner-only or anonymous read.
        exclude_hidden: When True, the owner's activities hidden from everyone are left out too.

    Returns:
        Number of matching activities.
    """
    stmt = select(func.count()).select_from(activity_models.Activity).where(activity_models.Activity.user_id == user_id)
    stmt = _apply_user_activity_filters(
        stmt,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        user_is_owner=user_is_owner,
        gear_id=gear_id,
        followee_ids=followee_ids,
    )
    if exclude_hidden:
        stmt = stmt.where(activity_models.Activity.is_hidden.is_(False))
    count = db.execute(stmt).scalar()
    return count or 0


def count_activity_per_local_week(
    user_id: uuid.UUID,
    db: Session,
    *,
    first_weekday_index: int,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None,
) -> list[activity_contracts.ActiveWeek]:
    """Count the activities a user started in each week and the days they started them on, in the database.

    The day of an activity is the one it started on in its own timezone. A multisport activity counts under its own
    type and under the types of its legs, and as one activity however many of them match. An activity hidden from
    everyone counts for nobody, its owner included.

    Args:
        user_id: Owner user ID.
        db: Database session.
        first_weekday_index: The day weeks start on, Monday being zero and Sunday six.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.
        user_is_owner: When False, only the activities visible to the requester count, without the ones that hide
            their start time.
        followee_ids: The requester's accepted-followee user ids, resolved by the caller; ``None`` for an
            owner-only or anonymous read.

    Returns:
        One entry per week with at least one matching activity, oldest first.
    """
    activity = activity_models.Activity
    shift = timedelta(days=first_weekday_index)
    local_start = activity_query.local_start_time_expression()
    # date_trunc starts a week on Monday, so the days are moved back to put the first weekday there, and forth again.
    week_start = func.date(func.date_trunc("week", local_start - shift) + shift).label("week_start")
    stmt = select(
        week_start,
        func.count(distinct(func.date(local_start))),
        func.count(distinct(func.coalesce(activity.parent_activity_id, activity.id))),
    )
    stmt = _where_counts_as_active(
        stmt,
        user_id,
        activity_types=activity_types,
        started_by=started_by,
        user_is_owner=user_is_owner,
        followee_ids=followee_ids,
    )
    stmt = stmt.group_by(week_start).order_by(week_start)
    return [activity_contracts.ActiveWeek(*row) for row in db.execute(stmt).all()]


def list_active_days(
    user_id: uuid.UUID,
    db: Session,
    *,
    start_date: date,
    end_date: date,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None,
) -> list[activity_contracts.ActiveDay]:
    """Return the days of a range a user was active on, by the rules of :func:`count_activity_per_local_week`.

    Args:
        user_id: Owner user ID.
        db: Database session.
        start_date: The first day.
        end_date: The last day.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.
        user_is_owner: When False, only the activities visible to the requester count, without the ones that hide
            their start time.
        followee_ids: The requester's accepted-followee user ids, resolved by the caller; ``None`` for an
            owner-only or anonymous read.

    Returns:
        One entry per day with at least one matching activity, oldest first.
    """
    activity = activity_models.Activity
    local_date = func.date(activity_query.local_start_time_expression()).label("local_date")
    # A leg gives the day its type only when no activity of its own does.
    types = func.array_agg(activity.activity_type).aggregate_order_by(
        activity.parent_activity_id.is_not(None), activity.start_time.desc(), activity.id
    )
    stmt = select(
        local_date, func.count(distinct(func.coalesce(activity.parent_activity_id, activity.id))), types
    ).where(*activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=False))
    stmt = _where_counts_as_active(
        stmt,
        user_id,
        activity_types=activity_types,
        started_by=started_by,
        user_is_owner=user_is_owner,
        followee_ids=followee_ids,
    )
    return [
        activity_contracts.ActiveDay(
            local_date=row[0],
            activity_count=row[1],
            activity_type=activity_constants.ActivityType.from_stored(row[2][0]),
        )
        for row in db.execute(stmt.group_by(local_date).order_by(local_date))
    ]


def _where_counts_as_active[*Ts](
    stmt: Select[*Ts],
    user_id: uuid.UUID,
    *,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None,
) -> Select[*Ts]:
    """Keep the activities that make a user active in the eyes of the requester."""
    activity = activity_models.Activity
    stmt = stmt.where(
        activity.user_id == user_id,
        activity.is_hidden.is_(False),
        activity.start_time <= started_by,
    )
    if activity_types:
        stmt = stmt.where(activity.activity_type.in_([activity_type.stored for activity_type in activity_types]))
    stmt = _apply_activity_visibility_filter(stmt, user_is_owner=user_is_owner, followee_ids=followee_ids)
    if not user_is_owner:
        # Counting an activity whose start time is hidden would reveal its day.
        stmt = stmt.where(activity.hide_start_time.is_(False))
    return stmt


def get_garminconnect_gear_activity_refs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityGarminGearRef]:
    """Return one bounded page of a user's activities that carry Garmin gear ids.

    Ordered by id and paged via ``after_id``, so assigning gear walks the user's
    history in bounded batches of two columns instead of loading every activity.

    Args:
        user_id: Owner user ID.
        db: Database session.
        after_id: Return only activities with ``id`` greater than this; ``None`` starts at the first row.
        limit: Maximum number of rows to return.

    Returns:
        The activity id and Garmin gear ids of each matching row, empty when there are none.
    """
    stmt = select(activity_models.Activity.id, activity_models.Activity.garminconnect_gear_ids).where(
        activity_models.Activity.user_id == user_id,
        func.cardinality(activity_models.Activity.garminconnect_gear_ids) > 0,
    )
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    stmt = stmt.order_by(activity_models.Activity.id).limit(limit)
    return [
        activity_contracts.ActivityGarminGearRef(id=row.id, garminconnect_gear_ids=tuple(row.garminconnect_gear_ids))
        for row in db.execute(stmt)
    ]


def get_user_activities_with_pagination(
    user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    activity_types: Sequence[activity_constants.ActivityType] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    name_search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    user_is_owner: bool,
    gear_id: uuid.UUID | None = None,
    followee_ids: Sequence[uuid.UUID] | None = None,
    include_legs: bool = False,
) -> list[activity_schema.ActivityRead]:
    """Get a page of user activities with filters and sorting.

    Args:
        user_id: Owner user ID.
        db: Database session.
        page_number: 1-based page number.
        num_records: Records per page.
        activity_types: Optional activity types filter; an activity of any of them matches.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.
        name_search: Optional case-insensitive name search.
        sort_by: Optional sort key (see ``SORT_MAP``).
        sort_order: ``asc`` or ``desc``.
        user_is_owner: When False, private/hidden activities
            are excluded.
        gear_id: Optional gear filter.
        followee_ids: The requester's accepted-followee user ids, resolved
            by the caller; ``None`` for an owner-only or anonymous read.
        include_legs: Whether the legs of multisport activities are listed too, as a walk over the whole library
            needs.

    Returns:
        The matching activity schemas, empty when there are none.
    """
    stmt = select(activity_models.Activity).where(
        activity_models.Activity.user_id == user_id,
    )
    stmt = _apply_user_activity_filters(
        stmt,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        user_is_owner=user_is_owner,
        gear_id=gear_id,
        followee_ids=followee_ids,
        include_legs=include_legs,
    )

    stmt = stmt.order_by(*_sort_order_by(sort_by, sort_order, mask_hidden_values=not user_is_owner))

    stmt = stmt.offset(core_pagination.page_offset(page_number, num_records)).limit(num_records)

    activities = db.execute(stmt).scalars().all()
    if not activities:
        return []
    return activity_serializers.serialize_and_mask(
        list(activities),
        requester_user_id=user_id if user_is_owner else None,
        force_non_owner=not user_is_owner,
    )


def count_activities_refusing_gear_type(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    gear_type: gears_schema.GearType,
    same_type_gear_ids: Collection[uuid.UUID],
    db: Session,
) -> int:
    """Count a user's activities holding a gear that would not take it as another gear type.

    Such an activity's type does not take the gear type, or it already holds another gear of that type.

    Args:
        gear_id: The gear.
        user_id: Owner user ID.
        gear_type: The gear type the gear would become.
        same_type_gear_ids: The user's other gears of that type.
        db: Database session.

    Returns:
        How many of the activities holding the gear would not take it.
    """
    taking = [activity_type.stored for activity_type in activity_constants.activity_types_taking_gear_type(gear_type)]
    other = aliased(activity_models.ActivityGear)
    holds_same_type = exists().where(
        other.activity_id == activity_models.ActivityGear.activity_id, other.gear_id.in_(same_type_gear_ids)
    )
    stmt = (
        select(func.count())
        .select_from(activity_models.ActivityGear)
        .join(activity_models.Activity, activity_models.Activity.id == activity_models.ActivityGear.activity_id)
        .where(
            activity_models.ActivityGear.gear_id == gear_id,
            activity_models.Activity.user_id == user_id,
            or_(activity_models.Activity.activity_type.not_in(taking), holds_same_type),
        )
    )
    return db.scalar(stmt) or 0


def get_activity_types(
    user_id: uuid.UUID, activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_constants.ActivityType]:
    """Return the type of each of a user's activities among some ids.

    Args:
        user_id: Owner user ID.
        activity_ids: The activity IDs to look up.
        db: Database session.

    Returns:
        The type of each activity the user owns, by activity id; an id the user does not own is left out.
    """
    if not activity_ids:
        return {}
    stmt = select(activity_models.Activity.id, activity_models.Activity.activity_type).where(
        activity_models.Activity.user_id == user_id, activity_models.Activity.id.in_(activity_ids)
    )
    return {
        activity_id: activity_constants.ActivityType.from_stored(activity_type)
        for activity_id, activity_type in db.execute(stmt)
    }


def get_distinct_activity_types_for_user(user_id: uuid.UUID, db: Session) -> list[activity_constants.ActivityType]:
    """List the distinct activity types of a user's listed activities, which leave out the legs of a multisport one.

    Args:
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The activity types, ordered by their stored id.
    """
    stmt = (
        select(activity_models.Activity.activity_type)
        .where(activity_models.Activity.user_id == user_id, activity_query.is_top_level())
        .distinct()
        .order_by(activity_models.Activity.activity_type)
    )
    return [activity_constants.ActivityType.from_stored(type_id) for type_id in db.execute(stmt).scalars().all()]


def sum_user_activities_per_timeframe_by_type(
    user_id: uuid.UUID,
    start: datetime,
    end: datetime,
    db: Session,
    *,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID] | None = None,
) -> list[activity_contracts.ActivityTypeTotals]:
    """Add up a user's activities within a date range per activity type, in the database.

    Matches the activities a reader may see for the same range and visibility, without loading them; for a
    non-owner that leaves out the activities whose start time is hidden, as the list's date filter does. An activity
    hidden from everyone counts for nobody, its owner included. The legs of a multisport activity count under their
    own types and the multisport activity itself adds nothing.
    Masking never touches distance or active time, and a non-owner's sum of calories leaves out the activities that
    hide them, so a non-owner's totals equal the sum of the matching masked rows.

    Args:
        user_id: Owner user ID.
        start: Inclusive start datetime.
        end: Inclusive end datetime.
        db: Database session.
        user_is_owner: When False, only the activities visible to the requester are added up.
        followee_ids: The requester's accepted-followee user ids, resolved by the caller; ``None`` for an
            owner-only or anonymous read.

    Returns:
        One entry per activity type with at least one matching activity; empty when there are none.
    """
    activity = activity_models.Activity
    calories = (
        activity.calories if user_is_owner else case((activity_query.hides_calories(), None), else_=activity.calories)
    )
    stmt = (
        select(
            activity.activity_type,
            func.coalesce(func.sum(activity.distance), 0),
            func.coalesce(func.sum(activity.total_timer_time), 0),
            func.coalesce(func.sum(calories), 0),
        )
        .where(
            activity.user_id == user_id,
            activity.is_hidden.is_(False),
            activity_query.is_leaf(),
            *activity_query.local_date_range_conditions(start.date(), end.date(), end_exclusive=False),
        )
        .group_by(activity.activity_type)
    )
    stmt = _apply_activity_visibility_filter(stmt, user_is_owner=user_is_owner, followee_ids=followee_ids)
    if not user_is_owner:
        # The window is a date filter: totals that counted a hidden start time would reveal its week or month,
        # the same leak the list's date filter closes.
        stmt = stmt.where(activity.hide_start_time.is_(False))
    return [
        activity_contracts.ActivityTypeTotals(
            activity_type=activity_type, distance=float(distance), time=float(time), calories=float(calories or 0)
        )
        for activity_type, distance, time, calories in db.execute(stmt).all()
    ]


def sum_user_activities_per_timeframe_and_activity_types(
    user_id: uuid.UUID,
    activity_types: list[int],
    start: datetime,
    end: datetime,
    db: Session,
    *,
    exclude_hidden: bool = False,
) -> activity_contracts.ActivityTotals:
    """Add up a user's own activities within a date range by types, in the database.

    Args:
        user_id: Owner user ID.
        activity_types: Activity types to include.
        start: Inclusive start datetime.
        end: Inclusive end datetime.
        db: Database session.
        exclude_hidden: When True, hidden activities are excluded.

    Returns:
        The count and the sums; all zero when nothing matches.
    """
    activity = activity_models.Activity
    stmt = select(
        func.count(),
        func.coalesce(func.sum(activity.calories), 0),
        func.coalesce(func.sum(activity.distance), 0),
        func.coalesce(func.sum(activity.elevation_gain), 0),
        func.coalesce(func.sum(activity.total_elapsed_time), 0),
    ).where(
        activity.user_id == user_id,
        activity.activity_type.in_(activity_types),
        activity_query.is_leaf(),
        *activity_query.local_date_range_conditions(start.date(), end.date(), end_exclusive=False),
    )
    if exclude_hidden:
        stmt = stmt.where(activity.is_hidden.is_(False))
    count, calories, distance, elevation_gain, elapsed_time = db.execute(stmt).one()
    return activity_contracts.ActivityTotals(
        count=count,
        calories=float(calories or 0),
        distance=float(distance),
        elevation_gain=float(elevation_gain or 0),
        elapsed_time=float(elapsed_time),
    )


def list_counted_activities(
    activity_ids: Collection[uuid.UUID], db: Session
) -> list[activity_contracts.CountedActivity]:
    """Return what totals count of some activities: the stand-alone ones, and the legs in place of a multisport one.

    Args:
        activity_ids: The activities; one hidden from everyone counts for nobody.
        db: Database session.

    Returns:
        The activities that count, in no particular order.
    """
    activity = activity_models.Activity
    stmt = select(
        activity.id,
        activity.parent_activity_id,
        activity.user_id,
        activity.activity_type,
        func.date(activity_query.local_start_time_expression()),
    ).where(
        or_(activity.id.in_(activity_ids), activity.parent_activity_id.in_(activity_ids)),
        activity.is_hidden.is_(False),
        activity_query.is_leaf(),
    )
    return [activity_contracts.CountedActivity(*row) for row in db.execute(stmt).all()]


def list_activities_reaching_totals(
    targets: Sequence[activity_contracts.TotalTarget],
    activity_ids: Collection[uuid.UUID],
    db: Session,
    *,
    user_is_owner: bool,
    followee_ids: Sequence[uuid.UUID],
) -> list[tuple[int, uuid.UUID]]:
    """Return which of some activities brought a running total to its target, in one statement.

    Activities are added up in the order they started, so at most one reaches each target. For another viewer only
    those they may see count, without the ones that hide their start, and one that hides the measure adds nothing.

    Args:
        targets: The totals to reach.
        activity_ids: The activities to look for.
        db: Database session.
        user_is_owner: Whether the viewer is the one user of the targets; False when the viewer is none of them.
        followee_ids: The viewer's accepted-followee user ids, resolved by the caller; read for another viewer only.

    Returns:
        The position of each target one of the activities reached, with that activity.
    """
    activity = activity_models.Activity
    measure = activity_contracts.TotalMeasure
    type_sets = list(dict.fromkeys(target.activity_types for target in targets))
    target = (
        func.unnest(
            literal([target.user_id for target in targets], postgresql.ARRAY(Uuid())),
            literal([type_sets.index(target.activity_types) for target in targets], postgresql.ARRAY(Integer())),
            literal([target.measure.value for target in targets], postgresql.ARRAY(String())),
            literal([target.start_date for target in targets], postgresql.ARRAY(Date())),
            literal([target.end_date for target in targets], postgresql.ARRAY(Date())),
            literal([target.value for target in targets], postgresql.ARRAY(BigInteger())),
        )
        .table_valued(
            sa_column("user_id", Uuid()),
            sa_column("type_set", Integer()),
            sa_column("measure", String()),
            sa_column("start_date", Date()),
            sa_column("end_date", Date()),
            sa_column("value", BigInteger()),
            with_ordinality="number",
            name="target",
        )
        .render_derived()
    )
    counted_type = (
        func.unnest(
            literal([index for index, types in enumerate(type_sets) for _ in types], postgresql.ARRAY(Integer())),
            literal([activity_type for types in type_sets for activity_type in types], postgresql.ARRAY(Integer())),
        )
        .table_valued(sa_column("type_set", Integer()), sa_column("activity_type", Integer()), name="counted_type")
        .render_derived()
    )
    calories: ColumnElement[int | None] = activity.calories.expression
    elevation_gain: ColumnElement[int | None] = activity.elevation_gain.expression
    if not user_is_owner:
        calories = case((activity_query.hides_calories(), None), else_=activity.calories)
        elevation_gain = case((activity.hide_elevation.is_(True), None), else_=activity.elevation_gain)
    added = func.coalesce(
        case(
            (target.c.measure == measure.ACTIVITIES.value, cast(1, Numeric)),
            (target.c.measure == measure.CALORIES.value, cast(calories, Numeric)),
            (target.c.measure == measure.DISTANCE.value, cast(activity.distance, Numeric)),
            (target.c.measure == measure.ELEVATION_GAIN.value, cast(elevation_gain, Numeric)),
            (target.c.measure == measure.ELAPSED_TIME.value, cast(activity.total_elapsed_time, Numeric)),
        ),
        0,
    )
    running = (
        select(
            target.c.number,
            target.c.value,
            activity.id.label("activity_id"),
            added.label("added"),
            func.sum(added)
            .over(partition_by=target.c.number, order_by=(activity.start_time, activity.id))
            .label("total"),
        )
        .select_from(target)
        .join(counted_type, counted_type.c.type_set == target.c.type_set)
        .join(
            activity,
            and_(
                activity.user_id == target.c.user_id,
                activity.activity_type == counted_type.c.activity_type,
                activity_query.local_date_between(target.c.start_date, target.c.end_date),
            ),
        )
        .where(activity.is_hidden.is_(False), activity_query.is_leaf())
    )
    running = _apply_activity_visibility_filter(running, user_is_owner=user_is_owner, followee_ids=followee_ids)
    if not user_is_owner:
        running = running.where(activity.hide_start_time.is_(False))
    reached = running.subquery()
    stmt = select(reached.c.number, reached.c.activity_id).where(
        reached.c.activity_id.in_(activity_ids),
        reached.c.total >= reached.c.value,
        reached.c.total - reached.c.added < reached.c.value,
    )
    # WITH ORDINALITY counts from 1.
    return [(number - 1, activity_id) for number, activity_id in db.execute(stmt).all()]


def _feed_slice(
    conditions: Sequence[ColumnElement[bool]],
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
    *,
    requester_user_id: uuid.UUID | None = None,
    force_non_owner: bool = False,
) -> list[activity_contracts.ActivityFeedEntry]:
    """Read one keyset slice of the activities matching ``conditions``, newest first.

    Ordered by ``(sort value DESC, id DESC)``. The sort value is the start time, or the creation time
    where the owner hid the start: a hidden start ordered among the visible ones would be pinned between
    its neighbours' start times. A hidden-start activity is therefore positioned by when it was created;
    the id is random, so it adds no ordering of its own. ``id`` is part of the key because the
    sort value is not unique — two activities sharing one would otherwise straddle the boundary and one of
    them would be skipped or repeated.

    Args:
        conditions: What the slice's activities must satisfy.
        after: The ``(sort value, id)`` position to resume strictly after, or ``None`` for the first slice.
        num_records: Maximum records to return.
        db: Database session.
        requester_user_id: The reading owner, whose own activities are left unmasked.
        force_non_owner: Mask every activity as a non-owner would see it.

    Returns:
        The slice, newest first (empty when there is nothing more).
    """
    activity = activity_models.Activity
    sort_value = case((activity.hide_start_time.is_(True), activity.created_at), else_=activity.start_time)
    stmt = select(activity, sort_value).where(*conditions)
    if after is not None:
        last_sort_value, last_id = after
        # Row-value comparison: strictly older, or the same sort value with a lower id.
        stmt = stmt.where(tuple_(sort_value, activity.id) < tuple_(literal(last_sort_value), literal(last_id)))
    stmt = stmt.order_by(sort_value.desc(), activity.id.desc()).limit(num_records)
    rows = db.execute(stmt).all()
    if not rows:
        return []
    masked = activity_serializers.serialize_and_mask(
        [orm_activity for orm_activity, _ in rows],
        requester_user_id=requester_user_id,
        force_non_owner=force_non_owner,
    )
    return [
        activity_contracts.ActivityFeedEntry(
            activity=item,
            cursor_sort_value=row_sort_value,
            cursor_id=orm_activity.id,
        )
        for (orm_activity, row_sort_value), item in zip(rows, masked, strict=True)
    ]


def get_following_feed_after(
    followee_ids: list[uuid.UUID],
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_contracts.ActivityFeedEntry]:
    """Get the next keyset slice of the following feed.

    Args:
        followee_ids: The requester's accepted-followee user ids.
        after: The ``(sort value, id)`` position to resume strictly after, or
            ``None`` for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice, newest first (empty when there is nothing more).
    """
    if not followee_ids:
        return []
    activity = activity_models.Activity
    conditions = [
        activity.user_id.in_(followee_ids),
        activity.visibility.in_(
            [
                activity_constants.ActivityVisibility.PUBLIC.stored,
                activity_constants.ActivityVisibility.FOLLOWERS.stored,
            ]
        ),
        activity.is_hidden.is_(False),
        _is_not_live_strava_api_activity(),
        activity_query.is_top_level(),
    ]
    return _feed_slice(conditions, after, num_records, db, force_non_owner=True)


def get_own_feed_after(
    user_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_contracts.ActivityFeedEntry]:
    """Get the next keyset slice of a user's own activities, in the order of the following feed.

    Every visibility and hidden activity is included, masked as the owner sees them.

    Args:
        user_id: The owner, who is also the reader.
        after: The ``(sort value, id)`` position to resume strictly after, or
            ``None`` for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice, newest first (empty when there is nothing more).
    """
    return _feed_slice(
        [activity_models.Activity.user_id == user_id, activity_query.is_top_level()],
        after,
        num_records,
        db,
        requester_user_id=user_id,
    )


def sum_gear_usage(
    gear_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, gears_contracts.UsageTotals]:
    """Total distance and moving time a user recorded against each of a set of gears, in one query.

    Lives here rather than in the gears module so the activities table is only
    ever queried by its owner. Only the gear owner's own activities count, so an
    activity another user linked to one of these gears never inflates its totals.

    Args:
        gear_ids: The gears to accumulate usage for.
        user_id: The gears' owner.
        db: Database session.

    Returns:
        Totals per gear id; every requested id is present, with zeroes when the gear has no activities.
    """
    if not gear_ids:
        return {}
    stmt = (
        select(
            activity_models.ActivityGear.gear_id,
            func.coalesce(func.sum(activity_models.Activity.distance), 0),
            func.coalesce(func.sum(activity_models.Activity.total_timer_time), 0),
        )
        .join(activity_models.Activity, activity_models.Activity.id == activity_models.ActivityGear.activity_id)
        .where(
            activity_models.ActivityGear.gear_id.in_(gear_ids),
            activity_models.Activity.user_id == user_id,
            activity_query.is_leaf(),
        )
        .group_by(activity_models.ActivityGear.gear_id)
    )
    recorded = {
        gear_id: gears_contracts.UsageTotals(distance=float(distance), time=float(moving_time))
        for gear_id, distance, moving_time in db.execute(stmt)
    }
    return {gear_id: recorded.get(gear_id, gears_contracts.UsageTotals()) for gear_id in gear_ids}


def sum_gear_usage_by_window(
    gear_id: uuid.UUID,
    user_id: uuid.UUID,
    windows: Sequence[gears_contracts.UsageWindow],
    db: Session,
) -> dict[uuid.UUID, gears_contracts.UsageTotals]:
    """Total distance and moving time per date window for one gear.

    Answers "how far has each component of this gear been ridden?" in a single
    pass over the gear's activities: each window contributes a pair of conditional
    sums, so adding a component costs two more aggregate expressions rather than
    another round trip. Windows are matched against each activity's **local** date
    (see :class:`~modules.gears.contracts.UsageWindow`).

    Only the gear owner's own activities count, as in :func:`sum_gear_usage`.

    Args:
        gear_id: The gear whose activities to accumulate.
        user_id: The gear's owner.
        windows: The date windows to accumulate over, keyed by the caller.
        db: Database session.

    Returns:
        Totals per window key. Windows with no matching activity report zeroes,
        so every requested key is always present.
    """
    if not windows:
        return {}

    local_date = func.date(activity_query.local_start_time_expression())

    columns = []
    for window in windows:
        in_window = local_date >= window.start_date
        if window.end_date is not None:
            in_window = and_(in_window, local_date <= window.end_date)
        columns.append(func.coalesce(func.sum(case((in_window, activity_models.Activity.distance), else_=0)), 0))
        columns.append(
            func.coalesce(func.sum(case((in_window, activity_models.Activity.total_timer_time), else_=0)), 0)
        )

    stmt = select(*columns).where(
        _uses_gear(gear_id),
        activity_models.Activity.user_id == user_id,
        activity_query.is_leaf(),
    )
    row = db.execute(stmt).one()

    return {
        window.key: gears_contracts.UsageTotals(
            distance=float(row[index * 2]),
            time=float(row[index * 2 + 1]),
        )
        for index, window in enumerate(windows)
    }


def get_activity_by_id_from_user_id_or_has_visibility(
    activity_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, followee_ids: Sequence[uuid.UUID] | None = None
) -> activity_schema.ActivityRead | None:
    """Get an activity by ID if owned or visible to the user.

    Args:
        activity_id: Activity ID.
        user_id: Requesting user ID.
        db: Database session.
        followee_ids: The requester's accepted-followee user ids, resolved by
            the caller.

    Returns:
        Activity schema or None if not found / not visible.
    """
    stmt = select(activity_models.Activity).where(
        or_(
            activity_models.Activity.user_id == user_id,
            _visible_to_requester_condition(followee_ids),
        ),
        activity_models.Activity.id == activity_id,
    )
    activity = db.execute(stmt).scalar_one_or_none()
    if not activity:
        return None
    schema = activity_serializers.to_read_schema(activity)
    is_owner = activity.user_id == user_id
    activity_serializers.apply_visibility_mask(schema, is_owner=is_owner)
    return schema


def get_viewable_activity_by_id_for_user(
    activity_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, followee_ids: Sequence[uuid.UUID] | None = None
) -> activity_schema.ActivityRead | None:
    """Return an activity (unmasked) iff the user may view it — child-resource authz gate.

    Enforces the same visibility rule as
    :func:`get_activity_by_id_from_user_id_or_has_visibility` (the requester must
    own the activity, or it must be public, or followers-only with an accepted
    follow — never private or hidden for a non-owner), but returns the activity
    **without** applying the field mask so child sub-resource reads (streams /
    laps / sets / workout-steps) can still inspect the activity's ``hide_*`` flags
    and ``timezone`` to apply their own per-field masking.

    This is the authorization gate for child sub-resources: it stops a non-owner
    from reading a private or followers-only activity's streams/laps/sets/steps by
    ID (OWASP A01 / IDOR). Prefer it over :func:`get_activity_by_id` (which does no
    permission check) whenever a request-facing read is scoped to a requester.

    Args:
        activity_id: Activity ID.
        user_id: Requesting user ID.
        db: Database session.
        followee_ids: The requester's accepted-followee user ids, resolved by
            the caller.

    Returns:
        The activity schema when the user may view it, otherwise ``None``.
    """
    stmt = select(activity_models.Activity).where(
        or_(
            activity_models.Activity.user_id == user_id,
            _visible_to_requester_condition(followee_ids),
        ),
        activity_models.Activity.id == activity_id,
    )
    activity = db.execute(stmt).scalar_one_or_none()
    if not activity:
        return None
    return activity_serializers.to_read_schema(activity)


def get_activity_by_id_if_is_public(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead | None:
    """Get an activity by ID if it is publicly shareable.

    Answers only the row-level question. Whether the server allows public
    shareable links at all is a policy the caller checks first — asking another
    module mid-``SELECT`` is a service decision, not a persistence one.

    Args:
        activity_id: Activity ID.
        db: Database session.

    Returns:
        Activity schema or None when not public / not found.
    """
    stmt = select(activity_models.Activity).where(
        activity_models.Activity.visibility == activity_constants.ActivityVisibility.PUBLIC.stored,
        activity_models.Activity.is_hidden.is_(False),
        _is_not_live_strava_api_activity(),
        activity_models.Activity.id == activity_id,
    )
    activity = db.execute(stmt).scalar_one_or_none()
    if not activity:
        return None
    schema = activity_serializers.to_read_schema(activity)
    activity_serializers.apply_visibility_mask(schema, is_owner=False)
    return schema


def get_existing_activity_ids(activity_ids: Sequence[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of the given activity IDs still have a row.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        The subset of ``activity_ids`` that exist.
    """
    if not activity_ids:
        return set()
    stmt = select(activity_models.Activity.id).where(activity_models.Activity.id.in_(activity_ids))
    return set(db.scalars(stmt).all())


def get_file_ids(activity_ids: Sequence[uuid.UUID], db: Session) -> dict[uuid.UUID, uuid.UUID]:
    """Return the retained file row each of the given activities references.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        The file id by activity id; an activity with no file row, or that does not exist, is absent.
    """
    if not activity_ids:
        return {}
    rows = db.execute(
        select(activity_models.Activity.id, activity_models.Activity.file_id).where(
            activity_models.Activity.id.in_(activity_ids), activity_models.Activity.file_id.isnot(None)
        )
    ).all()
    return {row.id: row.file_id for row in rows if row.file_id is not None}


def trim_activity(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    window: tuple[int, int] | None,
    parsed: activity_contracts.ActivityCore,
    db: Session,
    *,
    if_match: str,
) -> activity_schema.ActivityRead:
    """Stage the stretch an activity keeps and the values its kept samples compute; the caller commits.

    The window and the derived values move together, in one write, so an activity's numbers never describe a different
    stretch than its series does. ``start_time`` stays the instant the recording began: the stored samples are offsets
    from it and the retained file is matched on it; a read serves the shifted start.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to trim.
        window: The first and last sample offset to keep, in milliseconds from the recording's start; ``None`` to keep
            all of it.
        parsed: The activity as the analysis computed it from the kept samples.
        db: Database session.
        if_match: The ``If-Match`` precondition, checked against the row this writes.

    Returns:
        The updated activity, in the frame its row stores.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    row = db.execute(
        select(activity_models.Activity).where(
            activity_models.Activity.id == activity_id, activity_models.Activity.user_id == user_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError("Activity not found")
    core_etag.require_if_match(if_match, row.version, "activity")
    values: dict[str, object] = activity_serializers.to_derived_values(parsed)
    # A trim leaves the activity without calories, so the method that named them goes with them; the estimator settles
    # the stretch's own calories in this transaction.
    values["calories_method"] = None
    for key, value in values.items():
        setattr(row, key, value)
    row.trim_start_ms, row.trim_end_ms = window if window is not None else (None, None)
    db.flush()
    db.refresh(row)
    return activity_serializers.to_read_schema(row)


def get_trim_windows(activity_ids: Sequence[uuid.UUID], db: Session) -> dict[uuid.UUID, tuple[int, int]]:
    """Return the stretch of its recording each trimmed activity keeps.

    A caller deriving something from an activity's samples needs it: the stored samples are offsets from the instant
    the recording began, while the activity is only the kept stretch of them.

    Args:
        activity_ids: The IDs to look up.
        db: Database session.

    Returns:
        ``(first kept offset, last kept offset)`` in milliseconds by activity id; an untrimmed activity, or one that
        does not exist, is absent.
    """
    if not activity_ids:
        return {}
    windows = db.execute(
        select(
            activity_models.Activity.id, activity_models.Activity.trim_start_ms, activity_models.Activity.trim_end_ms
        ).where(activity_models.Activity.id.in_(activity_ids), activity_models.Activity.trim_start_ms.is_not(None))
    ).all()
    return {
        row.id: (row.trim_start_ms, row.trim_end_ms)
        for row in windows
        if row.trim_start_ms is not None and row.trim_end_ms is not None
    }


def get_referenced_file_ids(file_ids: Sequence[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of the given retained file rows some activity still references.

    Args:
        file_ids: The file ids to look up.
        db: Database session.

    Returns:
        The subset of ``file_ids`` an activity references.
    """
    if not file_ids:
        return set()
    referenced = db.scalars(
        select(activity_models.Activity.file_id).where(activity_models.Activity.file_id.in_(file_ids)).distinct()
    ).all()
    return {file_id for file_id in referenced if file_id is not None}


def set_activity_file_id(activity_id: uuid.UUID, file_id: uuid.UUID, db: Session) -> bool:
    """Stage the retained file row an activity references.

    A derived value, so it is written with a Core ``UPDATE`` that leaves ``version`` alone, and only while the
    activity has no file row.

    Args:
        activity_id: Target activity ID.
        file_id: The retained file row.
        db: Database session.

    Returns:
        ``True`` when the activity exists with no file row and was updated, ``False`` otherwise.
    """
    stmt = sa_update(activity_models.Activity).where(
        activity_models.Activity.id == activity_id, activity_models.Activity.file_id.is_(None)
    )
    matched = core_database.rowcount(db, stmt.values(file_id=file_id))
    db.flush()
    return matched == 1


def get_activity_by_id(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead | None:
    """Get an activity by ID without permission checks.

    Args:
        activity_id: Activity ID.
        db: Database session.

    Returns:
        Activity schema or None when not found.
    """
    stmt = select(activity_models.Activity).where(
        activity_models.Activity.id == activity_id,
    )
    activity = db.execute(stmt).scalar_one_or_none()
    if not activity:
        return None
    return activity_serializers.to_read_schema(activity)


def select_heatmap_activity_ids(
    user_id: uuid.UUID,
    *,
    activity_types: Sequence[activity_constants.ActivityType] | None,
    start_date: date | None,
    end_date: date | None,
    visible_owner_ids: Select[uuid.UUID] | None = None,
    followee_ids: Sequence[uuid.UUID] | None = None,
) -> Select[uuid.UUID]:
    """Return a query for the ids of the activities that count towards a user's heatmap.

    The user's own activities count, and with ``visible_owner_ids`` also those of these owners whose map the user may
    see. Legs are selected with their multisport activity, as the legs hold the samples. A hidden activity and a virtual
    one, whose positions are those of a virtual world, are left out. A type filter keeps an activity of one of the types
    and the legs of a multisport activity of one of them. The date range is evaluated in each activity's own timezone.

    Args:
        user_id: The user the heatmap is for.
        activity_types: Optional activity types filter.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.
        visible_owner_ids: The owners whose activities may be shown to others at all, or ``None`` to count the user's
            own activities only.
        followee_ids: The user's accepted-followee user ids, resolved by the caller; read with ``visible_owner_ids``.

    Returns:
        A select of activity ids, for a caller to use in an ``IN``.
    """
    activity = activity_models.Activity
    counts = activity.user_id == user_id
    if visible_owner_ids is not None:
        shared = [
            _visible_to_requester_condition(followee_ids),
            activity.user_id.in_(visible_owner_ids),
            activity.hide_map.is_(False),
        ]
        if start_date is not None or end_date is not None:
            # A window that matched a hidden start time would reveal it, as in the activity list.
            shared.append(activity.hide_start_time.is_(False))
        counts = or_(counts, and_(*shared))
    stmt = select(activity.id).where(
        counts,
        activity.is_hidden.is_(False),
        activity.activity_type.not_in(activity_constants.VIRTUAL_ACTIVITY_TYPES),
        *activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=False),
    )
    if activity_types:
        stored = [activity_type.stored for activity_type in activity_types]
        parent = aliased(activity_models.Activity)
        stmt = stmt.outerjoin(parent, parent.id == activity.parent_activity_id).where(
            or_(activity.activity_type.in_(stored), parent.activity_type.in_(stored))
        )
    return stmt


def select_record_activities(
    owner_ids: Collection[uuid.UUID],
    *,
    user_is_owner: bool,
    activity_types: Collection[activity_constants.ActivityType],
    followee_ids: Sequence[uuid.UUID],
    hide_flags: Collection[str],
    started_from: datetime | None,
) -> Select[*tuple[Any, ...]]:
    """Return a query for the activities that count towards the records of some users.

    Stand-alone activities and legs of the types count, and one hidden from everyone counts for nobody. For another
    viewer only those they may see count, without the ones a set ``hide_*`` flag of those given withholds.

    Args:
        owner_ids: The users whose records they are.
        user_is_owner: Whether the viewer is the one user given; False when the viewer is none of them.
        activity_types: The types that count.
        followee_ids: The viewer's accepted-followee user ids, resolved by the caller; read for another viewer only.
        hide_flags: The ``hide_*`` flags that leave an activity out for another viewer.
        started_from: Count only activities that started at or after this, a leg by the start of its multisport
            activity; ``None`` counts them however old.

    Returns:
        A select of ``activity_id``, ``user_id``, ``start_time``, ``visible_start``, ``timezone``, ``distance`` and
        ``elevation_gain``. ``visible_start`` is the start to answer, null when the viewer may not learn it; it also
        orders equal values, so that a place among them does not give a hidden start away. ``timezone`` is null when
        the activity hides its location from the viewer, as it names where it was.
    """
    activity = activity_models.Activity
    visible_start: ColumnElement[datetime] = activity.start_time.expression
    timezone: ColumnElement[str | None] = activity.timezone.expression
    if not user_is_owner:
        visible_start = case((activity.hide_start_time.is_(True), None), else_=activity.start_time)
        timezone = case((activity.hide_location.is_(True), None), else_=activity.timezone)
    stmt = select(
        activity.id.label("activity_id"),
        activity.user_id.label("user_id"),
        activity.start_time.label("start_time"),
        visible_start.label("visible_start"),
        timezone.label("timezone"),
        activity.distance.label("distance"),
        activity.elevation_gain.label("elevation_gain"),
    ).where(
        activity.user_id.in_(owner_ids),
        activity.is_hidden.is_(False),
        activity.activity_type.in_([activity_type.stored for activity_type in activity_types]),
    )
    if not user_is_owner:
        stmt = stmt.where(
            _visible_to_requester_condition(followee_ids),
            *(getattr(activity, flag).is_(False) for flag in hide_flags),
        )
    if started_from is not None:
        parent = aliased(activity_models.Activity)
        stmt = stmt.outerjoin(parent, parent.id == activity.parent_activity_id).where(
            func.coalesce(parent.start_time, activity.start_time) >= started_from
        )
    return stmt


def _to_record_activity(row: Row[*tuple[Any, ...]]) -> activity_contracts.RecordActivity:
    """Read one row of a record query.

    Args:
        row: The row, with ``activity_id``, ``start_time``, ``visible_start``, ``timezone`` and ``value``.

    Returns:
        The activity and its value.
    """
    return activity_contracts.RecordActivity(
        row.activity_id, row.start_time, row.visible_start, row.timezone, row.value
    )


def list_top_record_activities(
    rankings: Sequence[tuple[Select[*tuple[Any, ...]], activity_contracts.RecordMeasure]], db: Session, *, limit: int
) -> list[list[activity_contracts.RecordActivity]]:
    """Return the activities with the largest values of several records, in one statement.

    An activity without the value, or with 0, takes no place. Equal values rank the earlier activity first.

    Args:
        rankings: For each record, at least one, its activities from :func:`select_record_activities` and the value it
            ranks.
        db: Database session.
        limit: How many places each record has.

    Returns:
        The activities of each record in the order given, best first.
    """
    places = []
    for index, (activities, measure) in enumerate(rankings):
        counted = activities.subquery()
        value = counted.c[measure.value]
        best = (
            select(
                literal(index).label("ranking"),
                counted.c.activity_id,
                counted.c.start_time,
                counted.c.visible_start,
                counted.c.timezone,
                value.label("value"),
            )
            .where(value > 0)
            .order_by(value.desc(), counted.c.visible_start, counted.c.activity_id)
            .limit(limit)
        )
        places.append(select(best.subquery()))
    ranked = union_all(*places).subquery()
    tops: list[list[activity_contracts.RecordActivity]] = [[] for _ in rankings]
    for row in db.execute(
        select(ranked).order_by(ranked.c.ranking, ranked.c.value.desc(), ranked.c.visible_start, ranked.c.activity_id)
    ):
        tops[row.ranking].append(_to_record_activity(row))
    return tops


def list_record_activity_places(
    rankings: Sequence[tuple[Select[*tuple[Any, ...]], activity_contracts.RecordMeasure]],
    activity_ids: Collection[uuid.UUID],
    db: Session,
    *,
    limit: int,
) -> list[list[activity_contracts.RecordActivityPlace]]:
    """Return the places some activities took in several records when they were done, in one statement.

    An activity is ranked among those of its owner that started before it. One of them with an equal value ranks ahead.

    Args:
        rankings: For each record, at least one, its activities from :func:`select_record_activities` and the value it
            ranks.
        activity_ids: The activities to place; one that does not count for a record takes no place in it.
        db: Database session.
        limit: How many places each record has.

    Returns:
        The places taken in each record, in the order given.
    """
    taken = []
    for index, (activities, measure) in enumerate(rankings):
        placed, earlier = activities.subquery(), activities.subquery()
        value = placed.c[measure.value]
        ahead = (
            select(literal(1))
            .where(
                earlier.c.user_id == placed.c.user_id,
                earlier.c[measure.value] >= value,
                tuple_(earlier.c.start_time, earlier.c.activity_id) < tuple_(placed.c.start_time, placed.c.activity_id),
            )
            .limit(limit)
            .correlate(placed)
            .subquery()
        )
        # Lateral, so that the count is made once for both the filter and the place.
        counted = select(func.count().label("ahead")).select_from(ahead).lateral()
        taken.append(
            select(literal(index).label("ranking"), placed.c.activity_id, value.label("value"), counted.c.ahead)
            .join(counted, true())
            .where(placed.c.activity_id.in_(activity_ids), value > 0, counted.c.ahead < limit)
        )
    places: list[list[activity_contracts.RecordActivityPlace]] = [[] for _ in rankings]
    for row in db.execute(union_all(*taken)):
        places[row.ranking].append(activity_contracts.RecordActivityPlace(row.activity_id, row.value, row.ahead + 1))
    return places


def list_record_activity_history(
    activities: Select[*tuple[Any, ...]],
    measure: activity_contracts.RecordMeasure,
    db: Session,
    *,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[activity_contracts.RecordActivity]:
    """Return one keyset slice of the activities that hold a value a record ranks, newest first.

    Args:
        activities: The activities from :func:`select_record_activities`.
        measure: The value the record ranks; an activity without it, or with 0, is left out.
        db: Database session.
        after: The start and id of the last activity of the slice before, or ``None`` for the first slice.
        limit: Maximum number of activities.

    Returns:
        The activities, by start and then id, both descending.
    """
    counted = activities.subquery()
    value = counted.c[measure.value]
    stmt = select(
        counted.c.activity_id,
        counted.c.start_time,
        counted.c.visible_start,
        counted.c.timezone,
        value.label("value"),
    ).where(value > 0)
    if after is not None:
        stmt = stmt.where(tuple_(counted.c.start_time, counted.c.activity_id) < tuple_(*after))
    stmt = stmt.order_by(counted.c.start_time.desc(), counted.c.activity_id.desc()).limit(limit)
    return [_to_record_activity(row) for row in db.execute(stmt)]


def get_leg_ids_by_parent(
    parent_ids: Sequence[uuid.UUID], db: Session, *, without_live_strava: bool = False
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Get the legs of several multisport activities, each parent's in start order.

    Args:
        parent_ids: IDs of the activities to look the legs of up.
        db: Database session.
        without_live_strava: Whether to leave out the legs that are live Strava API data, which only their owner may
            see.

    Returns:
        The leg IDs by parent, earliest start first; an activity with no legs (left) is absent.
    """
    if not parent_ids:
        return {}
    stmt = (
        select(activity_models.Activity.parent_activity_id, activity_models.Activity.id)
        .where(activity_models.Activity.parent_activity_id.in_(parent_ids))
        .order_by(activity_models.Activity.start_time, activity_models.Activity.id)
    )
    if without_live_strava:
        stmt = stmt.where(_is_not_live_strava_api_activity())
    legs: dict[uuid.UUID, list[uuid.UUID]] = {}
    for parent_id, leg_id in db.execute(stmt).all():
        if parent_id is not None:
            legs.setdefault(parent_id, []).append(leg_id)
    return legs


def get_types_of_activities(
    activity_ids: Sequence[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_constants.ActivityType]:
    """Get the sport of several activities, with one query that reads only the id and type.

    Args:
        activity_ids: IDs of the activities.
        db: Database session.

    Returns:
        The type by activity ID; an activity that does not exist is absent.
    """
    if not activity_ids:
        return {}
    stmt = select(activity_models.Activity.id, activity_models.Activity.activity_type).where(
        activity_models.Activity.id.in_(activity_ids)
    )
    return {
        activity_id: activity_constants.ActivityType.from_stored(activity_type)
        for activity_id, activity_type in db.execute(stmt)
    }


def get_standalone_activities_starting_between(
    user_id: uuid.UUID, earliest: datetime, latest: datetime, db: Session
) -> list[activity_schema.ActivityRead]:
    """Get a user's activities that are neither a leg nor a multisport activity and start within a window.

    Args:
        user_id: Owner user ID.
        earliest: The earliest start, inclusive.
        latest: The latest start, inclusive.
        db: Database session.

    Returns:
        The activities, earliest start first.
    """
    rows = db.scalars(
        select(activity_models.Activity)
        .where(
            activity_models.Activity.user_id == user_id,
            activity_models.Activity.parent_activity_id.is_(None),
            activity_query.has_no_legs(),
            activity_models.Activity.start_time.between(earliest, latest),
        )
        .order_by(activity_models.Activity.start_time, activity_models.Activity.id)
    )
    return [activity_serializers.to_read_schema(row) for row in rows]


def lock_standalone_activities(
    user_id: uuid.UUID, activity_ids: Collection[uuid.UUID], db: Session
) -> list[activity_schema.ActivityRead]:
    """Lock the given activities of a user that are still neither a leg nor a multisport activity.

    Args:
        user_id: Owner user ID.
        activity_ids: The activities to lock.
        db: Database session.

    Returns:
        The locked activities, earliest start first; one that no longer exists, is a leg or has legs is absent.
    """
    rows = db.scalars(
        select(activity_models.Activity)
        .where(
            activity_models.Activity.user_id == user_id,
            activity_models.Activity.id.in_(activity_ids),
            activity_models.Activity.parent_activity_id.is_(None),
            activity_query.has_no_legs(),
        )
        .order_by(activity_models.Activity.id)
        .with_for_update()
    ).all()
    return sorted((activity_serializers.to_read_schema(row) for row in rows), key=lambda leg: (leg.start_time, leg.id))


def lock_key_share(activity_id: uuid.UUID, db: Session) -> None:
    """Take a ``FOR KEY SHARE`` lock on an activity until the transaction ends.

    It conflicts only with ``FOR UPDATE``, which :func:`lock_standalone_activities` and :func:`adopt_legs` take, and
    with a delete: edits of the activity and other key-share holders do not wait.

    Args:
        activity_id: The activity; nothing is locked when it does not exist.
        db: Database session.
    """
    db.execute(
        select(activity_models.Activity.id)
        .where(activity_models.Activity.id == activity_id)
        .with_for_update(read=True, key_share=True)
    )


def adopt_legs(
    user_id: uuid.UUID,
    leg_ids: Collection[uuid.UUID],
    parent_activity_id: uuid.UUID,
    privacy: activity_schema.ActivityEdit,
    db: Session,
) -> list[tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]]:
    """Stage a multisport activity as the parent of existing activities, with the privacy it owns for its legs.

    Written through the ORM, so every leg's ``version`` moves and its ``updated_at`` is stamped: both the parent and
    the privacy are user-visible.

    Args:
        user_id: Owner user ID.
        leg_ids: The activities that become legs.
        parent_activity_id: The multisport activity.
        privacy: The edit whose privacy fields every leg takes.
        db: Database session.

    Returns:
        The ``(before, after)`` of each leg, in id order.
    """
    values = {**_privacy_values(privacy), "parent_activity_id": parent_activity_id}
    legs = db.scalars(
        select(activity_models.Activity)
        .where(activity_models.Activity.user_id == user_id, activity_models.Activity.id.in_(leg_ids))
        .order_by(activity_models.Activity.id)
        .with_for_update()
    ).all()
    return [_write_leg(leg, values, db) for leg in legs]


def _privacy_values(edit: activity_schema.ActivityEdit) -> dict[str, object]:
    """Return the privacy fields an edit sets, by column, for the legs that take their parent's privacy.

    Args:
        edit: The edit.

    Returns:
        The column values of the edit's privacy fields.
    """
    return {
        key: value
        for key, value in activity_serializers.to_update_values(edit).items()
        if key in activity_constants.PRIVACY_FIELDS
    }


def _write_leg(
    leg: activity_models.Activity, values: Mapping[str, object], db: Session
) -> tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]:
    """Stage column values on a locked leg through the ORM, so its ``version`` moves and ``updated_at`` is stamped.

    Args:
        leg: The leg, locked by the caller.
        values: The column values to set.
        db: Database session.

    Returns:
        The leg before and after the write.
    """
    before = activity_serializers.to_read_schema(leg)
    for key, value in values.items():
        setattr(leg, key, value)
    db.flush()
    db.refresh(leg)
    return before, activity_serializers.to_read_schema(leg)


def _legs_condition(parent_id: uuid.UUID, *, user_is_owner: bool) -> ColumnElement[bool]:
    """Build the condition matching the legs of a multisport activity the requester may see.

    The legs take their parent's privacy, so a requester who may see the parent may see them, except a leg that is
    live Strava API data, which is its owner's only, as every such activity is.

    Args:
        parent_id: ID of the multisport activity.
        user_is_owner: Whether the requester owns the activity.

    Returns:
        The condition.
    """
    is_leg = activity_models.Activity.parent_activity_id == parent_id
    return is_leg if user_is_owner else and_(is_leg, _is_not_live_strava_api_activity())


def get_legs_page(
    parent_id: uuid.UUID,
    db: Session,
    *,
    requester_user_id: uuid.UUID | None,
    user_is_owner: bool,
    page_number: int,
    num_records: int,
) -> list[activity_schema.ActivityRead]:
    """Get one page of the legs of a multisport activity the requester may see, earliest start first, masked for them.

    Args:
        parent_id: ID of the multisport activity.
        db: Database session.
        requester_user_id: The authenticated caller, or ``None`` for an anonymous one.
        user_is_owner: Whether the requester owns the activity; any other requester does not get a leg that is live
            Strava API data.
        page_number: 1-based page number.
        num_records: Records per page.

    Returns:
        The legs on the page, empty when the activity has none.
    """
    stmt = (
        select(activity_models.Activity)
        .where(_legs_condition(parent_id, user_is_owner=user_is_owner))
        .order_by(activity_models.Activity.start_time, activity_models.Activity.id)
        .offset(core_pagination.page_offset(page_number, num_records))
        .limit(num_records)
    )
    legs = db.execute(stmt).scalars().all()
    return activity_serializers.serialize_and_mask(list(legs), requester_user_id=requester_user_id)


def count_legs(parent_id: uuid.UUID, db: Session, *, user_is_owner: bool) -> int:
    """Count the legs of a multisport activity the requester may see, as :func:`get_legs_page` lists them.

    Args:
        parent_id: ID of the multisport activity.
        db: Database session.
        user_is_owner: Whether the requester owns the activity.

    Returns:
        The number of legs, zero for an activity that has none.
    """
    stmt = (
        select(func.count())
        .select_from(activity_models.Activity)
        .where(_legs_condition(parent_id, user_is_owner=user_is_owner))
    )
    return db.execute(stmt).scalar_one()


def get_activity_by_id_from_user_id(
    activity_id: uuid.UUID, user_id: uuid.UUID, db: Session
) -> activity_schema.ActivityRead | None:
    """Get a user's activity by ID.

    Args:
        activity_id: Activity ID.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        Activity schema or None when not found.
    """
    stmt = select(activity_models.Activity).where(
        activity_models.Activity.user_id == user_id,
        activity_models.Activity.id == activity_id,
    )
    activity = db.execute(stmt).scalar_one_or_none()
    if not activity:
        return None
    return activity_serializers.to_read_schema(activity)


def create_activity(
    activity: activity_contracts.ActivityCore,
    db: Session,
    *,
    source: activity_contracts.NewSource | None = None,
    parent_activity_id: uuid.UUID | None = None,
    analysis_version: int = 0,
    activity_id: uuid.UUID | None = None,
    file_id: uuid.UUID | None = None,
) -> activity_schema.ActivityRead:
    """Stage a new activity.

    Pure persistence: notifications and derived work (thumbnails, HR zones) are
    decoupled to ``activity.created`` subscribers. The caller publishes
    the event after the activity's children are stored; this function only stages
    the row (flushed, not committed).

    Args:
        activity: Strict ``ActivityCore`` ingestion schema to persist.
        db: Database session.
        source: The source to store with the row, so a re-import of the same provider activity or file is recognised.
            Stored in the same flush as the activity: the unique indexes on sources then settle two imports racing.
            ``None`` for an activity nothing identifies, which is stored with an unknown source: every activity has
            one, so none is ever taken for live Strava data because a Strava recording was attached to it.
        parent_activity_id: The multisport activity the new activity is a leg of, or ``None`` for any other.
        analysis_version: The version of the file analysis that computed the activity's values, 0 for a row that no
            analysis computed. The server owns it, so it is not part of ``activity``.
        activity_id: The ID to store the activity under, for a caller that must name it before the row exists (a file
            stored under it first); ``None`` generates one. The server owns it, so it is not part of ``activity``.
        file_id: The retained source file row the activity is stored with, or ``None``. The server owns it, so it is
            not part of ``activity``.

    Returns:
        The stored activity as the read schema, with the generated ``id`` and ``created_at`` populated from the row.
    """
    if activity.user_id is None:
        raise core_exceptions.InvalidInputError("Activity user_id is required")

    # Normalize the start time to a UTC-aware datetime at the persistence
    # boundary. Parsers emit naive UTC wall-clock values and providers emit
    # ISO strings; to_utc_aware coerces both to aware UTC and returns None for
    # a missing value, so we never persist or compare a naive/absent start
    # time.
    normalized_start_time = core_timezone.to_utc_aware(activity.start_time)
    if normalized_start_time is None:
        raise core_exceptions.InvalidInputError("Activity start_time is required and must be a valid datetime")

    new_activity = activity_serializers.to_orm(activity)
    new_activity.sources.append(
        activity_source_crud.to_orm(
            activity.user_id, source if source is not None else activity_contracts.UNKNOWN_SOURCE, is_primary=True
        )
    )
    new_activity.parent_activity_id = parent_activity_id
    new_activity.analysis_version = analysis_version
    new_activity.start_latitude = activity.start_latitude
    new_activity.start_longitude = activity.start_longitude
    new_activity.file_id = file_id
    if activity_id is not None:
        new_activity.id = activity_id

    db.add(new_activity)
    # Flush so the generated id / created_at are available. The caller owns the
    # commit, so the whole unit of work (activity + children + outbox row) is
    # one transaction.
    db.flush()
    db.refresh(new_activity)

    # Build the read schema from the stored row. Returning a freshly serialized
    # ``Activity`` (rather than handing back the mutated input) is what makes the
    # declared ``ActivityCore -> Activity`` signature true: the generated id and
    # ``created_at`` belong to the read model, which the ingestion contract
    # deliberately does not carry.
    created = activity_serializers.to_read_schema(new_activity)

    return created


def set_activity_thumbnail_key(
    activity_id: uuid.UUID,
    thumbnail_path: str | None,
    db: Session,
    *,
    expected_key: str | None = None,
) -> bool:
    """Stage the map thumbnail path for an activity.

    A derived value, so it is written with a Core ``UPDATE`` that leaves ``version``
    alone: a background render must not invalidate the ETag of a user who is
    mid-edit.

    Args:
        activity_id: Target activity ID.
        thumbnail_path: Absolute path to the thumbnail file.
        db: Database session.
        expected_key: When given, write only if the activity still holds this key, so a
            reconciliation pass never overwrites a key stored after it read the row.

    Returns:
        True when the activity exists (and holds ``expected_key`` when given) and was
        updated, False otherwise.
    """
    stmt = sa_update(activity_models.Activity).where(activity_models.Activity.id == activity_id)
    if expected_key is not None:
        stmt = stmt.where(activity_models.Activity.map_thumbnail_path == expected_key)
    matched = core_database.rowcount(db, stmt.values(map_thumbnail_path=thumbnail_path))
    db.flush()
    if matched == 0:
        logger.warning(
            "Activity not found when setting the thumbnail path",
            extra=core_logger.context(activity_id=activity_id),
        )
        return False
    return True


def update_derived_values(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    expected_file_id: uuid.UUID | None,
    db: Session,
) -> bool:
    """Stage the columns a reprocess of the activity's file computed and the version of that analysis.

    The athlete's perceived exertion and feeling are not written: the stored value is already the file's or the
    owner's, and a rating the owner cleared stays cleared.

    Derived values, so they are written with a Core ``UPDATE`` that leaves ``version`` alone: a client mid-edit
    keeps a valid ``ETag``. ``updated_at`` is stamped, so a syncing client refetches.

    The write holds only while the activity still references the file the analysis read and is still below
    ``analysis_version``, so a reprocess that read an old file never overwrites what a better source recomputed the
    activity from since: a recompute that keeps a file changes the reference, and one that keeps none (which leaves
    the reference ``None``) stamps the current version.

    Args:
        activity_id: Target activity ID.
        parsed: The activity as the analysis parsed it. Only its derived columns are written, and its ``user_id``
            must be the activity's owner, so another user's activity is never written.
        analysis_version: The version of the analysis that computed them.
        expected_file_id: The retained file row the analysis read the activity's file from; ``None`` for an activity
            with no file row.
        db: Database session.

    Returns:
        True when the owner's activity exists, still references that file, is below ``analysis_version`` and was
        updated, False otherwise.
    """
    matched = core_database.rowcount(
        db,
        sa_update(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            activity_models.Activity.user_id == parsed.user_id,
            activity_models.Activity.file_id.is_not_distinct_from(expected_file_id),
            activity_models.Activity.analysis_version < analysis_version,
        )
        .values(**activity_serializers.to_derived_values(parsed), analysis_version=analysis_version),
    )
    db.flush()
    return matched > 0


def update_recomputed_values(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    *,
    take_text: bool,
    db: Session,
) -> bool:
    """Stage what a better source of an activity computed: its derived columns and its start.

    Every derived column is written, a value the source lacks included, and so is ``start_time``, which the next
    reprocess of the new file matches. The exceptions are the athlete's perceived exertion and feeling: the source
    only fills one the activity has none of, and the stored one stays otherwise; a rating the source does not record
    leaves its column alone. ``version`` stays unless ``take_text``: the name and the description are
    client-editable, so taking the source's bumps it and a stale client write is refused.

    Args:
        activity_id: Target activity ID.
        parsed: The activity as the better source parsed it; its ``user_id`` must be the activity's owner.
        analysis_version: The version of the analysis that computed the values.
        take_text: Whether the activity also takes the source's name and description.
        db: Database session.

    Returns:
        True when the owner's activity exists and was updated, False otherwise.
    """
    values: dict[str, object] = {
        **activity_serializers.to_derived_values(parsed),
        **activity_serializers.to_athlete_rating_fills(parsed),
        "start_time": core_timezone.to_utc_aware(parsed.start_time),
        "analysis_version": analysis_version,
    }
    if take_text:
        values.update(
            name=parsed.name,
            description=core_sanitization.sanitize_markdown(parsed.description),
            version=activity_models.Activity.version + 1,
        )
    matched = core_database.rowcount(
        db,
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id, activity_models.Activity.user_id == parsed.user_id)
        .values(**values),
    )
    db.flush()
    return matched > 0


def set_start_point(activity_id: uuid.UUID, latitude: float, longitude: float, db: Session) -> bool:
    """Stage the start point of an activity that has none, leaving ``version`` and ``updated_at`` alone.

    A derived value taken from the activity's samples, so a start point already stored, a provider's included, stays.

    Args:
        activity_id: Target activity ID.
        latitude: Latitude of the first positioned sample.
        longitude: Longitude of the first positioned sample.
        db: Database session.

    Returns:
        ``True`` when the activity had no start point and took this one.
    """
    matched = core_database.rowcount(
        db,
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id, activity_models.Activity.start_latitude.is_(None))
        .values(start_latitude=latitude, start_longitude=longitude, updated_at=activity_models.Activity.updated_at),
    )
    db.flush()
    return matched > 0


def lock_file_id(activity_id: uuid.UUID, db: Session) -> tuple[bool, uuid.UUID | None]:
    """Lock an activity row until the transaction ends and read the file row it references.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        Whether the activity exists, and its file row id (``None`` when it has none).
    """
    row = db.execute(
        select(activity_models.Activity.file_id).where(activity_models.Activity.id == activity_id).with_for_update()
    ).first()
    return (row is not None, row[0] if row is not None else None)


def replace_file_id(
    activity_id: uuid.UUID, expected_file_id: uuid.UUID | None, file_id: uuid.UUID | None, db: Session
) -> bool:
    """Stage the retained file row an activity references, while it references the one the caller expects.

    A derived value, so it is written with a Core ``UPDATE`` that leaves ``version`` alone.

    Args:
        activity_id: Target activity ID.
        expected_file_id: The row it must reference now; ``None`` for an activity with no file row.
        file_id: The row it references from now on; ``None`` when it keeps no file.
        db: Database session.

    Returns:
        ``True`` when the activity referenced the expected row and was updated, ``False`` otherwise.
    """
    matched = core_database.rowcount(
        db,
        sa_update(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            activity_models.Activity.file_id.is_not_distinct_from(expected_file_id),
        )
        .values(file_id=file_id),
    )
    db.flush()
    return matched == 1


def release_file_references(file_ids: Sequence[uuid.UUID], analysis_version: int, db: Session) -> set[uuid.UUID]:
    """Stage the clearing of the file reference of every activity that references one of the given file rows.

    A file is left alone when any activity referencing it is below ``analysis_version``: the reprocess still needs it.
    A Core ``UPDATE`` that leaves ``version`` and ``updated_at`` alone, as the file reference is not something a
    client reads, so no syncing client refetches the activities.

    The activities are locked, in id order, before the caller locks the file rows, the order a recompute of an
    activity takes them (the activity, then its old file row), so the two never deadlock.

    Args:
        file_ids: The retained file rows.
        analysis_version: The current analysis version.
        db: Database session.

    Returns:
        The file rows no activity references any more, those that had no reference included.
    """
    if not file_ids:
        return set()
    model = activity_models.Activity
    # The versions are read from the locked rows: a restore may be sending an activity back to the reprocess.
    held = db.execute(
        select(model.id, model.file_id, model.analysis_version)
        .where(model.file_id.in_(file_ids))
        .order_by(model.id)
        .with_for_update()
    ).all()
    releasable = set(file_ids) - {row.file_id for row in held if row.analysis_version < analysis_version}
    released_ids = [row.id for row in held if row.file_id in releasable]
    if released_ids:
        db.execute(sa_update(model).where(model.id.in_(released_ids)).values(file_id=None, updated_at=model.updated_at))
        db.flush()
    return releasable


def detach_file(activity_ids: Collection[uuid.UUID], file_id: uuid.UUID, db: Session) -> None:
    """Stage the clearing of the file reference of the given activities that reference one file row.

    A Core ``UPDATE`` that leaves ``version`` and ``updated_at`` alone, as the file reference is not something a
    client reads. The caller holds the activities' locks and commits.

    Args:
        activity_ids: The activities.
        file_id: The file row whose references are cleared; a reference to another row stays.
        db: Database session.
    """
    model = activity_models.Activity
    db.execute(
        sa_update(model)
        .where(model.id.in_(activity_ids), model.file_id == file_id)
        .values(file_id=None, updated_at=model.updated_at)
    )
    db.flush()


def attach_source(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    source: activity_contracts.NewSource,
    db: Session,
    *,
    is_primary: bool = False,
) -> activity_schema.ActivityRead:
    """Stage a source on an activity a recording of the same effort came from, and note the change.

    The source joins the activity's loaded collection, so a read in this transaction sees it. The change is one a
    client reads and does not edit, so ``updated_at`` moves and ``version`` does not.

    Args:
        activity_id: The activity.
        user_id: The owner.
        source: The source to add.
        db: Database session; the caller commits.
        is_primary: Whether the activity's data comes from it from now on.

    Returns:
        The activity as it reads now.

    Raises:
        NotFoundError: When the activity is gone or is not the owner's.
    """
    row = db.scalars(
        select(activity_models.Activity).where(
            activity_models.Activity.id == activity_id, activity_models.Activity.user_id == user_id
        )
    ).one_or_none()
    if row is None:
        raise core_exceptions.NotFoundError(f"Activity with id {activity_id} not found")
    if is_primary:
        activity_source_crud.clear_primary(activity_id, db)
    row.sources.append(activity_source_crud.to_orm(user_id, source, is_primary=is_primary))
    db.flush()
    touch_activity(activity_id, db)
    db.refresh(row)
    return activity_serializers.to_read_schema(row)


def is_live_strava_activity(activity_id: uuid.UUID, db: Session) -> bool:
    """Return whether an activity's only sources are Strava's.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        ``True`` when it has a Strava source and no other.
    """
    return (
        db.scalars(
            select(activity_models.Activity.id).where(
                activity_models.Activity.id == activity_id, activity_query.is_live_strava_data()
            )
        ).first()
        is not None
    )


def list_effort_candidates(
    user_id: uuid.UUID, start: datetime, end: datetime, lookback: timedelta, db: Session
) -> list[activity_contracts.EffortCandidate]:
    """List a user's top-level activities that overlap a recording, or lie so close to it that they may.

    A multisport leg is never a candidate: its parent stands for it. A hidden activity is one, with ``is_hidden`` set
    so the matching can prefer a visible one. The window reads the ``(user_id, start_time)`` index: an activity that
    starts up to ``lookback`` before the recording and no later than its end.

    Args:
        user_id: The owner.
        start: When the recording starts.
        end: When the recording ends.
        lookback: How long before the recording's start a candidate may start.
        db: Database session.

    Returns:
        The candidates, earliest start first.
    """
    rows = db.execute(
        select(
            activity_models.Activity.id,
            activity_models.Activity.start_time,
            activity_models.Activity.end_time,
            activity_models.Activity.activity_type,
            activity_models.Activity.is_hidden,
        )
        .where(
            activity_models.Activity.user_id == user_id,
            activity_query.is_top_level(),
            activity_models.Activity.start_time >= start - lookback,
            activity_models.Activity.start_time <= end,
            activity_models.Activity.end_time >= start,
        )
        .order_by(activity_models.Activity.start_time, activity_models.Activity.id)
    ).all()
    return [
        activity_contracts.EffortCandidate(row.id, row.start_time, row.end_time, row.activity_type, row.is_hidden)
        for row in rows
    ]


def count_owners_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the users who own activities after a position, in id order.

    Args:
        after: Count the users after this id; ``None`` counts them all.
        db: Database session.

    Returns:
        How many there are.
    """
    stmt = select(func.count(activity_models.Activity.user_id.distinct()))
    if after is not None:
        stmt = stmt.where(activity_models.Activity.user_id > after)
    return db.scalar(stmt) or 0


def list_owner_ids_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the users who own activities, in id order, after a position.

    Args:
        after: List the users after this id; ``None`` from the first.
        limit: The most ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` user ids.
    """
    stmt = select(activity_models.Activity.user_id).where(activity_models.Activity.user_id.is_not(None)).distinct()
    if after is not None:
        stmt = stmt.where(activity_models.Activity.user_id > after)
    return list(db.scalars(stmt.order_by(activity_models.Activity.user_id).limit(limit)).all())


def _lacks_heart_rate_source(after: uuid.UUID | None) -> ColumnElement[bool]:
    """Match the activities after an id that reference a retained file and have no heart-rate source."""
    activity = activity_models.Activity
    lacks = and_(activity.file_id.is_not(None), activity.heart_rate_source.is_(None))
    return lacks if after is None else and_(lacks, activity.id > after)


def count_without_heart_rate_source_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities that reference a retained file and have no heart-rate source, after a position.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return db.scalar(select(func.count()).where(_lacks_heart_rate_source(after))) or 0


def list_ids_without_heart_rate_source_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities that reference a retained file and have no heart-rate source, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    activity = activity_models.Activity
    stmt = select(activity.id).where(_lacks_heart_rate_source(after)).order_by(activity.id).limit(limit)
    return list(db.scalars(stmt))


def _lock_served_by_file(activity_id: uuid.UUID, file_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Lock an activity with its legs and return those its retained file serves, so none takes another file meanwhile.

    Args:
        activity_id: The activity whose file was read.
        file_id: The file row that was read.
        db: Database session.

    Returns:
        The activity and its legs without a file of their own; empty when the activity references another file since.
    """
    activity = activity_models.Activity
    locked = db.execute(
        select(activity.id, activity.file_id)
        .where(or_(activity.id == activity_id, activity.parent_activity_id == activity_id))
        .order_by(*_LOCK_ORDER)
        .with_for_update()
    ).all()
    if not any(row.id == activity_id and row.file_id == file_id for row in locked):
        return []
    return [row.id for row in locked if row.id == activity_id or row.file_id is None]


def fill_heart_rate_source(
    activity_id: uuid.UUID, file_id: uuid.UUID, source: activity_constants.HeartRateSource, db: Session
) -> int:
    """Stage the heart-rate source a retained file names on the activities it serves that have none.

    Those are the activity that references the file and its legs without a file of their own; one without an average
    heart rate, or with a source already, is left as it is. A Core ``UPDATE`` of that one column: ``version`` stays,
    as the source is not the owner's to edit, and ``updated_at`` moves, so a syncing client refetches. The
    activities are locked first, so none takes another file between the check and the write.

    Args:
        activity_id: The activity whose file was read.
        file_id: The file row that was read; nothing is written when the activity references another since.
        source: The source the file names.
        db: Database session.

    Returns:
        How many activities took the source.
    """
    activity = activity_models.Activity
    served = _lock_served_by_file(activity_id, file_id, db)
    filled = core_database.rowcount(
        db,
        sa_update(activity)
        .where(
            activity.id.in_(served),
            activity.heart_rate_source.is_(None),
            activity.average_hr.is_not(None),
        )
        .values(heart_rate_source=source.stored),
    )
    db.flush()
    return filled


def _lacks_pool_swim() -> ColumnElement[bool]:
    """Match the lap swims that hold nothing of their pool lengths."""
    activity = activity_models.Activity
    return and_(
        activity.activity_type == activity_constants.ActivityType.LAP_SWIMMING.stored,
        activity.pool_length.is_(None),
        activity.length_count.is_(None),
        activity.swim_stroke.is_(None),
    )


def _has_unread_lap_swim(after: uuid.UUID | None) -> ColumnElement[bool]:
    """Match the activities after an id whose retained file is that of an unread lap swim, theirs or a leg's."""
    activity = activity_models.Activity
    swims_without_a_file = select(activity.parent_activity_id).where(
        _lacks_pool_swim(), activity.file_id.is_(None), activity.parent_activity_id.is_not(None)
    )
    matches = and_(activity.file_id.is_not(None), or_(_lacks_pool_swim(), activity.id.in_(swims_without_a_file)))
    return matches if after is None else and_(matches, activity.id > after)


def count_lap_swims_without_lengths_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities whose retained file is that of a lap swim, theirs or of a leg without one, not read yet.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return db.scalar(select(func.count(activity_models.Activity.id)).where(_has_unread_lap_swim(after))) or 0


def list_ids_of_lap_swims_without_lengths_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities :func:`count_lap_swims_without_lengths_after` counts, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    activity = activity_models.Activity
    stmt = select(activity.id).where(_has_unread_lap_swim(after)).order_by(activity.id).limit(limit)
    return list(db.scalars(stmt))


def fill_pool_swims(
    activity_id: uuid.UUID,
    file_id: uuid.UUID,
    swims: Mapping[uuid.UUID, activity_contracts.ActivityCore],
    db: Session,
) -> list[uuid.UUID]:
    """Stage the pool, length count and stroke a retained file records on the lap swims it serves that have none.

    Those are the activity that references the file and its legs without a file of their own. A Core ``UPDATE`` of these
    columns: ``version`` stays, as they are not the owner's to edit, and ``updated_at`` moves, so a syncing client
    refetches.

    Args:
        activity_id: The activity whose file was read.
        file_id: The file row that was read; nothing is written when the activity references another since.
        swims: What the file yields for each stored lap swim.
        db: Database session.

    Returns:
        The swims that took the values.
    """
    activity = activity_models.Activity
    filled = []
    for swim_id in _lock_served_by_file(activity_id, file_id, db):
        if swim_id not in swims:
            continue
        derived = activity_serializers.to_derived_values(swims[swim_id])
        values = {field: derived[field] for field in activity_constants.POOL_SWIM_FIELDS}
        if core_database.rowcount(
            db, sa_update(activity).where(activity.id == swim_id, _lacks_pool_swim()).values(**values)
        ):
            filled.append(swim_id)
    db.flush()
    return filled


def _has_workout_file(after: uuid.UUID | None) -> ColumnElement[bool]:
    """Match the activities after an id whose retained file is that of a workout, their own or of a leg without one."""
    activity = activity_models.Activity
    leg = aliased(activity_models.Activity)
    workout = activity_constants.ActivityType.WORKOUT.stored
    has_workout_leg = exists().where(
        leg.parent_activity_id == activity.id, leg.activity_type == workout, leg.file_id.is_(None)
    )
    matches = and_(activity.file_id.is_not(None), or_(activity.activity_type == workout, has_workout_leg))
    return matches if after is None else and_(matches, activity.id > after)


def count_workout_files_after(after: uuid.UUID | None, db: Session) -> int:
    """Count the activities whose retained file is that of a workout, their own or of a leg without a file of its own.

    Args:
        after: Count the activities after this id; ``None`` from the first.
        db: Database session.

    Returns:
        How many there are.
    """
    return db.scalar(select(func.count(activity_models.Activity.id)).where(_has_workout_file(after))) or 0


def list_ids_with_workout_file_after(after: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the activities :func:`count_workout_files_after` counts, in id order after a position.

    Args:
        after: List the activities after this id; ``None`` from the first.
        limit: Maximum number of ids to return.
        db: Database session.

    Returns:
        Up to ``limit`` ids.
    """
    activity = activity_models.Activity
    stmt = select(activity.id).where(_has_workout_file(after)).order_by(activity.id).limit(limit)
    return list(db.scalars(stmt))


def set_workout_type(activity_id: uuid.UUID, activity_type: activity_constants.ActivityType, db: Session) -> bool:
    """Stage the type of an activity stored as a workout; ``version`` moves, as the type is the owner's to edit.

    Args:
        activity_id: Target activity ID.
        activity_type: The type its file names.
        db: Database session.

    Returns:
        ``True`` when the activity was still a workout and took the type.
    """
    activity = activity_models.Activity
    updated = core_database.rowcount(
        db,
        sa_update(activity)
        .where(activity.id == activity_id, activity.activity_type == activity_constants.ActivityType.WORKOUT.stored)
        .values(activity_type=activity_type.stored, version=activity.version + 1),
    )
    db.flush()
    return updated > 0


def count_below_analysis_version(analysis_version: int, db: Session) -> int:
    """Count the activities whose analysis version is below the given one, legs included.

    Args:
        analysis_version: The analysis version an activity must be below to be counted.
        db: Database session.

    Returns:
        How many there are.
    """
    stmt = select(func.count()).where(activity_models.Activity.analysis_version < analysis_version)
    return db.scalar(stmt) or 0


def list_ids_below_analysis_version(analysis_version: int, limit: int, db: Session) -> list[uuid.UUID]:
    """Return the IDs of the activities whose analysis version is below the given one, legs after everything else.

    A multisport activity's reprocess writes it with its legs and only while every one of them is below the version,
    so no leg is listed while an activity that is not a leg is left: the multisport activity is visited first.

    Args:
        analysis_version: The analysis version an activity must be below to be listed.
        limit: Maximum number of IDs to return.
        db: Database session.

    Returns:
        Up to ``limit`` IDs: those of activities that are not legs, smallest first, then those of legs, smallest first.
    """
    ids: list[uuid.UUID] = []
    for is_leg in (False, True):
        if len(ids) >= limit:
            break
        stmt = (
            select(activity_models.Activity.id)
            .where(
                activity_models.Activity.analysis_version < analysis_version,
                activity_models.Activity.parent_activity_id.is_not(None)
                if is_leg
                else activity_models.Activity.parent_activity_id.is_(None),
            )
            .order_by(activity_models.Activity.id)
            .limit(limit - len(ids))
        )
        ids.extend(db.execute(stmt).scalars().all())
    return ids


def stamp_analysis_version(
    activity_id: uuid.UUID, analysis_version: int, file_id: uuid.UUID | None, db: Session
) -> None:
    """Stage the analysis version on an activity whose values were not recomputed.

    A Core ``UPDATE`` that leaves ``version`` alone, and ``updated_at`` too: nothing the client shows changed, so
    a syncing client has nothing to refetch. An activity already at the version or above it is left as it is, and so
    is one that references another file than the one the caller saw, which has yet to be visited with it.

    Args:
        activity_id: Target activity ID.
        analysis_version: The version to stamp.
        file_id: The retained file row the activity referenced when visited, ``None`` for none.
        db: Database session.
    """
    db.execute(
        sa_update(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            activity_models.Activity.analysis_version < analysis_version,
            activity_models.Activity.file_id.is_not_distinct_from(file_id),
        )
        .values(analysis_version=analysis_version, updated_at=activity_models.Activity.updated_at)
    )
    db.flush()


def reset_analysis_version(activity_id: uuid.UUID, db: Session) -> None:
    """Stage an activity as not analysed yet, so the reprocess visits it; ``version`` and ``updated_at`` stay.

    Args:
        activity_id: Target activity ID.
        db: Database session.
    """
    db.execute(
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id)
        .values(analysis_version=0, updated_at=activity_models.Activity.updated_at)
    )
    db.flush()


def update_activity_location(
    activity_id: uuid.UUID,
    city: str | None,
    town: str | None,
    country: str | None,
    db: Session,
) -> bool:
    """Stage a reverse-geocoded location on an activity that has none yet.

    Written by the geocoding subscriber / backfill once the location for a GPS
    activity has been resolved. The geocoder is a slow network call made after the
    activity was read, so the write is conditional on the location still being
    unset: a concurrent replica's lookup or a user's edit is never overwritten.

    Args:
        activity_id: Target activity ID.
        city: Resolved city, or None.
        town: Resolved town, or None.
        country: Resolved country, or None.
        db: Database session.

    Returns:
        True when the location was written, False when the activity was not found
        or already has a location.
    """
    matched = core_database.rowcount(
        db,
        sa_update(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            activity_models.Activity.city.is_(None),
            activity_models.Activity.town.is_(None),
            activity_models.Activity.country.is_(None),
        )
        .values(city=city, town=town, country=country),
    )
    db.flush()
    return matched == 1


def get_activities_missing_location(
    db: Session,
    *,
    due_at: datetime,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_EXTERNAL_IO_BATCH_SIZE,
) -> list[activity_contracts.ActivityLocationRef]:
    """Return references to activities whose location is unresolved, due a lookup and that have a start point.

    Rows where ``city``, ``town`` and ``country`` are all NULL, whose
    ``location_next_lookup_at`` is unset or not after ``due_at`` and that have a start point — candidates for
    the reverse-geocoding backfill. An activity without a start point has nothing to look up and is not a
    candidate. Ordered by id and paged via ``after_id``.

    Args:
        db: Database session.
        due_at: Only rows due at or before this instant are returned.
        after_id: Return only activities with ``id`` greater than this; ``None`` starts at the first row.
        limit: Maximum number of candidate rows to return.

    Returns:
        Location references (id and start point) ordered by id.
    """
    stmt = select(
        activity_models.Activity.id, activity_models.Activity.start_latitude, activity_models.Activity.start_longitude
    ).where(
        activity_models.Activity.start_latitude.is_not(None),
        activity_models.Activity.start_longitude.is_not(None),
        activity_models.Activity.city.is_(None),
        activity_models.Activity.town.is_(None),
        activity_models.Activity.country.is_(None),
        or_(
            activity_models.Activity.location_next_lookup_at.is_(None),
            activity_models.Activity.location_next_lookup_at <= due_at,
        ),
    )
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    stmt = stmt.order_by(activity_models.Activity.id).limit(limit)
    return [
        activity_contracts.ActivityLocationRef(id=row.id, latitude=row.start_latitude, longitude=row.start_longitude)
        for row in db.execute(stmt)
    ]


def get_activity_start_point(activity_id: uuid.UUID, db: Session) -> tuple[float, float] | None:
    """Return where an activity starts.

    Args:
        activity_id: Target activity ID.
        db: Database session.

    Returns:
        The ``(latitude, longitude)`` start point, or ``None`` when the activity has none or does not exist.
    """
    row = db.execute(
        select(activity_models.Activity.start_latitude, activity_models.Activity.start_longitude).where(
            activity_models.Activity.id == activity_id
        )
    ).one_or_none()
    if row is None or row.start_latitude is None or row.start_longitude is None:
        return None
    return row.start_latitude, row.start_longitude


def defer_location_lookups(activity_ids: Sequence[uuid.UUID], retry_at: datetime, db: Session) -> None:
    """Stage the next lookup time for activities whose location did not resolve.

    Args:
        activity_ids: Activities to defer.
        retry_at: Earliest time the backfill may look them up again.
        db: Database session.
    """
    if not activity_ids:
        return
    db.execute(
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id.in_(activity_ids))
        .values(location_next_lookup_at=retry_at)
    )
    db.flush()


def clear_all_activity_thumbnail_keys(db: Session) -> None:
    """Stage ``map_thumbnail_path`` = NULL on every activity.

    Args:
        db: Database session.
    """
    # The deferral goes too: clearing keys is a request to render everything now,
    # and a changed tile server is the usual cure for the failures it recorded.
    db.execute(sa_update(activity_models.Activity).values(map_thumbnail_path=None, thumbnail_next_attempt_at=None))


def get_activity_thumbnail_key(activity_id: uuid.UUID, db: Session) -> str | None:
    """Return the stored thumbnail key of one activity.

    Args:
        activity_id: Target activity ID.
        db: Database session.

    Returns:
        The ``map_thumbnail_path``, or ``None`` when the activity has none or does not exist.
    """
    return db.scalar(
        select(activity_models.Activity.map_thumbnail_path).where(activity_models.Activity.id == activity_id)
    )


def get_activities_with_thumbnail(
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityThumbnailRef]:
    """Return references to activities that have a map thumbnail.

    Ordered by id and paged via ``after_id`` so the thumbnail reconciliation pass
    walks the table in bounded batches instead of materialising every row.

    Args:
        db: Database session.
        after_id: Return only activities with ``id`` greater than this; ``None`` starts at the first row.
        limit: Maximum number of rows to return.

    Returns:
        Thumbnail references (id + stored key) for rows with
        ``map_thumbnail_path`` set.
    """
    stmt = select(activity_models.Activity.id, activity_models.Activity.map_thumbnail_path).where(
        activity_models.Activity.map_thumbnail_path.isnot(None),
    )
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    stmt = stmt.order_by(activity_models.Activity.id).limit(limit)
    return [
        activity_contracts.ActivityThumbnailRef(id=row.id, map_thumbnail_path=row.map_thumbnail_path)
        for row in db.execute(stmt)
    ]


def count_activities_with_thumbnail_after(after_id: uuid.UUID | None, db: Session) -> int:
    """Count the activities that have a map thumbnail, after a position in id order.

    Args:
        after_id: Count only activities with ``id`` greater than this; ``None`` counts from the first row.
        db: Database session.

    Returns:
        The number of such activities.
    """
    stmt = select(func.count()).where(activity_models.Activity.map_thumbnail_path.isnot(None))
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    return db.scalar(stmt) or 0


def get_activity_thumbnail_keys(db: Session) -> list[tuple[uuid.UUID, str]]:
    """Return the id and stored thumbnail key of every activity that has one.

    Args:
        db: Database session.

    Returns:
        ``(activity id, map_thumbnail_path)`` pairs.
    """
    stmt = select(activity_models.Activity.id, activity_models.Activity.map_thumbnail_path).where(
        activity_models.Activity.map_thumbnail_path.isnot(None)
    )
    return [(row.id, row.map_thumbnail_path) for row in db.execute(stmt)]


def replace_activity_thumbnail_keys(changes: Sequence[tuple[uuid.UUID, str, str]], db: Session) -> None:
    """Stage new thumbnail keys, each only where the activity still holds the key it was read with.

    A Core ``UPDATE`` that leaves ``version`` alone, like :func:`set_activity_thumbnail_key`; the caller commits.

    Args:
        changes: ``(activity id, current key, new key)`` triples.
        db: Database session.
    """
    for activity_id, old_key, new_key in changes:
        db.execute(
            sa_update(activity_models.Activity)
            .where(
                activity_models.Activity.id == activity_id,
                activity_models.Activity.map_thumbnail_path == old_key,
            )
            .values(map_thumbnail_path=new_key)
        )
    db.flush()


def get_activities_without_thumbnail(
    db: Session,
    *,
    due_at: datetime,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityThumbnailRef]:
    """Return references to activities that have a route, no map thumbnail, and are due an attempt.

    An activity without a start point has no positioned sample, so it has no route to draw and is never a candidate.
    Ordered by id and paged via ``after_id``. The caller advances the cursor
    rather than re-reading from zero: a batch whose thumbnails all fail to render
    still has to be stepped over, or the pass loops on it forever.

    Args:
        db: Database session.
        due_at: Only rows not deferred past this instant are returned.
        after_id: Return only activities with ``id`` greater than this; ``None`` starts at the first row.
        limit: Maximum number of rows to return.

    Returns:
        Thumbnail references (id, with a null key) for rows with
        ``map_thumbnail_path`` set to NULL.
    """
    stmt = select(activity_models.Activity.id, activity_models.Activity.map_thumbnail_path).where(
        activity_models.Activity.map_thumbnail_path.is_(None),
        activity_models.Activity.start_latitude.is_not(None),
        or_(
            activity_models.Activity.thumbnail_next_attempt_at.is_(None),
            activity_models.Activity.thumbnail_next_attempt_at <= due_at,
        ),
    )
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    stmt = stmt.order_by(activity_models.Activity.id).limit(limit)
    return [
        activity_contracts.ActivityThumbnailRef(id=row.id, map_thumbnail_path=row.map_thumbnail_path)
        for row in db.execute(stmt)
    ]


def defer_thumbnail_attempts(activity_ids: Sequence[uuid.UUID], retry_at: datetime, db: Session) -> None:
    """Stage the next attempt time for activities that did not get a thumbnail.

    Args:
        activity_ids: Activities to defer.
        retry_at: Earliest time the backfill may try them again.
        db: Database session.
    """
    if not activity_ids:
        return
    db.execute(
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id.in_(activity_ids))
        .values(thumbnail_next_attempt_at=retry_at)
    )
    db.flush()


def edit_activity(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    activity_attributes: activity_schema.ActivityEdit | activity_schema.ActivityRead,
    db: Session,
    *,
    if_match: str,
    derived_values: Mapping[str, object] | None = None,
) -> activity_schema.ActivityRead:
    """Stage partial updates to a user's activity.

    Args:
        user_id: Owner user ID.
        activity_id: ID of the activity to update (from the request path).
        activity_attributes: Pydantic model carrying the fields to update;
            only the fields explicitly set are applied.
        db: Database session.
        if_match: The ``If-Match`` precondition. Checked against the very
            row this function edits, so the version it compares is the version the
            flush's ``version_id_col`` guard then holds the write to.
        derived_values: Column values the service derived from the edit, such as an end time; they are written with
            the edit's own and win over them.

    Returns:
        The updated activity as a serialized schema.

    Raises:
        NotFoundError: When the activity is missing.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: When the edit sets the privacy of a leg, which follows its multisport parent, or the
            type, gear or threshold use of a multisport activity, which are the legs' to carry.
    """
    stmt = select(activity_models.Activity).where(
        activity_models.Activity.user_id == user_id,
        activity_models.Activity.id == activity_id,
    )
    db_activity = db.execute(stmt).scalar_one_or_none()
    if db_activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    core_etag.require_if_match(if_match, db_activity.version, "activity")

    values = {**activity_serializers.to_update_values(activity_attributes), **(derived_values or {})}
    if db_activity.parent_activity_id is not None and activity_constants.PRIVACY_FIELDS.intersection(values):
        raise core_exceptions.ConflictError("The privacy of a leg is set on its multisport activity")
    if db_activity.activity_type == activity_constants.ActivityType.MULTISPORT.stored and {
        "activity_type",
        "gear_ids",
    }.intersection(values):
        raise core_exceptions.ConflictError("The type and gear of a multisport activity are those of its legs")
    if (
        db_activity.activity_type == activity_constants.ActivityType.MULTISPORT.stored
        and "excluded_from_thresholds" in values
    ):
        raise core_exceptions.ConflictError("A multisport activity is left out of the thresholds on its legs")

    for key, value in values.items():
        setattr(db_activity, key, value)

    # The version bump lives in the ORM's UPDATE, so flush before reading it
    # back — the caller serializes this row into its response and would
    # otherwise hand out a stale ETag.
    db.flush()
    db.refresh(db_activity)
    return activity_serializers.to_read_schema(db_activity)


def edit_legs_privacy(
    user_id: uuid.UUID,
    parent_activity_id: uuid.UUID,
    activity_attributes: activity_schema.ActivityEdit,
    db: Session,
) -> list[tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]]:
    """Stage the privacy fields of an edit on every leg of a multisport activity, in the edit's transaction.

    A leg whose fields already hold the values is not written, so its version stays.

    Args:
        user_id: Owner user ID.
        parent_activity_id: The multisport activity whose legs follow it.
        activity_attributes: The edit of the multisport activity; only its privacy fields are applied.
        db: Database session.

    Returns:
        The ``(before, after)`` of each leg the edit changed, in id order.
    """
    return write_legs_privacy(user_id, parent_activity_id, _privacy_values(activity_attributes), db)


def write_legs_privacy(
    user_id: uuid.UUID,
    parent_activity_id: uuid.UUID,
    values: Mapping[str, object],
    db: Session,
) -> list[tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]]:
    """Stage privacy column values on every leg of a multisport activity, in the caller's transaction.

    A leg whose fields already hold the values is not written, so its version stays.

    Args:
        user_id: Owner user ID.
        parent_activity_id: The multisport activity whose legs follow it.
        values: The privacy column values, as :func:`activity_serializers.to_update_values` gives them.
        db: Database session.

    Returns:
        The ``(before, after)`` of each leg the values changed, in id order.
    """
    legs = db.scalars(
        select(activity_models.Activity)
        .where(
            activity_models.Activity.user_id == user_id,
            activity_models.Activity.parent_activity_id == parent_activity_id,
        )
        .order_by(activity_models.Activity.id)
        .with_for_update()
    ).all()
    return [
        _write_leg(leg, values, db)
        for leg in legs
        if not all(getattr(leg, key) == value for key, value in values.items())
    ]


def lock_activities(user_id: uuid.UUID, activity_ids: Sequence[uuid.UUID], db: Session) -> None:
    """Row-lock some of a user's activities in :data:`_LOCK_ORDER` until the transaction ends.

    A writer that checks an activity's type or gear before it changes them locks the activity first, so a concurrent
    change of either is committed before the check reads it.

    Args:
        user_id: Owner user ID.
        activity_ids: The activities to lock; another user's are left alone.
        db: Database session.
    """
    _lock_user_activities(user_id, db, activity_ids)


def _lock_user_activities(user_id: uuid.UUID, db: Session, activity_ids: Sequence[uuid.UUID] | None = None) -> None:
    """Row-lock a user's activities in :data:`_LOCK_ORDER` before a multi-row ``UPDATE``.

    A multi-row ``UPDATE`` locks rows in scan order, so two overlapping bulk
    writes can each hold a row the other wants and deadlock. Taking every lock in
    the order every writer takes them first makes the later ``UPDATE``s wait their turn instead.

    Args:
        user_id: Owner user ID.
        db: Database session.
        activity_ids: Restrict the lock to these activities, or lock them all.
    """
    stmt = select(activity_models.Activity.id).where(activity_models.Activity.user_id == user_id)
    if activity_ids is not None:
        stmt = stmt.where(activity_models.Activity.id.in_(activity_ids))
    db.execute(stmt.order_by(*_LOCK_ORDER).with_for_update())


def edit_user_activities_visibility_batch(
    user_id: uuid.UUID, visibility: int, limit: int, db: Session
) -> list[uuid.UUID]:
    """Stage a visibility update for up to ``limit`` of a user's listed activities that do not have it yet.

    Only rows whose visibility differs are touched, so a repeated edit rewrites nothing and the batches of
    a run shrink to none. The rows are locked first, in :data:`_LOCK_ORDER` like every multi-row write here. A leg is
    not chosen by itself: the legs of each changed multisport activity follow it into the same batch.

    Args:
        user_id: Owner user ID.
        visibility: New visibility value (0, 1, 2).
        limit: The most listed activities to change; their legs come on top of it.
        db: Database session.

    Returns:
        The IDs of the updated activities and legs, so the caller can publish one event per row. Empty once
        every listed activity has the visibility.
    """
    parent_ids = list(
        db.scalars(
            select(activity_models.Activity.id)
            .where(
                activity_models.Activity.user_id == user_id,
                activity_query.is_top_level(),
                activity_models.Activity.visibility != visibility,
            )
            .order_by(activity_models.Activity.id)
            .limit(limit)
            .with_for_update()
        ).all()
    )
    if not parent_ids:
        return []
    leg_ids = list(
        db.scalars(
            select(activity_models.Activity.id)
            .where(
                activity_models.Activity.user_id == user_id,
                activity_models.Activity.parent_activity_id.in_(parent_ids),
                activity_models.Activity.visibility != visibility,
            )
            .order_by(activity_models.Activity.id)
            .with_for_update()
        ).all()
    )
    stmt = (
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.user_id == user_id, activity_models.Activity.id.in_([*parent_ids, *leg_ids]))
        # Core UPDATEs bypass the ORM version bump, so an ETag would survive a
        # change it should have invalidated.
        .values(visibility=visibility, version=activity_models.Activity.version + 1)
        .returning(activity_models.Activity.id)
    )
    return [row_id for (row_id,) in db.execute(stmt).all()]


def assign_gear(
    user_id: uuid.UUID,
    gear_assignments: Mapping[uuid.UUID, Sequence[uuid.UUID]],
    replaced_gear_ids: Mapping[uuid.UUID, Collection[uuid.UUID]],
    db: Session,
) -> list[uuid.UUID]:
    """Stage giving many of a user's activities gear, each gear in place of the gear it replaces.

    Each activity's ``version`` moves. Ownership is enforced in the ``WHERE`` clause, so another user's activities are
    silently ignored.

    Args:
        user_id: Owner user ID.
        gear_assignments: The gear each activity takes, at most one of each gear type, by activity id.
        replaced_gear_ids: For each assigned gear, the gear an activity that takes it no longer carries.
        db: Database session.

    Returns:
        The IDs of the activities given gear: a subset of the requested keys, since the ownership predicate drops
        another user's ids.
    """
    if not gear_assignments:
        return []
    _lock_user_activities(user_id, db, list(gear_assignments))
    updated_ids = list(
        db.scalars(
            sa_update(activity_models.Activity)
            .where(
                activity_models.Activity.user_id == user_id,
                activity_models.Activity.id.in_(list(gear_assignments)),
            )
            # Core UPDATEs bypass the ORM version bump, so an ETag would survive a
            # change it should have invalidated.
            .values(version=activity_models.Activity.version + 1)
            .returning(activity_models.Activity.id)
        ).all()
    )
    by_gear: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for activity_id in updated_ids:
        for gear_id in gear_assignments[activity_id]:
            by_gear[gear_id].append(activity_id)
    for gear_id, activity_ids in by_gear.items():
        replaced = set(replaced_gear_ids.get(gear_id, ())) - {gear_id}
        if replaced:
            db.execute(
                sa_delete(activity_models.ActivityGear).where(
                    activity_models.ActivityGear.activity_id.in_(activity_ids),
                    activity_models.ActivityGear.gear_id.in_(replaced),
                )
            )
        db.execute(
            postgresql.insert(activity_models.ActivityGear)
            .values([{"activity_id": activity_id, "gear_id": gear_id} for activity_id in activity_ids])
            .on_conflict_do_nothing()
        )
    return updated_ids


def clear_gear_from_activities(gear_id: uuid.UUID, user_id: uuid.UUID, limit: int, db: Session) -> list[uuid.UUID]:
    """Stage unassigning a gear from up to ``limit`` of a user's activities that carry it.

    The rows are locked first, in :data:`_LOCK_ORDER` like every multi-row write here, so a batch never deadlocks with
    another writer.

    Args:
        gear_id: Gear ID to unassign.
        user_id: Owner user ID.
        limit: The most activities to change.
        db: Database session.

    Returns:
        The IDs of the updated activities, so the caller can publish one event per row. Empty once no activity
        carries the gear.
    """
    ids = list(
        db.scalars(
            select(activity_models.Activity.id)
            .where(activity_models.Activity.user_id == user_id, _uses_gear(gear_id))
            .order_by(*_LOCK_ORDER)
            .limit(limit)
            .with_for_update()
        ).all()
    )
    if not ids:
        return []
    db.execute(
        sa_delete(activity_models.ActivityGear).where(
            activity_models.ActivityGear.gear_id == gear_id, activity_models.ActivityGear.activity_id.in_(ids)
        )
    )
    stmt = (
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.user_id == user_id, activity_models.Activity.id.in_(ids))
        # Core UPDATEs bypass the ORM version bump, so an ETag would survive a
        # change it should have invalidated.
        .values(version=activity_models.Activity.version + 1)
        .returning(activity_models.Activity.id)
    )
    return sorted(row_id for (row_id,) in db.execute(stmt).all())


def _legs_of(
    parent_ids: Sequence[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[activity_contracts.DeletedActivity]:
    """Lock and list the legs of some multisport activities, in id order, with the retained file each references.

    Args:
        parent_ids: The multisport activities.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        Their legs, each with the file row it references (``None`` for a leg that has none).
    """
    rows = db.execute(
        select(activity_models.Activity.id, activity_models.Activity.file_id)
        .where(
            activity_models.Activity.user_id == user_id,
            activity_models.Activity.parent_activity_id.in_(parent_ids),
        )
        .order_by(activity_models.Activity.id)
        .with_for_update()
    ).all()
    return [activity_contracts.DeletedActivity(row.id, row.file_id) for row in rows]


def _record_deletions(deleted: Sequence[activity_contracts.DeletedActivity], user_id: uuid.UUID, db: Session) -> None:
    """Stage a tombstone for each deleted activity, naming the retained file it referenced.

    The file lets the reconciliation of the retained files find a file whose ``activity.deleted`` cleanup never ran.

    Args:
        deleted: The activities the delete removed, legs included.
        user_id: Owner user ID.
        db: Database session; the caller commits.
    """
    core_sync.record_deletions(
        db,
        activity_models.ActivityDeletion,
        user_id,
        [item.id for item in deleted],
        record_columns={item.id: {"file_id": item.file_id} for item in deleted},
    )


def delete_activity(
    activity_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str
) -> list[activity_contracts.DeletedActivity]:
    """Stage the deletion of an activity owned by ``user_id``, with the legs it has.

    Ownership is part of the ``WHERE`` clause rather than a precondition the
    caller is trusted to have checked: an activity the owner does not match is
    not found, so a caller that forgets to pre-fetch the activity cannot turn
    this into an IDOR (OWASP A01). The 404 is deliberately indistinguishable
    from "no such activity" so it does not disclose the existence of another
    user's activity.

    Args:
        activity_id: Activity ID.
        user_id: ID of the user that must own the activity.
        db: Database session.
        if_match: The ``If-Match`` precondition, checked against the very row
            that is deleted; the flush's ``version_id_col`` guard then holds the
            ``DELETE`` to that version.

    Returns:
        The activity first, then the legs the database deletes with a multisport activity, so the caller can publish
        one event per row.

    Raises:
        NotFoundError: When the activity is missing or not owned by ``user_id``.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
        ConflictError: When the activity is a leg, which goes with its multisport parent.
    """
    # Locked, so the file the delete names is the one the row still references when a recompute races it.
    stmt = (
        select(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            activity_models.Activity.user_id == user_id,
        )
        .with_for_update()
    )
    db_activity = db.execute(stmt).scalar_one_or_none()
    if db_activity is None:
        raise core_exceptions.NotFoundError(f"Activity with id {activity_id} not found")
    core_etag.require_if_match(if_match, db_activity.version, "activity")
    if db_activity.parent_activity_id is not None:
        raise core_exceptions.ConflictError("A leg is deleted with its multisport activity")
    deleted = [
        activity_contracts.DeletedActivity(activity_id, db_activity.file_id),
        *_legs_of([activity_id], user_id, db),
    ]
    db.delete(db_activity)
    _record_deletions(deleted, user_id, db)
    db.flush()
    return deleted


def delete_all_strava_activities_for_user(
    user_id: uuid.UUID, db: Session, *, limit: int
) -> list[activity_contracts.DeletedActivity]:
    """Stage the deletion of up to ``limit`` Strava-synced activities owned by a user.

    An activity is Strava-synced while it has a Strava source and no other. An activity a device file also recorded
    stays: when the last batch of Strava-synced activities is deleted (fewer than ``limit`` come back), the Strava
    sources that remain, those of such activities, are deleted too.

    A caller that must remove them all calls this until fewer than ``limit`` come back,
    committing between calls, so no transaction holds every row at once.

    Args:
        user_id: Owner user ID.
        db: Database session.
        limit: The most activities to delete in this call.

    Returns:
        The deleted activities, so the caller can publish the cleanup events that reclaim each activity's thumbnail
        and stored source file.
    """
    batch_ids = list(
        db.scalars(
            select(activity_models.Activity.id)
            .where(
                activity_models.Activity.user_id == user_id,
                activity_query.is_live_strava_data(),
                # A multisport activity goes with its legs, whose events this batch would not publish.
                activity_query.is_leaf(),
            )
            .order_by(*_LOCK_ORDER)
            .limit(limit)
            .with_for_update()
        ).all()
    )
    deleted_rows: Sequence[Row[uuid.UUID, uuid.UUID | None]] = []
    if batch_ids:
        deleted_rows = db.execute(
            sa_delete(activity_models.Activity)
            .where(activity_models.Activity.id.in_(batch_ids))
            .returning(activity_models.Activity.id, activity_models.Activity.file_id)
        ).all()
    deleted = [activity_contracts.DeletedActivity(row.id, row.file_id) for row in deleted_rows]
    _record_deletions(deleted, user_id, db)
    if len(batch_ids) < limit:
        # Every activity that was only Strava's is gone, so what is left belongs to activities with another source.
        activity_source_crud.delete_strava_sources_for_user(user_id, db)
    return deleted


def delete_activities_batch_for_user(
    user_id: uuid.UUID, limit: int, db: Session
) -> list[activity_contracts.DeletedActivity]:
    """Stage the deletion of up to ``limit`` of a user's listed activities, with the legs of the multisport ones.

    Used by account deletion, which repeats it, one transaction per batch, until nothing is left. The
    database FK cascade from ``users`` would remove the rows but tell nobody, leaving each activity's
    thumbnail and stored source file behind — deleting them explicitly here yields the IDs needed to
    publish the cleanup events, so account deletion erases the user's stored artifacts too. The rows
    are locked in :data:`_LOCK_ORDER` first, so two overlapping bulk writes wait their turn instead of deadlocking.
    The locked ids are read before the delete: inside the DELETE, a plan that runs the locking lookup again
    per row skips the rows the statement already deleted and hands out more than ``limit``.

    The database cascade removes a multisport activity's legs with it, so their ids are read first and returned
    with the rest: every deleted row gets its tombstone and its event.

    Args:
        user_id: Owner user ID.
        limit: The most listed activities to delete; the legs of the multisport ones come on top of it.
        db: Database session.

    Returns:
        The deleted activities and legs; empty once the user has none.
    """
    return _delete_top_level(
        select(activity_models.Activity.id).order_by(activity_models.Activity.id).limit(limit), user_id, db
    )


def delete_activities(
    activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[activity_contracts.DeletedActivity]:
    """Stage the deletion of some of a user's listed activities, with the legs of the multisport ones.

    An id that is another user's, a leg's or gone is left out.

    Args:
        activity_ids: The activities to delete.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The deleted activities and legs.
    """
    return _delete_top_level(
        select(activity_models.Activity.id)
        .where(activity_models.Activity.id.in_(activity_ids))
        .order_by(activity_models.Activity.id),
        user_id,
        db,
    )


def _delete_top_level(
    chosen: Select[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[activity_contracts.DeletedActivity]:
    """Stage the deletion of the listed activities a statement chooses, with their legs and a tombstone for each.

    Args:
        chosen: Selects the ids to delete, in id order; it is narrowed to the user's listed activities and locked.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The deleted activities, then the legs the database deletes with them.
    """
    top_level_ids = list(
        db.scalars(
            chosen.where(activity_models.Activity.user_id == user_id, activity_query.is_top_level()).with_for_update()
        ).all()
    )
    if not top_level_ids:
        return []
    legs = _legs_of(top_level_ids, user_id, db)
    deleted = db.execute(
        sa_delete(activity_models.Activity)
        .where(activity_models.Activity.id.in_(top_level_ids))
        .returning(activity_models.Activity.id, activity_models.Activity.file_id)
    ).all()
    removed = [
        *(activity_contracts.DeletedActivity(row.id, row.file_id) for row in deleted),
        *legs,
    ]
    _record_deletions(removed, user_id, db)
    return removed


def touch_activity(activity_id: uuid.UUID, db: Session) -> None:
    """Stamp an activity's ``updated_at`` without bumping its ``version``.

    For a change to what the owner reads that is not an edit of the activity, such as its media.

    Args:
        activity_id: Target activity ID.
        db: Database session; the caller commits.
    """
    db.execute(
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id)
        .values(updated_at=func.now())
    )
    db.flush()


def list_escaped_texts(
    db: Session, *, after_id: uuid.UUID | None, limit: int
) -> list[tuple[uuid.UUID, str | None, str | None]]:
    """List the activities whose description or private notes hold an escaped character, in id order.

    Args:
        db: Database session.
        after_id: Return only the activities after this id; None from the first.
        limit: The most activities to return.

    Returns:
        The id, description and private notes of each.
    """
    escaped = "&(amp|gt|lt|nbsp);"
    stmt = (
        select(
            activity_models.Activity.id, activity_models.Activity.description, activity_models.Activity.private_notes
        )
        .where(
            or_(
                activity_models.Activity.description.regexp_match(escaped),
                activity_models.Activity.private_notes.regexp_match(escaped),
            )
        )
        .order_by(activity_models.Activity.id)
        .limit(limit)
    )
    if after_id is not None:
        stmt = stmt.where(activity_models.Activity.id > after_id)
    return [(activity_id, description, notes) for activity_id, description, notes in db.execute(stmt)]


def rewrite_text(activity_id: uuid.UUID, texts: Mapping[str, tuple[str, str]], db: Session) -> bool:
    """Replace texts of an activity, each one only if it is still as it was read.

    Args:
        activity_id: The activity.
        texts: The text as it was read and the text to store, by column name.
        db: Database session; the caller commits.

    Returns:
        Whether a text was replaced.
    """
    columns = {name: getattr(activity_models.Activity, name) for name in texts}
    replaced = db.scalar(
        sa_update(activity_models.Activity)
        .where(
            activity_models.Activity.id == activity_id,
            or_(*(columns[name] == stored for name, (stored, _) in texts.items())),
        )
        .values(
            {name: case((columns[name] == stored, text), else_=columns[name]) for name, (stored, text) in texts.items()}
            | {"version": activity_models.Activity.version + 1, "updated_at": func.now()}
        )
        .returning(activity_models.Activity.id)
    )
    return replaced is not None


def get_changed_activities(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[activity_schema.ActivityRead]:
    """Read a user's activities changed after a position, oldest change first.

    Args:
        user_id: The owner.
        after: Return activities strictly after this ``(updated_at, id)``; None from the first.
        until: Return only activities changed before this instant.
        limit: The most activities to return.
        db: Database session.

    Returns:
        The activities, in ``(updated_at, id)`` order.
    """
    rows = core_sync.changed_rows(
        db,
        activity_models.Activity,
        activity_models.Activity.user_id,
        activity_models.Activity.id,
        user_id,
        after,
        until,
        limit,
    )
    return [activity_serializers.to_read_schema(row) for row in rows]


def get_activity_deletions(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[core_sync.Deletion]:
    """Read a user's activity tombstones after a position, oldest deletion first.

    Args:
        user_id: The owner.
        after: Return tombstones strictly after this ``(deleted_at, id)``; None from the first.
        until: Return only deletions before this instant.
        limit: The most tombstones to return.
        db: Database session.

    Returns:
        The deletions, in ``(deleted_at, id)`` order.
    """
    rows = core_sync.deleted_rows(db, activity_models.ActivityDeletion, user_id, after, until, limit)
    return [
        core_sync.Deletion(
            type=activity_constants.SYNC_TYPE,
            record_id=row.record_id,
            deleted_at=row.deleted_at,
            position=(row.deleted_at, row.id),
        )
        for row in rows
    ]


def list_deleted_file_ids(
    since: datetime, after: core_sync.Position | None, limit: int, db: Session
) -> list[tuple[core_sync.Position, uuid.UUID]]:
    """Read the retained files the activities deleted since an instant referenced, tombstone by tombstone.

    Args:
        since: Return the tombstones of deletions at or after this instant.
        after: Return tombstones strictly after this ``(deleted_at, id)``; None from the first.
        limit: The most tombstones to return.
        db: Database session.

    Returns:
        Each tombstone's ``(deleted_at, id)`` and file, in that order; a file two deleted activities shared comes
        once for each.
    """
    model = activity_models.ActivityDeletion
    stmt = select(model.deleted_at, model.id, model.file_id).where(
        model.file_id.is_not(None), model.deleted_at >= since
    )
    if after is not None:
        stmt = stmt.where(tuple_(model.deleted_at, model.id) > after)
    rows = db.execute(stmt.order_by(model.deleted_at, model.id).limit(limit))
    return [((row.deleted_at, row.id), row.file_id) for row in rows if row.file_id is not None]


def prune_activity_deletions(before: datetime, db: Session) -> int:
    """Stage the removal of the activity tombstones older than an instant.

    Args:
        before: Tombstones of deletions before this instant are removed.
        db: Database session; the caller commits.

    Returns:
        How many were removed.
    """
    return core_sync.prune_tombstones(db, activity_models.ActivityDeletion, before)


def list_calorie_inputs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    activity_ids: Collection[uuid.UUID] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[activity_contracts.CaloriesInputs]:
    """Return one id-ordered page of a user's activities whose calories are not recorded, multisport ones excepted.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.
        activity_ids: Return only these activities.
        start_date: Return only activities that started on or after this local date.
        end_date: Return only activities that started before this local date.

    Returns:
        What estimating each activity's calories reads of it.
    """
    activity = activity_models.Activity
    stmt = select(
        activity.id,
        activity.activity_type,
        func.date(activity_query.local_start_time_expression()),
        activity.total_timer_time,
        activity.average_power,
        activity.average_hr,
        activity.calories,
        activity.calories_method,
    ).where(
        activity.user_id == user_id,
        activity_query.is_leaf(),
        activity.calories_method.is_distinct_from(activity_constants.CaloriesMethod.RECORDED.stored),
        *activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=True),
    )
    if after_id is not None:
        stmt = stmt.where(activity.id > after_id)
    if activity_ids is not None:
        stmt = stmt.where(activity.id.in_(activity_ids))
    return [
        activity_contracts.CaloriesInputs(
            id=row[0],
            activity_type=activity_constants.ActivityType.from_stored(row[1]),
            local_date=row[2],
            active_seconds=float(row[3]) if row[3] is not None else None,
            average_power=row[4],
            average_hr=row[5],
            calories=row[6],
            calories_method=activity_constants.CaloriesMethod.from_stored(row[7]) if row[7] is not None else None,
        )
        for row in db.execute(stmt.order_by(activity.id).limit(limit))
    ]


def list_training_load_inputs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    activity_ids: Collection[uuid.UUID] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    exclude_hidden: bool = False,
) -> list[activity_contracts.TrainingLoadInputs]:
    """Return one id-ordered page of a user's activities with what their training load reads, multisport ones excepted.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.
        activity_ids: Return only these activities.
        start_date: Return only activities that started on or after this local date.
        end_date: Return only activities that started on or before this local date.
        exclude_hidden: When True, activities hidden from everyone are left out.

    Returns:
        What each activity's training load reads of it.
    """
    activity = activity_models.Activity
    stmt = select(
        activity.id,
        activity.activity_type,
        func.date(activity_query.local_start_time_expression()),
        activity.total_timer_time,
        activity.distance,
        activity.normalized_power,
        activity.average_hr,
        activity.workout_rpe,
    ).where(
        activity.user_id == user_id,
        activity_query.is_leaf(),
        *activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=False),
    )
    if after_id is not None:
        stmt = stmt.where(activity.id > after_id)
    if activity_ids is not None:
        stmt = stmt.where(activity.id.in_(activity_ids))
    if exclude_hidden:
        stmt = stmt.where(activity.is_hidden.is_(False))
    return [
        activity_contracts.TrainingLoadInputs(
            id=row[0],
            activity_type=activity_constants.ActivityType.from_stored(row[1]),
            local_date=row[2],
            active_seconds=float(row[3]) if row[3] is not None else None,
            distance=row[4],
            normalized_power=row[5],
            average_hr=row[6],
            workout_rpe=row[7],
        )
        for row in db.execute(stmt.order_by(activity.id).limit(limit))
    ]


def list_day_refs(
    user_id: uuid.UUID,
    db: Session,
    *,
    after_id: uuid.UUID | None = None,
    limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
) -> list[activity_contracts.ActivityDayRef]:
    """Return one id-ordered page of a user's activities with the day each started on, multisport ones excepted.

    An activity hidden from everyone, or that its owner leaves out of the detected thresholds, is left out.

    Args:
        user_id: The owner.
        db: Database session.
        after_id: Return only activities with an id greater than this.
        limit: Maximum number of rows to return.

    Returns:
        Each activity's id, type, local start date and heart-rate source, and whether it is a leg.
    """
    activity = activity_models.Activity
    stmt = select(
        activity.id,
        activity.activity_type,
        func.date(activity_query.local_start_time_expression()),
        activity.heart_rate_source,
        activity.parent_activity_id.is_not(None),
    ).where(
        activity.user_id == user_id,
        activity.is_hidden.is_(False),
        activity.excluded_from_thresholds.is_(False),
        activity_query.is_leaf(),
    )
    if after_id is not None:
        stmt = stmt.where(activity.id > after_id)
    return [
        activity_contracts.ActivityDayRef(
            id=row[0],
            activity_type=activity_constants.ActivityType.from_stored(row[1]),
            local_date=row[2],
            heart_rate_source=None if row[3] is None else activity_constants.HeartRateSource.from_stored(row[3]),
            is_leg=row[4],
        )
        for row in db.execute(stmt.order_by(activity.id).limit(limit))
    ]


def write_calories(
    user_id: uuid.UUID,
    values: Mapping[uuid.UUID, tuple[int | None, activity_constants.CaloriesMethod | None]],
    db: Session,
) -> None:
    """Stage the calories of a user's activities and the method that gave them, in the caller's transaction.

    Recorded calories are never replaced, also when a better source recorded them since they were read. ``version``
    does not change, as calories are not the owner's to edit, and ``updated_at`` moves, so a syncing client refetches.

    Args:
        user_id: The owner.
        values: The calories and their method of each activity, ``(None, None)`` for none.
        db: Database session.
    """
    if not values:
        return
    activity = activity_models.Activity
    _lock_user_activities(user_id, db, sorted(values))
    for activity_id, (calories, method) in sorted(values.items()):
        db.execute(
            sa_update(activity)
            .where(
                activity.id == activity_id,
                activity.user_id == user_id,
                activity.calories_method.is_distinct_from(activity_constants.CaloriesMethod.RECORDED.stored),
            )
            .values(calories=calories, calories_method=method.stored if method is not None else None)
        )
    db.flush()


def add_up_multisport_calories(
    user_id: uuid.UUID, db: Session, *, parent_ids: Collection[uuid.UUID] | None = None
) -> None:
    """Stage on a user's multisport activities the sum of their legs' calories, in the caller's transaction.

    The method is the least direct of the legs': a sum with an estimated leg is an estimate. An activity whose
    calories already are the sum is not written; one that is keeps its ``version`` and its ``updated_at`` moves.

    Args:
        user_id: The owner.
        db: Database session.
        parent_ids: Add up only these multisport activities, or every one the user has.
    """
    activity = activity_models.Activity
    stmt = select(activity.id).where(
        activity.user_id == user_id, activity.activity_type == activity_constants.ActivityType.MULTISPORT.stored
    )
    if parent_ids is not None:
        stmt = stmt.where(activity.id.in_(parent_ids))
    ids = list(db.scalars(stmt))
    if not ids:
        return
    _lock_user_activities(user_id, db, ids)
    leg = aliased(activity_models.Activity)
    legs_calories = select(func.sum(leg.calories)).where(leg.parent_activity_id == activity.id).scalar_subquery()
    legs_method = select(func.max(leg.calories_method)).where(leg.parent_activity_id == activity.id).scalar_subquery()
    db.execute(
        sa_update(activity)
        .where(
            activity.id.in_(ids),
            tuple_(activity.calories, activity.calories_method).is_distinct_from(tuple_(legs_calories, legs_method)),
        )
        .values(calories=legs_calories, calories_method=legs_method)
    )
    db.flush()


def list_owners_and_starts(
    activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, tuple[uuid.UUID, datetime]]:
    """Return who owns several activities and when each started, a leg by the start of its multisport activity.

    Args:
        activity_ids: The activities.
        db: Database session.

    Returns:
        The owner's id and the stored start by activity id; one that does not exist is absent.
    """
    parent = aliased(activity_models.Activity)
    rows = db.execute(
        select(
            activity_models.Activity.id,
            activity_models.Activity.user_id,
            func.coalesce(parent.start_time, activity_models.Activity.start_time),
        )
        .outerjoin(parent, activity_models.Activity.parent_activity_id == parent.id)
        .where(activity_models.Activity.id.in_(activity_ids))
    )
    return {activity_id: (user_id, start) for activity_id, user_id, start in rows}


def get_owner_and_earliest_start_in_file(activity_id: uuid.UUID, db: Session) -> tuple[uuid.UUID, datetime] | None:
    """Return who owns an activity's original file and when the first activity it holds started.

    Args:
        activity_id: An activity that refers to the file.
        db: Database session.

    Returns:
        The owner's id and the earliest stored start, or ``None`` when the activity refers to no file.
    """
    of_activity = select(activity_models.Activity.file_id).where(activity_models.Activity.id == activity_id)
    # Every activity of a file belongs to the file's one owner.
    row = db.execute(
        select(activity_models.Activity.user_id, func.min(activity_models.Activity.start_time))
        .where(activity_models.Activity.file_id == of_activity.scalar_subquery())
        .group_by(activity_models.Activity.user_id)
    ).one_or_none()
    return None if row is None else (row[0], row[1])


def select_activity_ids_of_user(user_id: uuid.UUID) -> Select[uuid.UUID]:
    """Return a query for the ids of a user's activities.

    Args:
        user_id: The owner.

    Returns:
        A select of activity ids, for a caller to use in an ``IN``.
    """
    return select(activity_models.Activity.id).where(activity_models.Activity.user_id == user_id)


def list_user_activity_ids(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """Return the ids of all of a user's activities, newest first, the legs of multisport activities included.

    Args:
        user_id: The owner.
        db: Database session.

    Returns:
        The activity ids.
    """
    stmt = select_activity_ids_of_user(user_id).order_by(
        activity_models.Activity.start_time.desc(), activity_models.Activity.id.desc()
    )
    return list(db.scalars(stmt))


def get_user_activities_by_ids(
    user_id: uuid.UUID, activity_ids: Sequence[uuid.UUID], db: Session
) -> list[activity_schema.ActivityRead]:
    """Return some of a user's own activities as their owner reads them.

    Args:
        user_id: The owner.
        activity_ids: The activities to read.
        db: Database session.

    Returns:
        The activities in the order of ``activity_ids``; one that does not exist or is not the user's is absent.
    """
    activity = activity_models.Activity
    rows = db.scalars(select(activity).where(activity.user_id == user_id, activity.id.in_(activity_ids))).all()
    by_id = {row.id: row for row in rows}
    return activity_serializers.serialize_and_mask(
        [by_id[activity_id] for activity_id in activity_ids if activity_id in by_id], requester_user_id=user_id
    )


def list_activity_owner_ids(
    db: Session, *, after_id: uuid.UUID | None = None, limit: int = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
) -> list[uuid.UUID]:
    """Return one id-ordered page of the users who have activities.

    Args:
        db: Database session.
        after_id: Return only users with an id greater than this.
        limit: Maximum number of ids to return.

    Returns:
        The users' ids.
    """
    owner = activity_models.Activity.user_id
    stmt = select(owner).where(owner.is_not(None)).distinct()
    if after_id is not None:
        stmt = stmt.where(owner > after_id)
    return [user_id for user_id in db.scalars(stmt.order_by(owner).limit(limit)) if user_id is not None]


def get_track_refs_after(
    user_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
    db: Session,
) -> list[activity_contracts.ActivityTrackRef]:
    """Return one keyset slice of the user's activities that may carry a track on the global map, newest first.

    Lists the activities a reader lists: a multisport activity, with its legs, which hold its samples, and no leg on
    its own. Leaves out the virtual activities and legs, whose positions describe a platform's synthetic route rather
    than where the athlete was. The owner reads their own map, so the activities they hide from everyone else are
    listed. Whether an activity has a GPS track at all is for the streams module to answer.

    Ordered by ``(start_time DESC, id DESC)``: the id breaks the tie between activities that start at the same
    instant, which would otherwise straddle a slice boundary and be skipped or repeated.

    Args:
        user_id: The owning user id.
        after: The ``(start_time, id)`` position to resume strictly after, or ``None`` for the first slice.
        limit: Maximum number of references to return.
        db: Database session.

    Returns:
        The references, newest first, with their name, distance, moving time, start and end instants, local dates and
        legs.
    """
    activity = activity_models.Activity
    stmt = select(
        activity.id,
        activity.activity_type,
        activity.name,
        activity.distance,
        activity.total_timer_time,
        activity.start_time,
        activity.end_time,
        func.date(activity_query.local_time_expression(activity.start_time)).label("start_date"),
        func.date(activity_query.local_time_expression(activity.end_time)).label("end_date"),
    ).where(
        activity.user_id == user_id,
        activity_query.is_top_level(),
        activity.activity_type.not_in(activity_constants.VIRTUAL_ACTIVITY_TYPES),
    )
    if after is not None:
        last_start_time, last_id = after
        stmt = stmt.where(tuple_(activity.start_time, activity.id) < tuple_(literal(last_start_time), literal(last_id)))
    stmt = stmt.order_by(activity.start_time.desc(), activity.id.desc()).limit(limit)
    rows = db.execute(stmt).all()
    legs = _track_legs_by_parent(user_id, [row.id for row in rows], db)
    return [
        activity_contracts.ActivityTrackRef(
            id=row.id,
            activity_type=row.activity_type,
            name=row.name,
            distance=row.distance,
            total_timer_time=float(row.total_timer_time),
            start_time=core_timezone.to_utc_aware(row.start_time),
            end_time=core_timezone.to_utc_aware(row.end_time),
            start_date=row.start_date,
            end_date=row.end_date,
            legs=legs.get(row.id, ()),
        )
        for row in rows
    ]


def _track_legs_by_parent(
    user_id: uuid.UUID, parent_ids: Sequence[uuid.UUID], db: Session
) -> dict[uuid.UUID, tuple[activity_contracts.ActivityTrackLeg, ...]]:
    """Return the legs that may carry a track of the multisport activities among some of a user's activities.

    Args:
        user_id: The owning user id.
        parent_ids: The activities to look the legs of up.
        db: Database session.

    Returns:
        The legs by multisport activity, earliest start first, virtual legs left out; an activity without legs is
        absent.
    """
    if not parent_ids:
        return {}
    activity = activity_models.Activity
    stmt = (
        select(activity.parent_activity_id, activity.id, activity.activity_type)
        .where(
            activity.user_id == user_id,
            activity.parent_activity_id.in_(parent_ids),
            activity.activity_type.not_in(activity_constants.VIRTUAL_ACTIVITY_TYPES),
        )
        .order_by(activity.start_time, activity.id)
    )
    legs: dict[uuid.UUID, list[activity_contracts.ActivityTrackLeg]] = {}
    for parent_id, leg_id, activity_type in db.execute(stmt).all():
        if parent_id is not None:
            legs.setdefault(parent_id, []).append(activity_contracts.ActivityTrackLeg(leg_id, activity_type))
    return {parent_id: tuple(found) for parent_id, found in legs.items()}


def _id_array(ids: Collection[uuid.UUID]) -> ColumnElement[Sequence[uuid.UUID]]:
    """Bind ids as one array, as an import can name more activities than a statement takes parameters."""
    return literal(list(ids), postgresql.ARRAY(Uuid()))


def list_imported_activities(
    activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> list[activity_contracts.ImportedActivity]:
    """List what the review of a bulk import needs to know of some of a user's activities.

    Args:
        activity_ids: The activities; one that is another user's or gone is left out.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The activities found, in no particular order.
    """
    activity = activity_models.Activity
    source = activity_models.ActivitySource
    member = aliased(activity)
    in_group = or_(member.id == activity.id, member.parent_activity_id == activity.id)
    has_other_source = exists(
        select(source.id)
        .join(member, member.id == source.activity_id)
        .where(in_group, source.channel.is_distinct_from(activity_constants.SOURCE_CHANNEL_BULK_IMPORT))
    )
    changed = exists(select(member.id).where(in_group, member.version > 1))
    rows = db.execute(
        select(
            activity.id,
            activity.name,
            activity.activity_type,
            activity.start_time,
            activity.parent_activity_id.is_not(None),
            has_other_source,
            changed,
        ).where(activity.id == any_(_id_array(activity_ids)), activity.user_id == user_id)
    ).all()
    return [
        activity_contracts.ImportedActivity(
            activity_id,
            name,
            activity_constants.ActivityType.from_stored(activity_type),
            start_time,
            is_leg,
            other_source,
            was_changed,
        )
        for activity_id, name, activity_type, start_time, is_leg, other_source, was_changed in rows
    ]


def list_gear_used_outside(
    gear_ids: Collection[uuid.UUID], activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session
) -> set[uuid.UUID]:
    """Return which gear is carried by an activity other than the given ones and their legs.

    Args:
        gear_ids: The gear to look for.
        activity_ids: The activities that do not count, however many.
        user_id: Owner user ID.
        db: Database session.

    Returns:
        The gear another activity of the user carries.
    """
    activity = activity_models.Activity
    link = activity_models.ActivityGear
    listed = func.coalesce(activity.parent_activity_id, activity.id)
    stmt = (
        select(link.gear_id)
        .join(activity, activity.id == link.activity_id)
        .where(link.gear_id.in_(gear_ids), activity.user_id == user_id, listed != all_(_id_array(activity_ids)))
        .distinct()
    )
    return set(db.scalars(stmt))
