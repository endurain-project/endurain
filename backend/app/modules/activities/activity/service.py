"""Application-layer orchestration for reading activities.

Thin sync routes delegate their read/stats/feed orchestration here: timeframe
math, owner-vs-requester scoping, aggregate stats, and the following-feed access
guard. Functions return schemas / DTOs / primitives and never expose ORM
instances. Access-control failures raise the transport-agnostic domain errors in
:mod:`core.exceptions`, which the API boundary renders — this layer states *what*
went wrong, never which HTTP status to send, so it stays usable from the durable
job worker and unit-testable without FastAPI.

Also the surface the module's **sibling sub-packages** read the activity row
through (see *Derived-artifact maintenance* at the end of the file). The derived
subsystems — thumbnails, geocoding, media — ask it, so the activities table has
one owner.
"""

import calendar
import dataclasses
import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.calendar as core_calendar
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import core.partial_update as core_partial_update
import core.sync as core_sync
import core.timezone as core_timezone
import modules.activities.activity.child_access_service as activity_child_access_service
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.event_publishers as activity_event_publishers
import modules.activities.activity.ingestion_service as activity_ingestion_service
import modules.activities.activity.privacy_service as activity_privacy_service
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.serializers as activity_serializers
import modules.activities.activity.source_crud as activity_source_crud
import modules.activities.activity.stats as activity_stats
import modules.activities.computation as activities_computation
import modules.activities.contributor_registry as activities_contributor_registry
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.schema as gears_schema
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)


def _followees_of(requester_user_id: uuid.UUID | None, db: Session) -> list[uuid.UUID]:
    """Resolve whose followers-only activities the requester may see.

    The cross-domain half of the visibility rule, answered here so the queries
    below receive a plain list of ids. Persistence asking the followers module a
    question mid-``SELECT`` is a service decision in the wrong layer.

    Args:
        requester_user_id: The authenticated caller, or ``None`` when anonymous.
        db: Database session.

    Returns:
        The requester's accepted-followee user ids whose accounts are visible, empty when anonymous.
    """
    if requester_user_id is None:
        return []
    return activity_child_access_service.list_visible_followee_ids(requester_user_id, db)


def sum_activities_in_timeframe(
    user_id: uuid.UUID,
    start: datetime,
    end: datetime,
    requester_user_id: uuid.UUID,
    db: Session,
) -> list[activity_contracts.ActivityTypeTotals]:
    """Add up a user's activities in ``[start, end]`` per activity type, scoped to the requester.

    The owner is counted with all of their activities but those hidden from everyone; any other requester with only
    the ones visible to them (the query applies the visibility filter).

    Args:
        user_id: The owner of the activities.
        start: Inclusive start of the window (timezone-aware UTC).
        end: Inclusive end of the window (timezone-aware UTC).
        requester_user_id: The authenticated user making the request.
        db: Database session.

    Returns:
        One total per activity type with a matching activity; empty when there are none.
    """
    is_owner = user_id == requester_user_id
    logger.debug(
        "Adding up activities in timeframe",
        extra=core_logger.context(
            user_id=user_id,
            requester_user_id=requester_user_id,
            is_owner=is_owner,
            window_start=str(start),
            window_end=str(end),
        ),
    )
    if is_owner:
        return activity_crud.sum_user_activities_per_timeframe_by_type(user_id, start, end, db, user_is_owner=True)
    return activity_crud.sum_user_activities_per_timeframe_by_type(
        user_id,
        start,
        end,
        db,
        user_is_owner=False,
        followee_ids=_followees_of(requester_user_id, db),
    )


def _anchor_date(anchor: date | None, requester_user_id: uuid.UUID, db: Session) -> datetime:
    """Return the midnight-aligned day the week/month window is built around.

    ``anchor`` is the *caller's* local calendar date, sent by the client because
    the request itself carries no timezone. When it is omitted we fall back to
    today in the requester's own configured zone, which is the same frame of
    reference the client would have sent. Falling back to the server's UTC date
    instead put "this week" and "this month" one period off around their
    boundaries: a day behind for up to 13 hours at UTC+13, a day ahead for up to
    11 at UTC-11.

    Args:
        anchor: The caller's local date, or ``None`` to resolve it server-side.
        requester_user_id: The authenticated user, whose timezone defines
            "today" when ``anchor`` is omitted.
        db: Database session.

    Returns:
        A midnight-aligned UTC datetime for the anchor day.
    """
    if anchor is None:
        anchor = users_integration.local_today(requester_user_id, db)
    return datetime.combine(anchor, time.min, tzinfo=UTC)


def _week_bounds(
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    week_number: int = 0,
    anchor: date | None = None,
) -> tuple[datetime, datetime]:
    """Return the (start, end) of the week ``week_number`` weeks ago (0 = current).

    Both bounds are midnight-aligned so the window is a real calendar week
    based on the requester's configured first day, not a rolling span anchored
    on *now*.

    Args:
        requester_user_id: The authenticated caller.
        db: Database session.
        week_number: How many weeks back from the current one (0 = current).
        anchor: Reference day, or None for the requester's today.

    Returns:
        The start and end of the week.
    """
    requester = users_integration.get_user(requester_user_id, db)
    if requester is None:
        raise core_exceptions.NotFoundError("User not found")
    if anchor is None:
        anchor = core_timezone.today_in(users_integration.timezone_or_default(requester.timezone))
    today = datetime.combine(anchor, time.min, tzinfo=UTC)
    start_of_week = core_calendar.get_week_start(today, requester.first_day_of_week) - timedelta(weeks=week_number)
    return start_of_week, start_of_week + timedelta(days=6)


def _month_bounds(
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> tuple[datetime, datetime]:
    """Return the (start, end) of the calendar month containing the anchor day.

    Midnight-aligned for the same reason as :func:`_week_bounds`: a bound that
    kept the current time of day would exclude activities recorded on the 1st
    before "now".

    Args:
        requester_user_id: The authenticated caller.
        db: Database session.
        anchor: Reference day, or None for the requester's today.

    Returns:
        The start and end of the month.
    """
    today = _anchor_date(anchor, requester_user_id, db)
    start_of_month = today.replace(day=1)
    end_of_month = start_of_month.replace(day=calendar.monthrange(today.year, today.month)[1])
    return start_of_month, end_of_month


def week_stats(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> activity_schema.ActivityStatsRead:
    """Aggregate per-sport stats for a user's current-week activities.

    Args:
        user_id: ID of the user.
        requester_user_id: The authenticated caller.
        db: Database session.
        anchor: Reference day, or None for the requester's today.

    Returns:
        The aggregated stats.
    """
    start, end = _week_bounds(requester_user_id, db, week_number=0, anchor=anchor)
    return activity_stats.calculate_activity_stats(
        sum_activities_in_timeframe(user_id, start, end, requester_user_id, db)
    )


def month_stats(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> activity_schema.ActivityStatsRead:
    """Aggregate per-sport stats for a user's current-month activities.

    Args:
        user_id: ID of the user.
        requester_user_id: The authenticated caller.
        db: Database session.
        anchor: Reference day, or None for the requester's today.

    Returns:
        The aggregated stats.
    """
    start, end = _month_bounds(requester_user_id, db, anchor=anchor)
    return activity_stats.calculate_activity_stats(
        sum_activities_in_timeframe(user_id, start, end, requester_user_id, db)
    )


def require_visible_owner(user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Refuse another user's activities when that user is inactive or awaits approval.

    Args:
        user_id: The owner whose activities are requested.
        requester_user_id: The authenticated caller; their own activities are always readable.
        db: Database session.

    Raises:
        NotFoundError: If the owner does not exist, is inactive or awaits approval, so the caller
            cannot tell the three apart.
    """
    if user_id != requester_user_id:
        users_integration.get_public_profile(user_id, db)


def period_stats(
    user_id: uuid.UUID,
    period: activity_constants.StatsPeriod,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> activity_schema.ActivityStatsRead:
    """Aggregate per-sport stats for a user's ``week`` or ``month`` (default week).

    Args:
        user_id: The user whose stats to aggregate.
        period: The period to aggregate.
        requester_user_id: The authenticated user making the request.
        db: Database session.
        anchor: The caller's local calendar date, used to decide which week or
            month is "current". Falls back to today in the requester's timezone.

    Returns:
        The aggregated stats.

    Raises:
        NotFoundError: If another user owns the stats and is inactive or awaits approval.
    """
    require_visible_owner(user_id, requester_user_id, db)
    logger.debug(
        "Aggregating period stats",
        extra=core_logger.context(user_id=user_id, period=period, requester_user_id=requester_user_id, anchor=anchor),
    )
    if period == activity_constants.StatsPeriod.MONTH:
        return month_stats(user_id, requester_user_id, db, anchor=anchor)
    return week_stats(user_id, requester_user_id, db, anchor=anchor)


def user_profile_summary(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    anchor: date | None = None,
) -> activity_contracts.UserProfileActivitySummary:
    """Return the visible activity aggregates displayed on a user's profile.

    Args:
        user_id: The profile owner's user ID.
        requester_user_id: The authenticated caller.
        db: Database session.
        anchor: The caller's local calendar date, or None to resolve it server-side.

    Returns:
        The profile's current-week and current-month stats and visible activity count.
    """
    if anchor is None:
        anchor = users_integration.local_today(requester_user_id, db)
    month_start, month_end = _month_bounds(requester_user_id, db, anchor=anchor)
    followee_ids = None if user_id == requester_user_id else _followees_of(requester_user_id, db)
    month_activity_count = activity_crud.count_user_activities(
        user_id=user_id,
        db=db,
        start_date=month_start.date(),
        end_date=month_end.date(),
        user_is_owner=user_id == requester_user_id,
        followee_ids=followee_ids,
        # As the stats beside it: a hidden activity counts for nobody.
        exclude_hidden=True,
    )
    return activity_contracts.UserProfileActivitySummary(
        week_stats=week_stats(user_id, requester_user_id, db, anchor=anchor),
        month_stats=month_stats(user_id, requester_user_id, db, anchor=anchor),
        month_activity_count=month_activity_count,
    )


def count_weekly_activity(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    first_weekday_index: int,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
) -> list[activity_contracts.ActiveWeek]:
    """Count the activities of each week of a user and the days they were active, as far as the requester may see.

    Args:
        user_id: The activities' owner.
        requester_user_id: The authenticated caller; another user counts only the activities they may see.
        db: Database session.
        first_weekday_index: The day weeks start on, Monday being zero and Sunday six.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.

    Returns:
        One entry per week with at least one activity that counts, oldest first.
    """
    is_owner = user_id == requester_user_id
    return activity_crud.count_activity_per_local_week(
        user_id,
        db,
        first_weekday_index=first_weekday_index,
        activity_types=activity_types,
        started_by=started_by,
        user_is_owner=is_owner,
        followee_ids=None if is_owner else _followees_of(requester_user_id, db),
    )


def list_active_days(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    start_date: date,
    end_date: date,
    activity_types: Sequence[activity_constants.ActivityType],
    started_by: datetime,
) -> list[activity_contracts.ActiveDay]:
    """Return the days of a range a user was active on, as far as the requester may see.

    Args:
        user_id: The activities' owner.
        requester_user_id: The authenticated caller; another user counts only the activities they may see.
        db: Database session.
        start_date: The first day.
        end_date: The last day.
        activity_types: The activity types that count; every type when empty.
        started_by: The latest start that counts.

    Returns:
        One entry per day with at least one activity that counts, oldest first.
    """
    is_owner = user_id == requester_user_id
    return activity_crud.list_active_days(
        user_id,
        db,
        start_date=start_date,
        end_date=end_date,
        activity_types=activity_types,
        started_by=started_by,
        user_is_owner=is_owner,
        followee_ids=None if is_owner else _followees_of(requester_user_id, db),
    )


def count_user_activities(
    user_id: uuid.UUID,
    db: Session,
    *,
    activity_types: Sequence[activity_constants.ActivityType] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    name_search: str | None = None,
) -> int:
    """Count a user's own activities matching the given filters.

    Args:
        user_id: ID of the user.
        db: Database session.
        activity_types: Activity types to filter by, any of them matching, or None.
        start_date: Earliest activity date to include, or None.
        end_date: Latest activity date to include, or None.
        name_search: Case-insensitive name fragment to filter by, or None.

    Returns:
        The number of matching activities.
    """
    return activity_crud.count_user_activities(
        user_id=user_id,
        db=db,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        user_is_owner=True,
    )


def _for_client(activities: list[activity_schema.ActivityRead], db: Session) -> list[activity_schema.ActivityRead]:
    """Put each activity in the frame a client reads it in.

    Two things a stored row holds differently from how it is served:

    - The thumbnail URL is a signed capability, so it is minted only for activities a client receives, after
      visibility masking has cleared the key of a hidden map. It is resolved through the registry because the
      thumbnail package derives its work from the activity row and so may not be imported from here.
    - A trimmed activity's start moves to the first sample its window keeps, since a trim shortens the recording and
      the activity it names starts later than the file's session does. The row keeps the instant the recording began:
      the stored samples are offsets from it, and a retained file or a provider's record is matched on it. The served
      stream offsets count from the first kept sample too, so the pair a client reads stays honest: ``start_time``
      plus a served offset is when the sample was recorded. The row's ``end_time`` was written from the kept samples,
      so it needs no shift.

    Args:
        activities: Masked activities about to be returned to a client, in the frame their rows store.
        db: Database session.

    Returns:
        The activities, with ``map_thumbnail_url`` set where there is a key and their start moved.
    """
    retained = activities_contributor_registry.retained_start_offsets([activity.id for activity in activities], db)
    served = [
        activity_serializers.as_served(activity, first_retained_offset_ms=retained.get(activity.id))
        for activity in activities
    ]
    for activity in served:
        # ``updated_at`` stamps the render the key names: the thumbnail write bumps it (an ``onupdate``) without
        # touching ``version``, so it moves exactly when the route under the key is re-rendered. Carried as the URL's
        # ``v`` cache-buster, a replaced render changes the URL and the browser fetches the new bytes instead of
        # reusing a cached response of the old one.
        activity.map_thumbnail_url = activities_contributor_registry.resolve_thumbnail_url(
            activity.map_thumbnail_path, activity.id, rendered_at=activity.updated_at
        )
    return served


def _to_summaries(activities: list[activity_schema.ActivityRead]) -> list[activity_schema.ActivitySummaryRead]:
    """Drop the fields only a full read carries from activities headed for a list response.

    Args:
        activities: Masked activities with their thumbnail URL and media already set.

    Returns:
        The same activities as list items.
    """
    return [
        activity_schema.ActivitySummaryRead.model_validate(activity, from_attributes=True) for activity in activities
    ]


def with_media(
    activities: list[activity_schema.ActivityRead],
    requester_user_id: uuid.UUID | None,
    db: Session,
) -> list[activity_schema.ActivityRead]:
    """Set the media of the activities, in one query for the page.

    The media package decides which photos the viewer may see and what of them, as its own endpoints do. Resolved
    through the registry because that package asks this one who may read an activity and so may not be imported
    from here.

    Args:
        activities: Masked activities the viewer may read, about to be returned to a client.
        requester_user_id: The authenticated caller, or ``None`` for an anonymous viewer.
        db: Database session.

    Returns:
        The same activities, with ``media`` set where they have photos and do not hide them from the viewer.
    """
    media = activities_contributor_registry.resolve_media(activities, requester_user_id, db)
    for activity in activities:
        activity.media = list(media.get(activity.id, ()))
    return activities


def _with_viewer_extras(
    activities: list[activity_schema.ActivityRead],
    requester_user_id: uuid.UUID,
    db: Session,
) -> list[activity_schema.ActivityRead]:
    """Set the likes and comments, records and completed goals of a response, in a constant number of queries.

    Resolved through the registry because the social, best efforts and goals packages ask this one which activities are
    readable and so may not be imported from here. A leg of a multisport activity takes no likes or comments, so it
    keeps a null ``social``.

    Args:
        activities: Masked activities about to be returned to a signed-in client.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The same activities, with ``social`` set on each one that is not a leg, ``records`` on each that took a
        place and ``completed_goals`` on each that completed one, once a resolver of each is installed.
    """
    summaries = activities_contributor_registry.resolve_social(
        [activity for activity in activities if activity.parent_activity_id is None], requester_user_id, db
    )
    records = activities_contributor_registry.resolve_records(activities, requester_user_id, db)
    completed_goals = activities_contributor_registry.resolve_completed_goals(activities, requester_user_id, db)
    for activity in activities:
        activity.social = summaries.get(activity.id)
        activity.records = records.get(activity.id, [])
        activity.completed_goals = completed_goals.get(activity.id, [])
    return activities


def list_changed_activities(
    user_id: uuid.UUID, after: core_sync.Position | None, until: datetime, limit: int, db: Session
) -> list[activity_schema.ActivityRead]:
    """List the owner's activities changed after a position, each as the owner's own list reads it.

    Args:
        user_id: The owner, who is also the reader, so nothing is masked.
        after: Return activities strictly after this ``(updated_at, id)``; None from the first.
        until: Return only activities changed before this instant.
        limit: The most activities to return.
        db: Database session.

    Returns:
        The activities in ``(updated_at, id)`` order, with their thumbnail URL and media set.
    """
    activities = activity_crud.get_changed_activities(user_id, after, until, limit, db)
    return with_media(_for_client(activities, db), user_id, db)


def list_user_activities_paginated(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
    activity_types: Sequence[activity_constants.ActivityType] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    name_search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    gear_id: uuid.UUID | None = None,
) -> list[activity_schema.ActivityRead]:
    """List a user's activities (filtered, paginated) scoped to the requester.

    The owner sees all of their activities; any other requester sees only the
    ones visible to them (the CRUD layer applies the mask from ``user_is_owner``
    plus the requester id).

    Args:
        user_id: ID of the user.
        requester_user_id: The authenticated caller.
        page_number: 1-based page number.
        num_records: Page size.
        db: Database session.
        activity_types: Activity types to filter by, any of them matching, or None.
        start_date: Earliest activity date to include, or None.
        end_date: Latest activity date to include, or None.
        name_search: Case-insensitive name fragment to filter by, or None.
        sort_by: Field to sort by, or None.
        sort_order: Sort direction, or None.
        gear_id: Gear to filter by, or None.

    Returns:
        The visible activities on this page, or None when none can be read.
    """
    activities = activity_crud.get_user_activities_with_pagination(
        user_id=user_id,
        db=db,
        page_number=page_number,
        num_records=num_records,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        sort_by=sort_by,
        sort_order=sort_order,
        gear_id=gear_id,
        user_is_owner=(user_id == requester_user_id),
        followee_ids=_followees_of(requester_user_id, db),
    )
    logger.debug(
        "Listed paginated user activities",
        extra=core_logger.context(
            user_id=user_id,
            requester_user_id=requester_user_id,
            page_number=page_number,
            page_size=num_records,
            returned=len(activities) if activities else 0,
        ),
    )
    return activities


# ---------------------------------------------------------------------------
# Paged reads
#
# Each of these resolves a page and its total together so the API can answer in
# one round trip, and the count cannot drift from the filters of the page.
# ---------------------------------------------------------------------------


def page_user_activities(
    user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
    activity_types: Sequence[activity_constants.ActivityType] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    name_search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    gear_id: uuid.UUID | None = None,
) -> activity_schema.ActivityPage:
    """Return one page of a user's activities together with the matching total.

    Args:
        user_id: The owner whose activities to list.
        requester_user_id: The authenticated caller, used to scope visibility.
        page_number: 1-based page number.
        num_records: Page size.
        db: Database session.
        activity_types: Optional activity types filter; an activity of any of them matches.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.
        name_search: Optional case-insensitive name search.
        sort_by: Optional sort field.
        sort_order: Optional sort direction.
        gear_id: Gear to filter by, or None.

    Returns:
        The page envelope. ``total`` carries the same filters and the same
        visibility scoping as ``items``.

    Raises:
        NotFoundError: If another user owns the activities and is inactive or awaits approval.
    """
    require_visible_owner(user_id, requester_user_id, db)
    items = list_user_activities_paginated(
        user_id,
        requester_user_id,
        db,
        page_number=page_number,
        num_records=num_records,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        sort_by=sort_by,
        sort_order=sort_order,
        gear_id=gear_id,
    )
    total = activity_crud.count_user_activities(
        user_id=user_id,
        db=db,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        name_search=name_search,
        gear_id=gear_id,
        user_is_owner=(user_id == requester_user_id),
        followee_ids=_followees_of(requester_user_id, db),
    )
    activities = _with_viewer_extras(with_media(_for_client(items, db), requester_user_id, db), requester_user_id, db)
    return activity_schema.ActivityPage.build(
        _to_summaries(activities),
        total,
        page_number,
        num_records,
    )


def scroll_feed(
    requester_user_id: uuid.UUID,
    cursor: str | None,
    num_records: int,
    db: Session,
    scope: activity_constants.FeedScope = activity_constants.FeedScope.FOLLOWING,
) -> activity_schema.ActivityFeedPage:
    """Return one keyset slice of the requester's following feed or of their own activities.

    Args:
        requester_user_id: The authenticated caller, whose feed is returned.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        db: Database session.
        scope: Whose activities the feed lists.

    Returns:
        The slice, the cursor for the next one and the public profile of each owner on the slice.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    # Over-fetch by one: the extra row proves another slice exists without a
    # second query, and is dropped before serialising.
    if scope is activity_constants.FeedScope.MINE:
        entries = activity_crud.get_own_feed_after(requester_user_id, after, num_records + 1, db)
    else:
        followee_ids = activity_child_access_service.list_visible_followee_ids(requester_user_id, db)
        entries = activity_crud.get_following_feed_after(followee_ids, after, num_records + 1, db)
    has_more = len(entries) > num_records
    page_entries = entries[:num_records]
    items = _to_summaries(
        _with_viewer_extras(
            with_media(_for_client([entry.activity for entry in page_entries], db), requester_user_id, db),
            requester_user_id,
            db,
        )
    )
    next_cursor = (
        core_pagination.encode_cursor(page_entries[-1].cursor_sort_value, page_entries[-1].cursor_id)
        if has_more and page_entries
        else None
    )
    logger.debug(
        "Built feed slice",
        extra=core_logger.context(
            requester_user_id=requester_user_id,
            scope=scope.value,
            returned=len(items),
            has_more=has_more,
        ),
    )
    owners = users_integration.list_public_profiles({item.user_id for item in items if item.user_id is not None}, db)
    return activity_schema.ActivityFeedPage(items=items, num_records=num_records, next_cursor=next_cursor, users=owners)


def select_heatmap_activity_ids(
    user_id: uuid.UUID,
    db: Session,
    *,
    scope: activity_constants.HeatmapScope,
    activity_types: Sequence[activity_constants.ActivityType] | None,
    start_date: date | None,
    end_date: date | None,
) -> Select[uuid.UUID]:
    """Return a query for the ids of the activities that count towards a user's heatmap.

    Args:
        user_id: The user the heatmap is for.
        db: Database session.
        scope: Whose activities count: the user's own, or also the ones of others whose map the user may see.
        activity_types: Optional activity types filter.
        start_date: Optional inclusive start date filter.
        end_date: Optional inclusive end date filter.

    Returns:
        A select of activity ids, for a caller to use in an ``IN``.
    """
    others = scope is activity_constants.HeatmapScope.VISIBLE
    return activity_crud.select_heatmap_activity_ids(
        user_id,
        activity_types=activity_types,
        start_date=start_date,
        end_date=end_date,
        visible_owner_ids=users_integration.select_publicly_visible_user_ids() if others else None,
        followee_ids=_followees_of(user_id, db) if others else None,
    )


# ---------------------------------------------------------------------------
# Single-activity reads and writes
# ---------------------------------------------------------------------------


def list_activity_types(user_id: uuid.UUID, db: Session) -> dict[activity_constants.ActivityType, str]:
    """Return the distinct activity types a user has recorded.

    Args:
        user_id: ID of the user.
        db: Database session.

    Returns:
        The distinct activity types a user has recorded, ordered by stored id.
    """
    return {
        activity_type: activity_type.label
        for activity_type in activity_crud.get_distinct_activity_types_for_user(user_id, db)
    }


def get_activity(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return an activity the requester owns or is permitted to see.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, visibility-masked for a non-owner.

    Raises:
        NotFoundError: When the activity does not exist, is not visible to the
            caller or its owner is inactive or awaiting approval — indistinguishable
            on purpose, so the endpoint cannot be used to enumerate activity ids.
    """
    activity = activity_crud.get_activity_by_id_from_user_id_or_has_visibility(
        activity_id, requester_user_id, db, followee_ids=_followees_of(requester_user_id, db)
    )
    if activity is None or not activity_child_access_service.is_owner_visible_to(
        activity.user_id, requester_user_id, db
    ):
        logger.debug(
            "Activity read resolved to nothing visible",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.NotFoundError(f"Activity {activity_id} not found")
    return _for_client([activity], db)[0]


def get_activity_with_social(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_schema.ActivityRead:
    """Return an activity the requester owns or is permitted to see, with its likes and comment summary and its records.

    Args:
        activity_id: The activity to read.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The activity, visibility-masked for a non-owner, with ``records`` set, and ``social`` unless it is a leg.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller.
    """
    return _with_viewer_extras([get_activity(activity_id, requester_user_id, db)], requester_user_id, db)[0]


def _require_public_activity(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return an activity that anonymous viewers may see, as stored.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity.

    Raises:
        NotFoundError: When public links are off or the activity does not exist, is not public
            or its owner is inactive or awaiting approval.
    """
    if not server_settings_integration.public_shareable_links_enabled(db):
        raise core_exceptions.NotFoundError("Activity not found")
    activity = activity_crud.get_activity_by_id_if_is_public(activity_id, db)
    if activity is None or not activity_child_access_service.is_owner_visible_to(activity.user_id, None, db):
        raise core_exceptions.NotFoundError("Activity not found")
    return activity


def get_public_activity(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return a publicly shared activity, still naming its owner for the checks of the code that answers for it.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity, masked for an anonymous viewer apart from its ``user_id``.

    Raises:
        NotFoundError: When the activity does not exist or is not public.
    """
    return _for_client([_require_public_activity(activity_id, db)], db)[0]


def get_shared_activity(activity_id: uuid.UUID, db: Session) -> activity_schema.ActivityRead:
    """Return a publicly shared activity as a viewer of its link sees it, without its owner's account id.

    Args:
        activity_id: The activity to read.
        db: Database session.

    Returns:
        The activity.

    Raises:
        NotFoundError: When the activity does not exist or is not public.
    """
    return activity_serializers.for_anonymous_viewer(get_public_activity(activity_id, db))


def list_legs_for_activity(
    activity: activity_schema.ActivityRead,
    requester_user_id: uuid.UUID | None,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_CHILD_NUM_RECORDS,
) -> activity_schema.ActivityPage:
    """Return one page of the legs of an activity the viewer may already see.

    Args:
        activity: The parent activity, as the viewer is allowed to see it.
        requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope: list rows masked as for the viewer, without a leg that is live Strava API data unless the
        viewer owns it, and without the owner's account id for an anonymous viewer; empty for an activity with no
        legs.
    """
    user_is_owner = requester_user_id is not None and requester_user_id == activity.user_id
    legs = _for_client(
        activity_crud.get_legs_page(
            activity.id,
            db,
            requester_user_id=requester_user_id,
            user_is_owner=user_is_owner,
            page_number=page_number,
            num_records=num_records,
        ),
        db,
    )
    if requester_user_id is not None:
        legs = with_media(legs, requester_user_id, db)
    else:
        legs = [activity_serializers.for_anonymous_viewer(leg) for leg in legs]
    return activity_schema.ActivityPage.build(
        _to_summaries(legs),
        activity_crud.count_legs(activity.id, db, user_is_owner=user_is_owner),
        page_number,
        num_records,
    )


def list_legs(
    activity_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
) -> activity_schema.ActivityPage:
    """Return one page of the legs of an activity the requester owns or is permitted to see.

    Args:
        activity_id: The parent activity.
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty for an activity with no legs.

    Raises:
        NotFoundError: When the activity does not exist or is not visible to the caller, indistinguishable on
            purpose so the endpoint cannot be used to probe which activities exist.
    """
    activity = activity_child_access_service.resolve_readable_parent(activity_id, requester_user_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return list_legs_for_activity(activity, requester_user_id, db, page_number=page_number, num_records=num_records)


def list_public_legs(
    activity_id: uuid.UUID,
    db: Session,
    *,
    page_number: int,
    num_records: int,
) -> activity_schema.ActivityPage:
    """Return one page of the legs of a publicly shared activity.

    Args:
        activity_id: The parent activity.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, empty for an activity with no legs.

    Raises:
        NotFoundError: When the activity does not exist or is not publicly shareable.
    """
    activity = activity_child_access_service.resolve_public_parent(activity_id, db)
    if activity is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return list_legs_for_activity(activity, None, db, page_number=page_number, num_records=num_records)


def _apply_privacy_to_legs(
    parent_id: uuid.UUID,
    user_id: uuid.UUID,
    activity_attributes: activity_schema.ActivityEdit,
    privacy_fields: list[str],
    db: Session,
) -> None:
    """Give every leg of a multisport activity the privacy its edit set, with an event and an audit row per leg.

    The legs are written in the edit's transaction. A leg that already held the values is left alone.

    Args:
        parent_id: ID of the edited multisport activity.
        user_id: ID of the owner.
        activity_attributes: The edit, of which only the privacy fields reach the legs.
        privacy_fields: The privacy fields the edit set.
        db: Database session.
    """
    for before, after in activity_crud.edit_legs_privacy(user_id, parent_id, activity_attributes, db):
        activity_privacy_service.stage_visibility_update(
            after.id,
            user_id,
            before,
            after,
            [field for field in privacy_fields if activity_privacy_service.is_visibility_field(field)],
            db,
        )
        activity_event_publishers.publish_activity_updated(
            after.id, user_id, db, changed_fields=privacy_fields, source="api:edit_activity"
        )


def _shared[T](values: Collection[T | None]) -> T | None:
    """Return the one value every item holds.

    Args:
        values: The values of the legs.

    Returns:
        The value all of them share, or ``None`` when they differ or none has one.
    """
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else None


def regroup_legs(
    parent: activity_contracts.ParsedActivity,
    leg_ids: Collection[uuid.UUID],
    db: Session,
    *,
    activity_id: uuid.UUID | None = None,
    file_id: uuid.UUID | None = None,
) -> activity_schema.ActivityRead | None:
    """Stage a multisport activity over activities that were stored on their own, as its legs.

    The parent takes the legs' common name, description and Garmin id when they share one, else the parsed parent's,
    and the strictest privacy of the legs; each leg adopts that privacy, and a leg whose privacy fields
    change gets an audit row. Names, notes, types and gear of the legs are kept; their likes and comments move to
    the parent. Publishes no event. The caller commits.

    Args:
        parent: The multisport activity as the file parsed, with the file's hash as its source.
        leg_ids: The activities that become its legs.
        db: Database session.
        activity_id: The ID the parent is stored under, or ``None`` to generate one.
        file_id: The retained source file row the parent references, or ``None``.

    Returns:
        The staged parent, or ``None`` when nothing was staged because a leg no longer exists or is no longer
        standalone, or an activity already holds the parent's source.
    """
    user_id = parent.activity.user_id
    legs = activity_crud.lock_standalone_activities(user_id, leg_ids, db)
    if len(legs) != len(set(leg_ids)):
        return None
    privacy = activity_privacy_service.most_private(legs)
    description = _shared([leg.description for leg in legs])
    activity = parent.activity.model_copy(
        update={
            **privacy.model_dump(exclude_unset=True),
            "name": _shared([leg.name for leg in legs]) or parent.activity.name,
            "description": description if description is not None else parent.activity.description,
            "garminconnect_activity_id": _shared([leg.garminconnect_activity_id for leg in legs]),
            "gear_ids": [],
        }
    )
    parent_source = activity_ingestion_service.parent_source(dataclasses.replace(parent, activity=activity))
    if (
        parent_source is not None
        and activity_source_crud.get_activity_id_by_source(user_id, parent_source, db) is not None
    ):
        return None
    created = activity_crud.create_activity(
        activity,
        db,
        source=parent_source,
        analysis_version=activities_computation.ANALYSIS_VERSION,
        activity_id=activity_id,
        file_id=file_id,
    )
    activity_privacy_service.adopt_legs(user_id, leg_ids, created.id, privacy, db)
    return created


def regroup_restored_legs(parent_id: uuid.UUID, leg_ids: Collection[uuid.UUID], db: Session) -> None:
    """Stage activities stored on their own as legs of a restored multisport activity.

    The parent and every leg take the strictest privacy of them all, so nothing becomes more visible than it was; the
    parent and each leg whose privacy fields change get an audit row, each adopted activity publishes
    ``activity.updated`` and its likes and comments move to the parent. One that is gone or no longer on its own is
    left alone. The caller commits.

    Args:
        parent_id: The restored multisport activity.
        leg_ids: The activities that become its legs.
        db: Database session.
    """
    parent = activity_crud.get_activity_by_id(parent_id, db)
    if parent is None or parent.user_id is None:
        return
    user_id = parent.user_id
    adopted = activity_crud.lock_standalone_activities(user_id, leg_ids, db)
    if not adopted:
        return
    restored = activity_crud.get_leg_ids_by_parent([parent_id], db).get(parent_id, [])
    legs = [leg for leg_id in restored if (leg := activity_crud.get_activity_by_id(leg_id, db)) is not None]
    privacy = activity_privacy_service.most_private([parent, *legs, *adopted])
    parent_after = activity_crud.edit_activity(user_id, parent_id, privacy, db, if_match="*")
    activity_privacy_service.stage_visibility_update(
        parent_id, user_id, parent, parent_after, sorted(activity_constants.PRIVACY_FIELDS), db
    )
    adopted_ids = {activity.id for activity in adopted}
    for before, after in activity_privacy_service.adopt_legs(
        user_id, [*restored, *adopted_ids], parent_id, privacy, db
    ):
        if after.id in adopted_ids:
            changed = core_partial_update.changed_field_names(before, after, activity_constants.PRIVACY_FIELDS)
            activity_event_publishers.publish_activity_updated(
                after.id,
                user_id,
                db,
                changed_fields=["parent_activity_id", *sorted(changed)],
                source="job:import_profile",
            )


def _publish_analysis_applied(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    extra_fields: Sequence[str],
    source: str,
    db: Session,
) -> None:
    """Stage ``activity.updated`` for an activity that took the values of an analysis.

    Args:
        activity_id: The activity.
        parsed: The activity as the analysis parsed it; its ``user_id`` is the owner's.
        extra_fields: The columns written besides the derived ones and ``analysis_version``; the athlete's ratings are
            never derived, so a write that fills them names them here.
        source: The event's origin label.
        db: Database session.
    """
    activity_event_publishers.publish_activity_updated(
        activity_id,
        parsed.user_id,
        db,
        changed_fields=[*activity_serializers.to_derived_values(parsed), "analysis_version", *extra_fields],
        source=source,
    )


def apply_recomputed_analysis(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    *,
    take_text: bool,
    db: Session,
) -> bool:
    """Stage the values a better source of the activity computed, and its start; the caller commits.

    Publishes ``activity.updated`` on commit, naming every column written: the derived ones, ``analysis_version``,
    ``start_time``, the athlete's ratings the source records, and the name, description and ``version`` when the
    activity takes the source's text.

    Args:
        activity_id: The activity.
        parsed: The activity as the better source parsed it; its ``user_id`` must be the owner's.
        analysis_version: The version of the analysis that computed the values.
        take_text: Whether the activity also takes the source's name and description, bumping ``version``.
        db: Database session.

    Returns:
        ``True`` when the owner's activity exists and was updated.
    """
    updated = activity_crud.update_recomputed_values(activity_id, parsed, analysis_version, take_text=take_text, db=db)
    if updated:
        _publish_analysis_applied(
            activity_id,
            parsed,
            [
                "start_time",
                *activity_serializers.to_athlete_rating_fills(parsed),
                *(("description", "name", "version") if take_text else ()),
            ],
            "ingest:recompute",
            db,
        )
    return updated


def apply_reprocessed_analysis(
    activity_id: uuid.UUID,
    parsed: activity_contracts.ActivityCore,
    analysis_version: int,
    expected_file_id: uuid.UUID | None,
    db: Session,
) -> bool:
    """Stage the values a fresh analysis of the activity's file computed, and stamp the analysis version.

    Only the derived columns are written: whatever the owner, a provider or geocoding owns stays as it is, and
    ``version`` does not change. Publishes ``activity.updated`` on commit, naming the derived columns and
    ``analysis_version``, so a subscriber that depends on the analysis settles again. The caller commits.

    Args:
        activity_id: ID of the activity.
        parsed: The activity as the analysis parsed it; its ``user_id`` must be the activity's owner.
        analysis_version: The version of the analysis that computed the values.
        expected_file_id: The file row the analysis read; the write is refused when the activity references another
            since, or is no longer below ``analysis_version``, which a better source recomputed it from.
        db: Database session.

    Returns:
        True when the owner's activity exists, still references that file, is below ``analysis_version`` and was
        updated, False otherwise.
    """
    updated = activity_crud.update_derived_values(activity_id, parsed, analysis_version, expected_file_id, db)
    if updated:
        _publish_analysis_applied(activity_id, parsed, [], "migration:reprocess", db)
    return updated


def correct_workout_types(
    user_id: uuid.UUID,
    types: Mapping[uuid.UUID, activity_constants.ActivityType],
    db: Session,
    *,
    source: str,
) -> list[uuid.UUID]:
    """Stage the types a file names on the activities stored as a workout for want of them.

    An activity that is no workout any more, because its owner edited it, keeps its type. Each one corrected publishes
    ``activity.updated`` and ``activity.sport_changed`` on commit, as an edit of its type does. The caller commits.

    Args:
        user_id: The owner.
        types: The type of each activity.
        db: Database session.
        source: Origin label of the events.

    Returns:
        The activities corrected.
    """
    activity_crud.lock_activities(user_id, list(types), db)
    corrected = [
        activity_id
        for activity_id, activity_type in types.items()
        if activity_crud.set_workout_type(activity_id, activity_type, db)
    ]
    for activity_id in corrected:
        activity = activity_crud.get_activity_by_id(activity_id, db)
        activity_event_publishers.publish_activity_updated(
            activity_id, user_id, db, changed_fields=["activity_type"], source=source
        )
        activity_event_publishers.publish_activity_sport_changed(
            activity_id, user_id, None if activity is None else activity.parent_activity_id, db, source=source
        )
    return corrected


def lock_for_recompute(
    activity_id: uuid.UUID, expected_file_id: uuid.UUID | None, incoming_precedence: int, db: Session
) -> bool:
    """Lock an activity and check it is still what a better source was matched against.

    The row, and for a multisport activity its legs', is locked until the transaction ends. It must still reference
    the file row the match saw, hold no trim window, and neither it nor a leg may hold a source as good as the incoming
    one: otherwise the caller attaches the source instead, so a group is recomputed whole or not at all and keeps
    adding up to its legs. A trimmed activity is refused because a trim is the athlete's cut of the recording: the file
    describes more than the activity does, and the values its window computed are the activity's, not the file's. The
    source is still attached, so a later trim clear re-derives everything from the better source's file.

    Args:
        activity_id: The activity to recompute.
        expected_file_id: The file row it referenced when matched; ``None`` for one with no file row.
        incoming_precedence: The precedence of the better source.
        db: Database session, in the transaction that recomputes.

    Returns:
        ``True`` when the activity may be recomputed from the source.
    """
    exists, file_id = activity_crud.lock_file_id(activity_id, db)
    if not exists or file_id != expected_file_id:
        return False
    leg_ids = activity_crud.get_leg_ids_by_parent([activity_id], db).get(activity_id, [])
    # In id order, as every writer locks legs.
    for leg_id in sorted(leg_ids):
        activity_crud.lock_file_id(leg_id, db)
    if activity_crud.get_trim_windows([activity_id, *leg_ids], db):
        return False
    return all(
        incoming_precedence > activity_source_crud.best_precedence(held_id, db) for held_id in [activity_id, *leg_ids]
    )


def export_sources(activity_ids: Collection[uuid.UUID], db: Session) -> list[activity_contracts.SourceArchiveRecord]:
    """Read the sources of the given activities as the profile archive carries them.

    Args:
        activity_ids: The activities to export.
        db: Database session.

    Returns:
        One record per source.
    """
    return [
        activity_contracts.SourceArchiveRecord.model_validate(
            {
                "activity_id": source.activity_id,
                "kind": source.kind,
                "external_id": source.external_id,
                "file_sha256": source.file_sha256,
                "session_start": source.session_start,
                "precedence": source.precedence,
                "channel": source.channel,
                "is_primary": source.is_primary,
                **dataclasses.asdict(source.app),
            }
        )
        for source in activity_source_crud.list_for_activities(list(activity_ids), db)
    ]


def stage_restored_sources(
    records: Collection[activity_contracts.SourceArchiveRecord], activity: activity_schema.ActivityRead, db: Session
) -> int:
    """Stage the archived sources of a restored activity, leaving out any identity the user already holds.

    The activity was restored with an unknown source. It keeps it when the archive carries one for it (the activity's
    recording was unknown when a Strava activity was attached to it, say), with the channel and the app the archive
    records, or when no archived source could be stored; any other stored source replaces it. The data comes from the
    source the archive says, the first stored if it says several, or from the best one when it says none or that one
    was left out.

    Args:
        records: The archived sources of the activity.
        activity: The restored activity.
        db: Database session; the caller commits.

    Returns:
        How many sources were stored, the unknown one not counted.
    """
    if activity.id is None or activity.user_id is None:
        return 0
    stored = 0
    has_primary = False
    activity_source_crud.clear_primary(activity.id, db)
    for record in records:
        is_primary = record.is_primary and not has_primary
        if record.kind == activity_constants.SOURCE_KIND_UNKNOWN:
            activity_source_crud.restore_unknown_source(
                activity.id, record.channel, record.app, db, is_primary=is_primary
            )
            has_primary = has_primary or is_primary
            continue
        source = activity_contracts.NewSource(
            record.kind,
            record.external_id,
            record.file_sha256,
            record.session_start,
            record.precedence,
            record.channel,
            record.app,
        )
        if activity_source_crud.add_source_if_absent(activity.id, activity.user_id, source, db, is_primary=is_primary):
            stored += 1
            has_primary = has_primary or is_primary
    if stored and all(record.kind != activity_constants.SOURCE_KIND_UNKNOWN for record in records):
        activity_source_crud.delete_unknown_source(activity.id, db)
    activity_source_crud.mark_missing_primary(activity.id, db)
    return stored


def fitting_gear_ids(
    activity_type: activity_constants.ActivityType | None,
    gear_ids: Sequence[uuid.UUID],
    gear_types: Mapping[uuid.UUID, gears_schema.GearType],
) -> list[uuid.UUID]:
    """Return the gear an activity of a type can carry, out of gear offered in order of preference.

    A gear is kept when it is the user's (listed in ``gear_types``), its type is one the activity type takes, and no
    gear before it is of its type. So gear a provider recorded wins over a default gear of its type listed after it,
    and gear the activity type does not take is dropped.

    Args:
        activity_type: The type of the activity; ``None`` or a type that takes no gear keeps none.
        gear_ids: The gear offered, the preferred first.
        gear_types: The type of each of the user's gear, by gear id.

    Returns:
        The gear kept, in the order offered.
    """
    allowed = (
        activity_constants.GEAR_TYPES_BY_ACTIVITY_TYPE.get(activity_type, frozenset()) if activity_type else frozenset()
    )
    kept: dict[gears_schema.GearType, uuid.UUID] = {}
    for gear_id in gear_ids:
        gear_type = gear_types.get(gear_id)
        if gear_type is not None and gear_type in allowed and gear_type not in kept:
            kept[gear_type] = gear_id
    return list(kept.values())


def resolve_fitting_gear_ids(
    user_id: uuid.UUID,
    activity_type: activity_constants.ActivityType | None,
    gear_ids: Sequence[uuid.UUID],
    db: Session,
) -> list[uuid.UUID]:
    """Return the gear an activity of a type can carry, out of a user's gear offered in order of preference.

    Args:
        user_id: The user whose gear is offered; another user's gear is dropped.
        activity_type: The type of the activity.
        gear_ids: The gear offered, the preferred first.
        db: Database session.

    Returns:
        The gear kept (:func:`fitting_gear_ids`), in the order offered.
    """
    return fitting_gear_ids(activity_type, gear_ids, gears_integration.get_gear_types(user_id, gear_ids, db))


def require_gear_fits(
    user_id: uuid.UUID,
    activity_type: activity_constants.ActivityType,
    gear_ids: Collection[uuid.UUID],
    db: Session,
) -> None:
    """Require gear to be the user's and to fit an activity type: a gear type it may use, one gear of each.

    Args:
        user_id: The user who must own the gear.
        activity_type: The type of the activity the gear is for.
        gear_ids: The gear.
        db: Database session.

    Raises:
        NotFoundError: If a gear does not exist or is not the user's.
        InvalidInputError: If a gear's type does not fit the activity type, or two gears are of one type.
    """
    gear_types = gears_integration.get_owned_gear_types(user_id, gear_ids, db)
    allowed = activity_constants.GEAR_TYPES_BY_ACTIVITY_TYPE.get(activity_type, frozenset())
    if not allowed.issuperset(gear_types.values()):
        raise core_exceptions.InvalidInputError(f"A gear does not fit the activity type {activity_type}")
    if len(set(gear_types.values())) != len(gear_types):
        raise core_exceptions.InvalidInputError("An activity takes at most one gear of each type")


def _require_edited_gear_fits(
    activity_id: uuid.UUID, user_id: uuid.UUID, activity_attributes: activity_schema.ActivityEdit, db: Session
) -> None:
    """Require the gear an edit sets to fit the type the activity has after it.

    A multisport activity is left to the edit, which refuses its gear.

    Args:
        activity_id: The edited activity.
        user_id: Its owner.
        activity_attributes: The edit, which sets ``gear_ids``.
        db: Database session.

    Raises:
        NotFoundError: If the activity or a gear is not the user's.
        InvalidInputError: If the gear does not fit the activity type.
    """
    activity_type = activity_attributes.activity_type
    if activity_type is None:
        current = activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db)
        if current is None:
            raise core_exceptions.NotFoundError(f"Activity {activity_id} not found")
        activity_type = current.activity_type
    if activity_type is not activity_constants.ActivityType.MULTISPORT:
        require_gear_fits(user_id, activity_type, activity_attributes.gear_ids or [], db)


def _without_unfitting_gear(
    activity_id: uuid.UUID, user_id: uuid.UUID, activity_attributes: activity_schema.ActivityEdit, db: Session
) -> activity_schema.ActivityEdit:
    """Add to an edit that changes the activity type, and not its gear, dropping the gear the new type does not take.

    Args:
        activity_id: The edited activity.
        user_id: Its owner.
        activity_attributes: The edit, which sets ``activity_type`` and not ``gear_ids``.
        db: Database session.

    Returns:
        The edit, setting ``gear_ids`` too when the activity carries gear the new type does not take.
    """
    current = activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db)
    if current is None:
        return activity_attributes
    fitting = resolve_fitting_gear_ids(user_id, activity_attributes.activity_type, current.gear_ids, db)
    if len(fitting) == len(current.gear_ids):
        return activity_attributes
    return activity_attributes.model_copy(update={"gear_ids": fitting})


def _manual_edit_columns(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    activity_attributes: activity_schema.ActivityEdit,
    if_match: str,
    db: Session,
) -> dict[str, object]:
    """Decide the columns an edit of what an athlete entered by hand writes, or refuse it.

    An edit of what the activity measured is allowed only on an activity the athlete entered by hand that no recording
    has replaced and that is no leg. A new time, or a new sport on such an activity, must not make it the effort of
    another activity of the owner. A new sport on any other activity is not looked at. The caller holds the owner's
    matching lock, so no ingest attaches a recording or stores another activity between these reads and the write. Of
    the time the edit leaves alone, the activity keeps the stored value, and a distance or a duration gives it a new
    average speed and pace.

    Args:
        activity_id: The activity.
        user_id: The owner.
        activity_attributes: The edit, with at least one measured field or a sport set.
        if_match: The ``If-Match`` precondition, checked before the activity is looked at further.
        db: Database session, holding the owner's matching lock.

    Returns:
        The columns to write besides those the edit names; they replace those of the edit with the same name.

    Raises:
        NotFoundError: When the activity is missing or not the user's.
        PreconditionFailedError: When ``if_match`` does not name the activity's version.
        RecordedActivityError: When a measured field is edited and any source of the activity is not the manual entry.
        ConflictError: When a measured field is edited on a leg, whose values are its multisport activity's.
        SameEffortExistsError: When the new time or sport is the effort of another activity of the owner.
        ProcessingError: When the activity has no start or end.
    """
    before = activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db)
    if before is None:
        raise core_exceptions.NotFoundError(f"Activity {activity_id} not found")
    if before.version is None or before.start_time is None or before.end_time is None:
        raise core_exceptions.ProcessingError(f"Activity {activity_id} has no version or time")
    core_etag.require_if_match(if_match, before.version, "activity")
    sources = activity_source_crud.list_for_activities([activity_id], db)
    entered_by_hand = {source.kind for source in sources} == {activity_constants.SOURCE_KIND_MANUAL}
    measures = bool(activity_constants.MANUAL_MEASURED_FIELDS & activity_attributes.model_fields_set)
    if measures and not entered_by_hand:
        raise core_exceptions.RecordedActivityError()
    if measures and before.parent_activity_id is not None:
        raise core_exceptions.ConflictError(
            "The distance, time, elevation and calories of a leg are set on its multisport activity"
        )
    if not entered_by_hand:
        return {}

    values: dict[str, object] = {}
    start = core_timezone.to_utc_aware(activity_attributes.start_time or before.start_time)
    duration = float(
        activity_attributes.duration_seconds
        or (core_timezone.to_utc_aware(before.end_time) - core_timezone.to_utc_aware(before.start_time)).total_seconds()
    )
    end = start + timedelta(seconds=duration)
    activity_type = activity_attributes.activity_type or before.activity_type
    moved = activity_attributes.start_time is not None or activity_attributes.duration_seconds is not None
    retyped = activity_type != before.activity_type
    if (moved or retyped) and before.parent_activity_id is None:
        activity_ingestion_service.refuse_same_effort(
            user_id, activity_type.stored, start, end, db, exclude=[activity_id]
        )
    if moved:
        values["end_time"] = end
    if activity_attributes.duration_seconds is not None:
        values["total_elapsed_time"] = duration
        values["total_timer_time"] = duration
    if activity_attributes.distance is not None or activity_attributes.duration_seconds is not None:
        distance = activity_attributes.distance if activity_attributes.distance is not None else before.distance
        values["average_speed"], values["pace"] = activities_computation.average_speed_and_pace(distance, duration)
    if activity_attributes.calories is not None:
        values["calories_method"] = activity_constants.CaloriesMethod.RECORDED.stored
    return values


def edit_activity(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    activity_attributes: activity_schema.ActivityEdit,
    db: Session,
    *,
    if_match: str,
) -> activity_schema.ActivityRead:
    """Apply partial updates to one of the user's activities.

    The update and the event are staged and committed together, so when durable
    jobs are enabled the ``activity.updated`` outbox row is written in the *same*
    transaction as the change — a consumer can never see
    a row that changed without the fact that it did.

    An edit of what the activity measured (:data:`~modules.activities.activity.constants.MANUAL_MEASURED_FIELDS`) is
    taken only by an activity the athlete entered by hand, which no recording has replaced and which is no leg. A new
    time or sport on such an activity must not make it the effort of another activity. Both take the owner's matching
    lock first, as ingestion does.

    Args:
        activity_id: ID of the activity.
        user_id: ID of the user.
        activity_attributes: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated activity, with its likes and comment summary unless it is a leg.

    Raises:
        NotFoundError: When the activity is missing or not the user's.
        PreconditionFailedError: When ``if_match`` does not name the activity's version.
        RecordedActivityError: When a measured field is edited and a source of the activity is not the manual entry.
        ConflictError: When a measured field is edited on a leg.
        SameEffortExistsError: When a new time or sport is the effort of another activity of the owner.
    """
    logger.debug(
        "Editing an activity",
        extra=core_logger.context(activity_id=activity_id, user_id=user_id),
    )
    with core_etag.refuse_stale_write(
        db,
        "activity",
        lambda: activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db) is not None,
        f"Activity {activity_id} not found",
    ):
        try:
            measures = bool(activity_constants.MANUAL_MEASURED_FIELDS & activity_attributes.model_fields_set)
            matches_efforts = measures or activity_attributes.activity_type is not None
            if matches_efforts:
                # Before any row lock, as ingestion takes them: an ingest attaching a recording cannot interleave
                # with the check that the activity has none or with the comparison of its effort, and the two cannot
                # wait on each other's locks.
                activity_source_crud.lock_user_matching(user_id, db)
            if activity_attributes.gear_ids is not None or activity_attributes.activity_type is not None:
                # Its type and gear are read under the lock, so a bulk gear assignment cannot change them meanwhile.
                activity_crud.lock_activities(user_id, [activity_id], db)
            if activity_attributes.gear_ids is not None:
                _require_edited_gear_fits(activity_id, user_id, activity_attributes, db)
            elif activity_attributes.activity_type is not None:
                activity_attributes = _without_unfitting_gear(activity_id, user_id, activity_attributes, db)
            derived_values = (
                _manual_edit_columns(activity_id, user_id, activity_attributes, if_match, db) if matches_efforts else {}
            )
            # The columns the client sent, and the gear a type change drops, and those derived from them; the CRUD
            # applies the same set. A duration is no column: its columns are the derived ones.
            changed_fields = list(
                dict.fromkeys(
                    [
                        *(
                            field
                            for field in activity_attributes.model_dump(exclude_unset=True)
                            if field not in ("id", "duration_seconds")
                        ),
                        *derived_values,
                    ]
                )
            )
            visibility_fields = [
                field for field in changed_fields if activity_privacy_service.is_visibility_field(field)
            ]
            before = (
                activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db)
                if visibility_fields or {"activity_type", "excluded_from_thresholds"}.intersection(changed_fields)
                else None
            )
            updated = activity_crud.edit_activity(
                user_id, activity_id, activity_attributes, db, if_match=if_match, derived_values=derived_values
            )
            if before is not None and visibility_fields:
                activity_privacy_service.stage_visibility_update(
                    activity_id, user_id, before, updated, visibility_fields, db
                )
            activity_event_publishers.publish_activity_updated(
                activity_id, user_id, db, changed_fields=changed_fields, source="api:edit_activity"
            )
            if before is not None and before.activity_type != updated.activity_type:
                activity_event_publishers.publish_activity_sport_changed(
                    activity_id, user_id, updated.parent_activity_id, db, source="api:edit_activity"
                )
            if before is not None and before.is_hidden != updated.is_hidden:
                activity_event_publishers.publish_activity_hidden_changed(
                    activity_id, user_id, db, source="api:edit_activity"
                )
            if before is not None and before.excluded_from_thresholds != updated.excluded_from_thresholds:
                activity_event_publishers.publish_activity_threshold_use_changed(
                    activity_id, user_id, db, source="api:edit_activity"
                )
            privacy_fields = [field for field in changed_fields if field in activity_constants.PRIVACY_FIELDS]
            if privacy_fields and updated.activity_type is activity_constants.ActivityType.MULTISPORT:
                _apply_privacy_to_legs(activity_id, user_id, activity_attributes, privacy_fields, db)
            db.commit()
        except IntegrityError:
            # A gear deleted after the ownership check above fails the foreign key; report it as not found.
            db.rollback()
            gears_integration.get_owned_gear_types(user_id, activity_attributes.gear_ids or [], db)
            raise
    logger.info(
        "Edited an activity",
        extra=core_logger.context(activity_id=activity_id, user_id=user_id, changed_fields=sorted(changed_fields)),
    )
    return _with_viewer_extras(_for_client([updated], db), user_id, db)[0]


def trim_activity(
    user_id: uuid.UUID,
    activity_id: uuid.UUID,
    window: tuple[int, int] | None,
    parsed: activity_contracts.ActivityCore,
    db: Session,
    *,
    if_match: str,
) -> activity_schema.ActivityRead:
    """Stage the stretch of its recording an activity keeps and the values of its kept samples; the caller commits.

    The window and the values it implies are one write, so an activity's numbers never describe a different stretch
    than its series does, and one ``activity.updated`` event names both. Publishes no other event: the activity is not
    new, and whatever hangs off it — its route on the heatmap, its calories — is written by the caller that
    recomputed them.

    Args:
        user_id: The owner, who is also the caller.
        activity_id: The activity to trim.
        window: The first and last sample offset to keep, in milliseconds from the recording's start; ``None`` to keep
            all of it.
        parsed: The activity as the analysis computed it from the samples the window keeps.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated activity, in the frame its row stores.

    Raises:
        NotFoundError: When the activity is missing or belongs to another user.
        PreconditionFailedError: When ``if_match`` does not name the row's version.
    """
    updated = activity_crud.trim_activity(user_id, activity_id, window, parsed, db, if_match=if_match)
    changed = [*activity_constants.DERIVED_FIELDS, "calories_method", "trim_start_ms", "trim_end_ms"]
    activity_event_publishers.publish_activity_updated(
        activity_id, user_id, db, changed_fields=changed, source="api:trim_activity"
    )
    return _with_viewer_extras(_for_client([updated], db), user_id, db)[0]


def delete_activity(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete one of the user's activities and publish ``activity.deleted``.

    The delete and the event are staged and committed together, so when durable
    jobs are enabled the outbox row is written in the *same* transaction as the
    delete. A crash cannot leave the row deleted but the cleanup event
    unpublished, which would orphan the thumbnail and source-file blobs. On the
    best-effort path the event dispatches after the commit and a bus-dispatch
    failure is swallowed.

    Ownership lives in the delete's lookup (404 when the activity is missing
    *or* owned by someone else), so there is no caller-side precondition to
    forget.

    A multisport activity takes its legs with it, and each leg gets its own ``activity.deleted`` in the same
    transaction.

    Args:
        activity_id: The activity to delete.
        user_id: The authenticated owner.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: When the activity is missing or not owned by ``user_id``.
        PreconditionFailedError: When the activity changed since the client read it.
        ConflictError: When the activity is a leg, which is deleted with its multisport activity.
    """
    with core_etag.refuse_stale_write(
        db,
        "activity",
        lambda: activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db) is not None,
        f"Activity {activity_id} not found",
    ):
        deleted = activity_crud.delete_activity(activity_id, user_id, db, if_match=if_match)
        activity_event_publishers.publish_activities_deleted(deleted, user_id, db, source="api:delete_activity")
        db.commit()
    logger.info(
        "Deleted an activity",
        extra=core_logger.context(activity_id=activity_id, user_id=user_id),
    )


def assign_gear(
    user_id: uuid.UUID,
    gear_assignments: Mapping[uuid.UUID, Sequence[uuid.UUID]],
    db: Session,
    *,
    source: str,
) -> int:
    """Give many of a user's activities gear, each in place of the gear of its type they carry.

    Each activity takes the first gear of each type its activity type takes; one that takes none of its gear is left
    as it is.

    Publishes one ``activity.updated`` per changed row, staged with the updates.
    A provider re-syncing gear mutates activities from outside the activities
    module, so the event is what lets a consumer see the change. The caller
    commits.

    Args:
        user_id: The owning user id (ownership is enforced by the update).
        gear_assignments: The gear each activity takes, in order of preference, by activity id; every gear is the
            user's.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        The number of activities updated.
    """
    if not gear_assignments:
        return 0
    # The activities, then every gear of the user, are locked before their types are read: an activity keeps the gear
    # of the other types it carries, so a type change of any of them waits for this assignment, or it for the change.
    activity_crud.lock_activities(user_id, list(gear_assignments), db)
    activity_types = activity_crud.get_activity_types(user_id, list(gear_assignments), db)
    gear_types = gears_integration.get_gear_types(
        user_id, [gear.id for gear in gears_integration.get_gear_user(user_id, db)], db
    )
    fitting = {
        activity_id: fitting_gear_ids(activity_types.get(activity_id), gear_ids, gear_types)
        for activity_id, gear_ids in gear_assignments.items()
    }
    gear_assignments = {activity_id: gear_ids for activity_id, gear_ids in fitting.items() if gear_ids}
    replaced_gear_ids = {
        gear_id: [other_id for other_id, gear_type in gear_types.items() if gear_type == gear_types.get(gear_id)]
        for gear_ids in gear_assignments.values()
        for gear_id in gear_ids
    }
    updated_ids = activity_crud.assign_gear(user_id, gear_assignments, replaced_gear_ids, db)
    activity_event_publishers.publish_activities_updated(
        updated_ids,
        user_id,
        db,
        changed_fields=["gear_ids"],
        source=source,
    )
    logger.info(
        "Bulk-assigned gear to activities",
        extra=core_logger.context(user_id=user_id, requested=len(gear_assignments), updated=len(updated_ids)),
    )
    return len(updated_ids)


def clear_activities_gear(gear_id: uuid.UUID, user_id: uuid.UUID, limit: int, db: Session, *, source: str) -> int:
    """Unassign a gear from up to ``limit`` of a user's activities that carry it.

    Used when the gear is deleted: the foreign key would drop the link silently, so
    this does it explicitly and publishes one ``activity.updated`` per row, staged with
    the update. The caller commits and repeats until fewer than ``limit`` are updated.

    Args:
        gear_id: The gear being removed.
        user_id: The owning user id.
        limit: The most activities to update.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        The number of activities updated.
    """
    updated_ids = activity_crud.clear_gear_from_activities(gear_id, user_id, limit, db)
    activity_event_publishers.publish_activities_updated(
        updated_ids, user_id, db, changed_fields=["gear_ids"], source=source
    )
    return len(updated_ids)


def delete_all_strava_activities(user_id: uuid.UUID, db: Session, *, source: str, limit: int) -> int:
    """Delete up to ``limit`` of a user's Strava-sourced activities.

    Emits one ``activity.deleted`` per removed activity, staged with the deletes,
    so the thumbnail and source-file cleanup subscribers reclaim the blobs each
    activity owned. The caller commits.

    Args:
        user_id: The owning user id.
        db: Database session.
        source: The caller recorded on the published events.
        limit: The most activities to delete in this call.

    Returns:
        The number of activities deleted; fewer than ``limit`` means none are left.
    """
    deleted = activity_crud.delete_all_strava_activities_for_user(user_id, db, limit=limit)
    activity_event_publishers.publish_activities_deleted(deleted, user_id, db, source=source)
    # Irreversible and triggered from another module, so the count is recorded
    # here rather than left to the caller.
    logger.info(
        "Deleted Strava-sourced activities for user",
        extra=core_logger.context(user_id=user_id, deleted_count=len(deleted)),
    )
    return len(deleted)


def delete_activities_batch_for_user(user_id: uuid.UUID, limit: int, db: Session, *, source: str) -> int:
    """Delete up to ``limit`` of a user's activities, emitting cleanup events.

    The account-deletion path. Deleting the user row alone would let the database
    FK cascade remove the activities silently, orphaning every thumbnail and
    stored source file the user ever produced — an incomplete erasure. Removing
    them explicitly first yields the ids needed to publish ``activity.deleted``,
    so the cleanup subscribers delete the blobs too. The caller commits, and
    repeats the call until it returns 0.

    Args:
        user_id: The owning user id.
        limit: The most activities to delete.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        The number of activities deleted.
    """
    deleted = activity_crud.delete_activities_batch_for_user(user_id, limit, db)
    activity_event_publishers.publish_activities_deleted(deleted, user_id, db, source=source)
    logger.debug(
        "Deleted a batch of a user's activities",
        extra=core_logger.context(user_id=user_id, deleted_count=len(deleted)),
    )
    return len(deleted)


def owns_activity(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> bool:
    """Return whether the user owns the activity.

    Args:
        activity_id: The activity to check.
        user_id: The claimed owner.
        db: Database session.

    Returns:
        True when the activity exists and belongs to the user.
    """
    return activity_crud.get_activity_by_id_from_user_id(activity_id, user_id, db) is not None


def prune_activity_deletions(now: datetime, db: Session) -> int:
    """Remove the activity tombstones older than the retention, and commit.

    Args:
        now: The current instant.
        db: Database session.

    Returns:
        How many tombstones were removed.
    """
    removed = activity_crud.prune_activity_deletions(now - core_sync.TOMBSTONE_RETENTION, db)
    db.commit()
    if removed:
        logger.info("Pruned activity deletion tombstones", extra=core_logger.context(removed=removed))
    return removed


def delete_activities(activity_ids: Collection[uuid.UUID], user_id: uuid.UUID, db: Session, *, source: str) -> int:
    """Delete some of a user's activities, emitting cleanup events. The caller commits.

    Args:
        activity_ids: The activities to delete; a multisport activity takes its legs with it.
        user_id: The owning user id.
        db: Database session.
        source: The caller recorded on the published events.

    Returns:
        The number of the given activities deleted, legs not counted.
    """
    deleted = activity_crud.delete_activities(activity_ids, user_id, db)
    activity_event_publishers.publish_activities_deleted(deleted, user_id, db, source=source)
    logger.debug(
        "Deleted some of a user's activities",
        extra=core_logger.context(user_id=user_id, deleted_count=len(deleted)),
    )
    return len({item.id for item in deleted} & set(activity_ids))
