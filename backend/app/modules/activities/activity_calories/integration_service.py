"""Published operations of the activity-calories package: install its calorie operations."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_calories.estimation as estimation
import modules.activities.activity_calories.service as activity_calories_service
import modules.activities.contributors as activities_contributors


def calorie_operations() -> activities_contributors.CalorieOperations:
    """Return the calorie operations trim contributes through application composition."""
    return activities_contributors.CalorieOperations(
        estimate=_estimate_for_trim,
        stage=_stage_estimated_calories,
    )


def _estimate_for_trim(
    user_id: uuid.UUID,
    *,
    activity_type: activity_constants.ActivityType,
    active_seconds: float | None,
    average_power: int | None,
    average_hr: int | None,
    local_date: date,
    db: Session,
) -> activities_contributors.CalorieEstimate | None:
    """Adapt the estimate to the trim contributor contract."""
    estimate = _estimate_activity_calories(
        user_id,
        activity_type=activity_type,
        active_seconds=active_seconds,
        average_power=average_power,
        average_hr=average_hr,
        local_date=local_date,
        db=db,
    )
    if estimate is None:
        return None
    return activities_contributors.CalorieEstimate(calories=estimate.calories, method=estimate.method)


def _estimate_activity_calories(
    user_id: uuid.UUID,
    *,
    activity_type: activity_constants.ActivityType,
    active_seconds: float | None,
    average_power: int | None,
    average_hr: int | None,
    local_date: date,
    db: Session,
) -> estimation.Estimate | None:
    """Return the calories an activity with these inputs would be given, writing nothing.

    Args:
        user_id: The owner whose body the estimate is made for.
        activity_type: The activity's type.
        active_seconds: Its active (timer) time.
        average_power: Its average power in watts.
        average_hr: Its average heart rate in bpm.
        local_date: The day it starts on, in its own timezone.
        db: Database session.

    Returns:
        The estimate, or ``None`` when no method applies or the owner is gone.
    """
    return activity_calories_service.estimate_for(
        user_id,
        activity_type=activity_type,
        active_seconds=active_seconds,
        average_power=average_power,
        average_hr=average_hr,
        local_date=local_date,
        db=db,
    )


def _stage_estimated_calories(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Stage an activity's calories, estimating them when its source recorded none; the caller commits.

    Args:
        activity_id: The activity to settle.
        user_id: Its owner.
        db: Database session.
    """
    activity_calories_service.stage_activity_calories(activity_id, user_id, db)
