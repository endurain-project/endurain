"""The streak calculation over the counts of each week."""

from datetime import date, timedelta

import modules.users.users_streaks.constants as constants
import modules.users.users_streaks.utils as utils

_THIS_WEEK = date(2025, 3, 10)


def _calculate(counts, target, *, unit=constants.StreakTargetUnit.DAYS):
    return utils.calculate_weekly_streak(counts, _THIS_WEEK, target_unit=unit, min_per_week=target)


def _weeks_ago(count: int) -> date:
    return _THIS_WEEK - timedelta(weeks=count)


def test_without_activities_there_is_no_streak_and_twelve_empty_weeks():
    streak = _calculate({}, 1)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (0, None)
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        0,
        None,
        None,
    )
    assert (streak.is_at_risk, streak.is_current_week_met, streak.current_week_count) == (False, False, 0)
    assert [week.start_date for week in streak.recent_weeks] == [_weeks_ago(count) for count in range(11, -1, -1)]
    assert {(week.count, week.is_met) for week in streak.recent_weeks} == {(0, False)}


def test_the_current_week_extends_the_streak_once_it_reaches_the_target():
    streak = _calculate({_THIS_WEEK: 1, _weeks_ago(1): 2, _weeks_ago(2): 1}, 1)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (3, _weeks_ago(2))
    assert (streak.is_current_week_met, streak.is_at_risk) == (True, False)


def test_a_current_week_short_of_the_target_keeps_the_streak_at_risk():
    streak = _calculate({_THIS_WEEK: 2, _weeks_ago(1): 3, _weeks_ago(2): 5}, 3)

    assert (streak.current_streak_weeks, streak.current_streak_start_date) == (2, _weeks_ago(2))
    assert (streak.current_week_count, streak.is_current_week_met) == (2, False)
    assert streak.is_at_risk is True


def test_a_missed_week_ends_the_streak_and_the_longest_one_stays():
    streak = _calculate({_weeks_ago(2): 1, _weeks_ago(3): 1}, 1)

    assert (streak.current_streak_weeks, streak.is_at_risk) == (0, False)
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        2,
        _weeks_ago(3),
        _weeks_ago(2),
    )


def test_a_longer_streak_of_the_past_is_the_longest():
    past = {_weeks_ago(count): 1 for count in range(20, 25)}

    streak = _calculate(past | {_THIS_WEEK: 1}, 1)

    assert streak.current_streak_weeks == 1
    assert (streak.longest_streak_weeks, streak.longest_streak_start_date, streak.longest_streak_end_date) == (
        5,
        _weeks_ago(24),
        _weeks_ago(20),
    )


def test_the_most_recent_of_two_equally_long_streaks_is_the_longest():
    streak = _calculate({_weeks_ago(1): 3, _weeks_ago(3): 3}, 3)

    assert (streak.longest_streak_weeks, streak.longest_streak_start_date) == (1, _weeks_ago(1))


def test_the_recent_weeks_say_which_reached_the_target():
    streak = _calculate({_THIS_WEEK: 2, _weeks_ago(1): 3, _weeks_ago(3): 4}, 3)

    assert [(week.count, week.is_met) for week in streak.recent_weeks[-4:]] == [
        (4, True),
        (0, False),
        (3, True),
        (2, False),
    ]
    assert (streak.target_unit, streak.min_per_week) == (constants.StreakTargetUnit.DAYS, 3)


def test_a_week_may_hold_more_activities_than_days():
    streak = _calculate({_THIS_WEEK: 9, _weeks_ago(1): 10}, 10, unit=constants.StreakTargetUnit.ACTIVITIES)

    assert (streak.current_streak_weeks, streak.current_week_count, streak.is_at_risk) == (1, 9, True)
    assert (streak.target_unit, streak.min_per_week) == (constants.StreakTargetUnit.ACTIVITIES, 10)
