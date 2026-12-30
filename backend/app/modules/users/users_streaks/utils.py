"""The weekly streak calculation, without database access."""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta

import modules.activities.activity.contracts as activity_contracts
import modules.users.users_streaks.constants as streaks_constants
import modules.users.users_streaks.schema as streaks_schema

_ONE_WEEK = timedelta(days=streaks_constants.DAYS_PER_WEEK)


def calculate_weekly_streak(
    counts: Mapping[date, int],
    current_week_start: date,
    *,
    active_days: Iterable[activity_contracts.ActiveDay],
    today: date,
    target_unit: streaks_constants.StreakTargetUnit,
    min_per_week: int,
) -> streaks_schema.UserStreakRead:
    """Return the current and the longest run of weeks that reached the weekly target.

    The current week extends the streak once it reaches the target. Until then the streak is the one the previous
    week ended, and it is at risk when every day the week has left is needed: today, unless it is active already, and
    the days after it. A week after the current one counts in no streak.

    Args:
        counts: The active days or the activities of each week, by the first day of the week; a week without any may
            be left out.
        current_week_start: The first day of the current week.
        active_days: The days of the current week with an activity that counts.
        today: The current date of the streak's owner.
        target_unit: What ``counts`` and the target count.
        min_per_week: How many a week needs.

    Returns:
        The streak.
    """
    met_weeks = {week for week, count in counts.items() if count >= min_per_week and week <= current_week_start}

    longest_weeks = 0
    longest_start: date | None = None
    longest_end: date | None = None
    run_weeks = 0
    for week in sorted(met_weeks):
        run_weeks = run_weeks + 1 if week - _ONE_WEEK in met_weeks else 1
        # Of equally long runs, the most recent is kept.
        if run_weeks >= longest_weeks:
            longest_weeks, longest_start, longest_end = run_weeks, week - _ONE_WEEK * (run_weeks - 1), week

    is_current_week_met = current_week_start in met_weeks
    week = current_week_start if is_current_week_met else current_week_start - _ONE_WEEK
    current_weeks = 0
    current_start: date | None = None
    while week in met_weeks:
        current_weeks += 1
        current_start = week
        week -= _ONE_WEEK

    active = {day.local_date: day for day in active_days}
    week_days = [current_week_start + timedelta(days=index) for index in range(streaks_constants.DAYS_PER_WEEK)]
    current_week_count = counts.get(current_week_start, 0)
    days_left = sum(day >= today and day not in active for day in week_days)

    recent = [current_week_start - _ONE_WEEK * ago for ago in reversed(range(streaks_constants.RECENT_WEEKS))]
    return streaks_schema.UserStreakRead(
        current_streak_weeks=current_weeks,
        current_streak_start_date=current_start,
        longest_streak_weeks=longest_weeks,
        longest_streak_start_date=longest_start,
        longest_streak_end_date=longest_end,
        today=today,
        current_week_start_date=current_week_start,
        current_week_count=current_week_count,
        current_week_days=[
            streaks_schema.UserStreakDayRead(
                local_date=day,
                activity_count=active[day].activity_count if day in active else 0,
                activity_type=active[day].activity_type if day in active else None,
            )
            for day in week_days
        ],
        is_current_week_met=is_current_week_met,
        is_at_risk=current_weeks > 0 and not is_current_week_met and min_per_week - current_week_count >= days_left,
        target_unit=target_unit,
        min_per_week=min_per_week,
        recent_weeks=[
            streaks_schema.UserStreakWeekRead(start_date=start, count=counts.get(start, 0), is_met=start in met_weeks)
            for start in recent
        ],
    )
