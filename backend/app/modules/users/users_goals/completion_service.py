"""Which activities completed a goal, worked out from the stored activities whenever they are read.

Nothing is stored: deleting, hiding, editing or adding an activity, or changing a goal, shows in the next read.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
import modules.users.users_goals.constants as user_goals_constants
import modules.users.users_goals.crud as user_goals_crud
import modules.users.users_goals.schema as user_goals_schema
import modules.users.users_goals.utils as user_goals_utils
import modules.users.users_privacy_settings.integration_service as users_privacy_settings_integration

_MEASURES = {
    user_goals_schema.GoalType.CALORIES: activity_contracts.TotalMeasure.CALORIES,
    user_goals_schema.GoalType.ACTIVITIES: activity_contracts.TotalMeasure.ACTIVITIES,
    user_goals_schema.GoalType.DISTANCE: activity_contracts.TotalMeasure.DISTANCE,
    user_goals_schema.GoalType.ELEVATION: activity_contracts.TotalMeasure.ELEVATION_GAIN,
    user_goals_schema.GoalType.DURATION: activity_contracts.TotalMeasure.ELAPSED_TIME,
}

#: The order an activity lists its goals in: the longest period first, which says the most.
_INTERVALS = tuple(reversed(user_goals_schema.Interval))
_ACTIVITY_TYPES = tuple(user_goals_schema.GoalActivityType)
_GOAL_TYPES = tuple(user_goals_schema.GoalType)


def completed_goals_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, list[activity_schema.ActivityCompletedGoalEmbedded]]:
    """Return the goals of their owners several activities completed, in a constant number of queries.

    An activity completes a goal when the total of the period reaches the target with it. A multisport activity has the
    goals its legs completed. Periods that ended before the goal was made are left out. Another viewer has the goals of
    an owner who shares them, with totals of the activities that viewer may see.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        The goals keyed by activity ID, longest period first; an activity that completed none has no entry.
    """
    owner_ids = {activity.user_id for activity in activities if activity.user_id is not None}
    if others := owner_ids - {requester_user_id}:
        shared = users_privacy_settings_integration.list_user_ids_sharing_goal_completions(others, db)
        owner_ids = (owner_ids & {requester_user_id}) | shared
    goals = user_goals_crud.get_goals_of_users(owner_ids, db) if owner_ids else []
    if not goals:
        return {}
    owners = {owner.id: owner for owner in users_integration.list_users({goal.user_id for goal, _ in goals}, db)}
    activity_ids = {activity.id for activity in activities}
    counted = activity_integration.list_counted_activities(activity_ids, db)

    completing: dict[activity_contracts.TotalTarget, user_goals_schema.UserGoalRead] = {}
    for goal, created_at in goals:
        days = {
            activity.local_date
            for activity in counted
            if activity.user_id == goal.user_id
            and activity.activity_type in user_goals_constants.ACTIVITY_TYPES_BY_GOAL[goal.activity_type]
        }
        completing |= dict.fromkeys(_targets(goal, created_at, owners[goal.user_id], days), goal)
    if not completing:
        return {}

    shown_on: dict[uuid.UUID, uuid.UUID] = {}
    for activity in counted:
        parent_id = activity.parent_activity_id
        shown_on[activity.activity_id] = (
            parent_id if parent_id is not None and parent_id in activity_ids else activity.activity_id
        )
    reached = activity_integration.list_activities_reaching_totals(list(completing), shown_on, requester_user_id, db)
    found: dict[uuid.UUID, dict[uuid.UUID, user_goals_schema.UserGoalRead]] = {}
    for target, activity_id in reached:
        goal = completing[target]
        found.setdefault(shown_on[activity_id], {})[goal.id] = goal
    return {
        activity_id: [
            activity_schema.ActivityCompletedGoalEmbedded(
                interval=goal.interval, activity_type=goal.activity_type, goal_type=goal.goal_type
            )
            for goal in sorted(completed.values(), key=_list_key)
        ]
        for activity_id, completed in found.items()
    }


def _targets(
    goal: user_goals_schema.UserGoalRead, created_at: datetime, owner: users_schema.UserRead, days: set[date]
) -> set[activity_contracts.TotalTarget]:
    """Return the totals that complete a goal in the periods some days lie in.

    Args:
        goal: The goal.
        created_at: When it was made; a period that ended before that day has none.
        owner: Its owner, whose timezone and first day of the week set the periods.
        days: The days.

    Returns:
        One total per period; none for a goal without a target above zero.
    """
    value = getattr(goal, user_goals_schema.TYPE_TO_FIELD[goal.goal_type])
    if not value:
        return set()
    made_on = created_at.astimezone(ZoneInfo(users_integration.timezone_or_default(owner.timezone))).date()
    periods = {
        user_goals_utils.get_start_end_date_by_interval(goal.interval, day.isoformat(), owner.first_day_of_week)
        for day in days
    }
    return {
        activity_contracts.TotalTarget(
            user_id=goal.user_id,
            activity_types=user_goals_constants.ACTIVITY_TYPES_BY_GOAL[goal.activity_type],
            measure=_MEASURES[user_goals_schema.GoalType(goal.goal_type)],
            start_date=start.date(),
            end_date=end.date(),
            value=value,
        )
        for start, end in periods
        if end.date() >= made_on
    }


def _list_key(goal: user_goals_schema.UserGoalRead) -> tuple[int, int, int]:
    """Return the key that sorts the goals of one activity."""
    return (
        _INTERVALS.index(user_goals_schema.Interval(goal.interval)),
        _ACTIVITY_TYPES.index(user_goals_schema.GoalActivityType(goal.activity_type)),
        _GOAL_TYPES.index(user_goals_schema.GoalType(goal.goal_type)),
    )
