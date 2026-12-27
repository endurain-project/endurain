"""CRUD operations for activity summary aggregations.

Every bucket (day / week / month / year) is derived from the activity's **local**
wall clock rather than the UTC value stored in the column — see
:mod:`modules.activities.activity.query`, which owns that rule for every query
over the activities table.

Named ``summary_crud`` rather than ``summary_query``: it opens a ``Session`` and
executes, which is the ``crud`` role, and the enforcement rules match on the
role.
"""

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, extract, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

import core.calendar as core_calendar
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity.query as activity_query
import modules.activities.activity.summary_schema as activity_summary_schema


def _apply_activity_type_filter[*Ts](
    stmt: Select[*Ts],
    activity_type: activity_constants.ActivityType | None,
) -> Select[*Ts]:
    """Apply the activity type filter to a statement.

    Args:
        stmt: SQLAlchemy select statement.
        activity_type: Optional activity type.

    Returns:
        The filtered statement.
    """
    if activity_type is None:
        return stmt
    return stmt.where(activity_models.Activity.activity_type == activity_type.stored)


def _summarised_of(user_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    """Match the activities of a user that their summaries report: all but those hidden from everyone.

    Args:
        user_id: The owner.

    Returns:
        The conditions every summary statement starts from.
    """
    return (activity_models.Activity.user_id == user_id, activity_models.Activity.is_hidden.is_(False))


def _measured(activity_type: activity_constants.ActivityType | None) -> ColumnElement[bool]:
    """Match the activities whose measurements a summary adds up.

    A multisport activity holds the sums of its legs, so adding it up beside them would count everything twice.
    The summary of the multisport type itself adds up the multisport activities, which are all it holds.

    Args:
        activity_type: The type the summary is filtered to, or ``None`` for every activity.

    Returns:
        The condition; the multisport activities for the multisport type, every other activity otherwise.
    """
    if activity_type is activity_constants.ActivityType.MULTISPORT:
        return ~activity_query.is_leaf()
    return activity_query.is_leaf()


def _measured_sum(
    column: InstrumentedAttribute[Any], default: float, activity_type: activity_constants.ActivityType | None
) -> ColumnElement[Any]:
    """Add up a column over the activities that carry the measurements a summary reports.

    Args:
        column: The column to add up.
        default: What the sum is when no activity matched.
        activity_type: The type the summary is filtered to, or ``None`` for every activity.

    Returns:
        The aggregate expression.
    """
    return func.coalesce(func.sum(column).filter(_measured(activity_type)), default)


def _activity_count(activity_type: activity_constants.ActivityType | None) -> ColumnElement[int]:
    """Count the activities a summary reports.

    Without a type filter a multisport activity counts once and its legs not at all. With one, each activity of
    that type counts, so a leg is an activity of its sport and the multisport type counts the multisport activities.

    Args:
        activity_type: The type the summary is filtered to, or ``None`` for every activity.

    Returns:
        The aggregate expression.
    """
    counted = activity_query.is_top_level() if activity_type is None else _measured(activity_type)
    return func.count(activity_models.Activity.id).filter(counted)


def _get_type_breakdown(
    user_id: uuid.UUID,
    start_date: date,
    end_date: date,
    db: Session,
    *,
    activity_type: activity_constants.ActivityType | None = None,
) -> list[activity_summary_schema.TypeBreakdownItem]:
    """Get summary breakdown by activity type.

    Args:
        db: Database session.
        user_id: Target user ID.
        start_date: Period start (inclusive).
        end_date: Period end (exclusive).
        activity_type: Optional activity type filter.

    Returns:
        List of per-type breakdown items.
    """
    stmt = select(
        activity_models.Activity.activity_type.label("activity_type"),
        func.coalesce(func.sum(activity_models.Activity.distance), 0).label("total_distance"),
        func.coalesce(
            func.sum(activity_models.Activity.total_timer_time),
            0.0,
        ).label("total_duration"),
        func.coalesce(func.sum(activity_models.Activity.elevation_gain), 0).label("total_elevation_gain"),
        func.coalesce(func.sum(activity_models.Activity.calories), 0).label("total_calories"),
        func.count(activity_models.Activity.id).label("activity_count"),
    ).where(*_summarised_of(user_id), _measured(activity_type))

    is_unbounded = start_date == date.min and end_date == date.max
    if not is_unbounded:
        stmt = stmt.where(*activity_query.local_date_range_conditions(start_date, end_date, end_exclusive=True))

    stmt = _apply_activity_type_filter(stmt, activity_type)

    stmt = stmt.group_by(activity_models.Activity.activity_type).order_by(
        func.count(activity_models.Activity.id).desc(),
        activity_models.Activity.activity_type.asc(),
    )

    rows = db.execute(stmt).all()
    breakdown: list[activity_summary_schema.TypeBreakdownItem] = []
    for row in rows:
        breakdown.append(
            activity_summary_schema.TypeBreakdownItem(
                activity_type=activity_constants.ActivityType.from_stored(row.activity_type),
                total_distance=float(row.total_distance),
                total_duration=float(row.total_duration),
                total_elevation_gain=float(row.total_elevation_gain),
                total_calories=float(row.total_calories),
                activity_count=int(row.activity_count),
            )
        )
    return breakdown


def get_weekly_summary(
    user_id: uuid.UUID,
    target_date: date,
    first_day_of_week: core_calendar.WeekdayValue,
    db: Session,
    *,
    activity_type: activity_constants.ActivityType | None = None,
) -> activity_summary_schema.WeeklySummaryRead:
    """Get weekly activity summary for a user.

    Args:
        db: Database session.
        user_id: Target user ID.
        target_date: Any date within the target
            week.
        first_day_of_week: User's configured first weekday.
        activity_type: Optional activity type filter.
            filter name.

    Returns:
        Weekly summary with daily breakdowns.
    """
    first_day_index = core_calendar.get_weekday_index(first_day_of_week)
    start_of_week = core_calendar.get_week_start(target_date, first_day_of_week)
    end_of_week = start_of_week + timedelta(days=7)

    local_start_time = activity_query.local_start_time_expression()

    # ISO day of week (1-7, Mon-Sun) evaluated on the activity's LOCAL wall clock
    # so a ride lands on the day the athlete rode it.
    iso_dow: ColumnElement[Any] = extract("isodow", local_start_time)

    stmt = select(
        iso_dow.label("day_of_week"),
        _measured_sum(activity_models.Activity.distance, 0, activity_type).label("total_distance"),
        _measured_sum(activity_models.Activity.total_timer_time, 0.0, activity_type).label("total_duration"),
        _measured_sum(activity_models.Activity.elevation_gain, 0, activity_type).label("total_elevation_gain"),
        _measured_sum(activity_models.Activity.calories, 0, activity_type).label("total_calories"),
        _activity_count(activity_type).label("activity_count"),
    ).where(
        *_summarised_of(user_id),
        *activity_query.local_date_range_conditions(start_of_week, end_of_week, end_exclusive=True),
    )

    stmt = _apply_activity_type_filter(stmt, activity_type)

    stmt = stmt.group_by(iso_dow).order_by(iso_dow)

    daily_results = db.execute(stmt).all()
    breakdown: list[activity_summary_schema.DaySummary] = []
    overall = activity_summary_schema.SummaryMetrics()

    day_map = {d.day_of_week: d for d in daily_results}

    for day_offset in range(7):
        day_index = (first_day_index + day_offset) % 7
        iso_day_index = day_index + 1
        day_data = day_map.get(iso_day_index)
        if day_data:
            ds = activity_summary_schema.DaySummary(
                day_of_week=day_index,
                total_distance=float(day_data.total_distance),
                total_duration=float(day_data.total_duration),
                total_elevation_gain=float(day_data.total_elevation_gain),
                total_calories=float(day_data.total_calories),
                activity_count=int(day_data.activity_count),
            )
            breakdown.append(ds)
            overall.total_distance += ds.total_distance
            overall.total_duration += ds.total_duration
            overall.total_elevation_gain += ds.total_elevation_gain
            overall.total_calories += ds.total_calories
            overall.activity_count += ds.activity_count
        else:
            breakdown.append(activity_summary_schema.DaySummary(day_of_week=day_index))

    return activity_summary_schema.WeeklySummaryRead(
        total_distance=overall.total_distance,
        total_duration=overall.total_duration,
        total_elevation_gain=(overall.total_elevation_gain),
        total_calories=overall.total_calories,
        activity_count=overall.activity_count,
        breakdown=breakdown,
        type_breakdown=_get_type_breakdown(
            user_id,
            start_of_week,
            end_of_week,
            db,
            activity_type=activity_type,
        ),
    )


def get_monthly_summary(
    user_id: uuid.UUID,
    target_date: date,
    first_day_of_week: core_calendar.WeekdayValue,
    db: Session,
    *,
    activity_type: activity_constants.ActivityType | None = None,
) -> activity_summary_schema.MonthlySummaryRead:
    """Get monthly activity summary for a user.

    Args:
        db: Database session.
        user_id: Target user ID.
        target_date: Any date within the target
            month.
        first_day_of_week: User's configured first weekday.
        activity_type: Optional activity type filter.
            filter name.

    Returns:
        Monthly summary with weekly breakdowns.
    """
    start_of_month = target_date.replace(day=1)
    end_of_month = (start_of_month + timedelta(days=32)).replace(day=1)

    first_day_index = core_calendar.get_weekday_index(first_day_of_week)
    leading_days = (start_of_month.weekday() - first_day_index) % 7
    week_expr = func.floor((extract("day", activity_query.local_start_time_expression()) + leading_days - 1) / 7) + 1

    stmt = select(
        week_expr.label("week_number"),
        _measured_sum(activity_models.Activity.distance, 0, activity_type).label("total_distance"),
        _measured_sum(activity_models.Activity.total_timer_time, 0.0, activity_type).label("total_duration"),
        _measured_sum(activity_models.Activity.elevation_gain, 0, activity_type).label("total_elevation_gain"),
        _measured_sum(activity_models.Activity.calories, 0, activity_type).label("total_calories"),
        _activity_count(activity_type).label("activity_count"),
    ).where(
        *_summarised_of(user_id),
        *activity_query.local_date_range_conditions(start_of_month, end_of_month, end_exclusive=True),
    )

    stmt = _apply_activity_type_filter(stmt, activity_type)

    stmt = stmt.group_by(week_expr).order_by(week_expr)

    weekly_results = db.execute(stmt).all()
    breakdown: list[activity_summary_schema.WeekSummary] = []
    overall = activity_summary_schema.SummaryMetrics()

    for week_data in weekly_results:
        ws = activity_summary_schema.WeekSummary(
            week_number=int(week_data.week_number),
            total_distance=float(week_data.total_distance),
            total_duration=float(week_data.total_duration),
            total_elevation_gain=float(week_data.total_elevation_gain),
            total_calories=float(week_data.total_calories),
            activity_count=int(week_data.activity_count),
        )
        breakdown.append(ws)
        overall.total_distance += ws.total_distance
        overall.total_duration += ws.total_duration
        overall.total_elevation_gain += ws.total_elevation_gain
        overall.total_calories += ws.total_calories
        overall.activity_count += ws.activity_count

    return activity_summary_schema.MonthlySummaryRead(
        total_distance=overall.total_distance,
        total_duration=overall.total_duration,
        total_elevation_gain=(overall.total_elevation_gain),
        total_calories=overall.total_calories,
        activity_count=overall.activity_count,
        breakdown=breakdown,
        type_breakdown=_get_type_breakdown(
            user_id,
            start_of_month,
            end_of_month,
            db,
            activity_type=activity_type,
        ),
    )


def get_yearly_summary(
    user_id: uuid.UUID,
    year: int,
    db: Session,
    *,
    activity_type: activity_constants.ActivityType | None = None,
) -> activity_summary_schema.YearlySummaryRead:
    """Get yearly activity summary for a user.

    Args:
        db: Database session.
        user_id: Target user ID.
        year: Target calendar year.
        activity_type: Optional activity type filter.
            filter name.

    Returns:
        Yearly summary with monthly breakdowns.
    """
    start_of_year = date(year, 1, 1)
    end_of_year = date(year + 1, 1, 1)

    month_expr = extract("month", activity_query.local_start_time_expression())

    stmt = select(
        month_expr.label("month_number"),
        _measured_sum(activity_models.Activity.distance, 0, activity_type).label("total_distance"),
        _measured_sum(activity_models.Activity.total_timer_time, 0.0, activity_type).label("total_duration"),
        _measured_sum(activity_models.Activity.elevation_gain, 0, activity_type).label("total_elevation_gain"),
        _measured_sum(activity_models.Activity.calories, 0, activity_type).label("total_calories"),
        _activity_count(activity_type).label("activity_count"),
    ).where(
        *_summarised_of(user_id),
        *activity_query.local_date_range_conditions(start_of_year, end_of_year, end_exclusive=True),
    )

    stmt = _apply_activity_type_filter(stmt, activity_type)

    stmt = stmt.group_by(month_expr).order_by(month_expr)

    monthly_results = db.execute(stmt).all()
    breakdown: list[activity_summary_schema.MonthSummary] = []
    overall = activity_summary_schema.SummaryMetrics()

    month_map = {m.month_number: m for m in monthly_results}

    for i in range(1, 13):
        month_data = month_map.get(i)
        if month_data:
            ms = activity_summary_schema.MonthSummary(
                month_number=i,
                total_distance=float(month_data.total_distance),
                total_duration=float(month_data.total_duration),
                total_elevation_gain=float(month_data.total_elevation_gain),
                total_calories=float(month_data.total_calories),
                activity_count=int(month_data.activity_count),
            )
            breakdown.append(ms)
            overall.total_distance += ms.total_distance
            overall.total_duration += ms.total_duration
            overall.total_elevation_gain += ms.total_elevation_gain
            overall.total_calories += ms.total_calories
            overall.activity_count += ms.activity_count
        else:
            breakdown.append(activity_summary_schema.MonthSummary(month_number=i))

    return activity_summary_schema.YearlySummaryRead(
        total_distance=overall.total_distance,
        total_duration=overall.total_duration,
        total_elevation_gain=(overall.total_elevation_gain),
        total_calories=overall.total_calories,
        activity_count=overall.activity_count,
        breakdown=breakdown,
        type_breakdown=_get_type_breakdown(
            user_id,
            start_of_year,
            end_of_year,
            db,
            activity_type=activity_type,
        ),
    )


def get_lifetime_summary(
    user_id: uuid.UUID,
    db: Session,
    *,
    activity_type: activity_constants.ActivityType | None = None,
) -> activity_summary_schema.LifetimeSummaryRead:
    """Get lifetime activity summary for a user.

    Args:
        db: Database session.
        user_id: Target user ID.
        activity_type: Optional activity type filter.
            filter name.

    Returns:
        Lifetime summary with yearly breakdowns.
    """
    # Overall metrics
    metrics_stmt = select(
        _measured_sum(activity_models.Activity.distance, 0.0, activity_type).label("total_distance"),
        _measured_sum(activity_models.Activity.total_timer_time, 0.0, activity_type).label("total_duration"),
        _measured_sum(activity_models.Activity.elevation_gain, 0.0, activity_type).label("total_elevation_gain"),
        _measured_sum(activity_models.Activity.calories, 0.0, activity_type).label("total_calories"),
        _activity_count(activity_type).label("activity_count"),
    ).where(*_summarised_of(user_id))

    metrics_stmt = _apply_activity_type_filter(metrics_stmt, activity_type)

    totals = db.execute(metrics_stmt).one_or_none()

    # Yearly breakdown
    year_expr = extract("year", activity_query.local_start_time_expression())
    yearly_stmt = select(
        year_expr.label("year_number"),
        _measured_sum(activity_models.Activity.distance, 0.0, activity_type).label("total_distance"),
        _measured_sum(activity_models.Activity.total_timer_time, 0.0, activity_type).label("total_duration"),
        _measured_sum(activity_models.Activity.elevation_gain, 0.0, activity_type).label("total_elevation_gain"),
        _measured_sum(activity_models.Activity.calories, 0.0, activity_type).label("total_calories"),
        _activity_count(activity_type).label("activity_count"),
    ).where(*_summarised_of(user_id))

    yearly_stmt = _apply_activity_type_filter(yearly_stmt, activity_type)

    yearly_stmt = yearly_stmt.group_by(year_expr).order_by(year_expr.desc())

    yearly_rows = db.execute(yearly_stmt).all()
    breakdown: list[activity_summary_schema.YearlyPeriodSummary] = []
    for row in yearly_rows:
        breakdown.append(
            activity_summary_schema.YearlyPeriodSummary(
                year_number=int(row.year_number),
                total_distance=float(row.total_distance),
                total_duration=float(row.total_duration),
                total_elevation_gain=float(row.total_elevation_gain),
                total_calories=float(row.total_calories),
                activity_count=int(row.activity_count),
            )
        )

    if totals:
        return activity_summary_schema.LifetimeSummaryRead(
            total_distance=float(totals.total_distance),
            total_duration=float(totals.total_duration),
            total_elevation_gain=float(totals.total_elevation_gain),
            total_calories=float(totals.total_calories),
            activity_count=int(totals.activity_count),
            breakdown=breakdown,
            type_breakdown=(
                _get_type_breakdown(
                    user_id,
                    date.min,
                    date.max,
                    db,
                    activity_type=activity_type,
                )
                or []
            ),
        )

    return activity_summary_schema.LifetimeSummaryRead(
        total_distance=0.0,
        total_duration=0.0,
        total_elevation_gain=0.0,
        total_calories=0.0,
        activity_count=0,
        breakdown=[],
        type_breakdown=[],
    )
