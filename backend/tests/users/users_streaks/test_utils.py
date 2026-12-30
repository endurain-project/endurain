"""The streak calculation over the active days of each week."""

from datetime import date, timedelta

import modules.users.users_streaks.utils as utils

_THIS_WEEK = date(2025, 3, 10)


def _weeks_ago(count: int) -> date:
    return _THIS_WEEK - timedelta(weeks=count)


def test_without_activities_there_is_no_streak_and_twelve_empty_weeks():
    streak = utils.calculate_weekly_streak({}, _THIS_WEEK, 1)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (0, None)
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        0,
        None,
        None,
    )
    assert (streak.is_at_risk, streak.is_current_week_met, streak.current_week_active_day_count) == (False, False, 0)
    assert [week.start_date for week in streak.recent_weeks] == [_weeks_ago(count) for count in range(11, -1, -1)]
    assert {(week.active_day_count, week.is_met) for week in streak.recent_weeks} == {(0, False)}


def test_the_current_week_extends_the_streak_once_it_reaches_the_target():
    streak = utils.calculate_weekly_streak({_THIS_WEEK: 1, _weeks_ago(1): 2, _weeks_ago(2): 1}, _THIS_WEEK, 1)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (3, _weeks_ago(2))
    assert (streak.is_current_week_met, streak.is_at_risk) == (True, False)


def test_a_current_week_short_of_the_target_keeps_the_streak_at_risk():
    streak = utils.calculate_weekly_streak({_THIS_WEEK: 2, _weeks_ago(1): 3, _weeks_ago(2): 5}, _THIS_WEEK, 3)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (2, _weeks_ago(2))
    assert (streak.current_week_active_day_count, streak.is_current_week_met) == (2, False)
    assert streak.is_at_risk is True


def test_a_missed_week_ends_the_streak_and_the_longest_one_stays():
    streak = utils.calculate_weekly_streak({_weeks_ago(2): 1, _weeks_ago(3): 1}, _THIS_WEEK, 1)

    assert (streak.current_streak_weeks, streak.is_at_risk) == (0, False)
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        2,
        _weeks_ago(3),
        _weeks_ago(2),
    )


def test_a_longer_streak_of_the_past_is_the_longest():
    past = {_weeks_ago(count): 1 for count in range(20, 25)}

    streak = utils.calculate_weekly_streak(past | {_THIS_WEEK: 1}, _THIS_WEEK, 1)

    assert streak.current_streak_weeks == 1
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        5,
        _weeks_ago(24),
        _weeks_ago(20),
    )


def test_the_most_recent_of_two_equally_long_streaks_is_the_longest():
    streak = utils.calculate_weekly_streak({_weeks_ago(1): 3, _weeks_ago(3): 3}, _THIS_WEEK, 3)

    assert (streak.longest_streak_weeks, streak.longest_streak_start_date) == (1, _weeks_ago(1))


def test_the_recent_weeks_say_which_reached_the_target():
    streak = utils.calculate_weekly_streak({_THIS_WEEK: 2, _weeks_ago(1): 3, _weeks_ago(3): 4}, _THIS_WEEK, 3)

    assert [(week.active_day_count, week.is_met) for week in streak.recent_weeks[-4:]] == [
        (4, True),
        (0, False),
        (3, True),
        (2, False),
    ]
    assert streak.min_active_days_per_week == 3
