"""The user goals surface other modules may call.

Writes stage; the caller owns the commit.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.users.users_goals.completion_service as user_goals_completion_service
import modules.users.users_goals.crud as user_goals_crud
import modules.users.users_goals.schema as user_goals_schema


def list_goals(user_id: uuid.UUID, db: Session) -> list[user_goals_schema.UserGoalRead]:
    """List all of a user's goals.

    Args:
        user_id: The user whose goals to list.
        db: Database session.

    Returns:
        The user's goals.
    """
    return user_goals_crud.get_user_goals_by_user_id(user_id, db)


def completed_goals_for_activities(
    activities: Sequence[activity_schema.ActivityRead], requester_user_id: uuid.UUID, db: Session
) -> dict[uuid.UUID, list[activity_schema.ActivityCompletedGoalEmbedded]]:
    """Return the goals of their owners several activities completed, in a constant number of queries.

    Args:
        activities: The activities the requester may read.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        The goals keyed by activity ID, longest period first; an activity that completed none, or whose owner does not
        share them with another viewer, has no entry.
    """
    return user_goals_completion_service.completed_goals_for_activities(activities, requester_user_id, db)


def create_goal(
    user_id: uuid.UUID,
    user_goal: user_goals_schema.UserGoalCreate,
    db: Session,
    *,
    created_at: datetime | None = None,
) -> user_goals_schema.UserGoalRead:
    """Stage a new goal for a user.

    Args:
        user_id: The user the goal belongs to.
        user_goal: Goal data to create.
        db: Database session.
        created_at: Creation time to store; the transaction time when omitted.

    Returns:
        The created goal.

    Raises:
        ConflictError: If the user already has a goal for this activity type, interval and goal type.
    """
    return user_goals_crud.create_user_goal(user_id, user_goal, db, created_at=created_at)
