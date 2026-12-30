"""Which activities the goals count."""

from modules.activities.activity.constants import ACTIVITY_TYPES_BY_SPORT
from modules.users.users_goals.schema import GoalActivityType

#: The stored activity types each group of a goal counts. The sport groupings are owned by the activities module, so a
#: new running or cycling type counts towards goals the day it is added.
ACTIVITY_TYPES_BY_GOAL: dict[str, tuple[int, ...]] = {
    GoalActivityType.RUN.value: (*ACTIVITY_TYPES_BY_SPORT["run"],),
    GoalActivityType.BIKE.value: (*ACTIVITY_TYPES_BY_SPORT["bike"],),
    GoalActivityType.SWIM.value: (*ACTIVITY_TYPES_BY_SPORT["swim"],),
    # Deliberately wider than the walk sport: a walking goal also counts hiking
    # and snowshoeing, which the stats view reports as their own sports.
    GoalActivityType.WALK.value: (
        *ACTIVITY_TYPES_BY_SPORT["walk"],
        *ACTIVITY_TYPES_BY_SPORT["hike"],
        *ACTIVITY_TYPES_BY_SPORT["snow_shoeing"],
    ),
    # Strength and cardio types have no sport grouping of their own: they are
    # goal-only, so the ids are stated here.
    GoalActivityType.STRENGTH.value: (10, 19),
    GoalActivityType.CARDIO.value: (20, 41, 46, 47),
}
