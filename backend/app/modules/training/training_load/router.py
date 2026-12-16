"""Training load API endpoints."""

from fastapi import APIRouter, Request, Security

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.training.training_load.schema as training_load_schema
import modules.training.training_load.service as training_load_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=training_load_schema.TrainingLoadSeriesRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def get_training_load_series(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    date_range: core_date_range.DateRangeQuery,
) -> training_load_schema.TrainingLoadSeriesRead:
    """Retrieve the authenticated user's daily training load, fitness, fatigue and form.

    The window is a range of local dates; the last 90 days when no window is given.
    """
    days = training_load_service.load_series(token_user_id, date_range, db)
    return training_load_schema.TrainingLoadSeriesRead(
        start_date=days[0].date,
        end_date=days[-1].date,
        days=[training_load_schema.TrainingLoadDayRead.model_validate(day) for day in days],
    )


@router.get(
    "/activities/{activity_id}",
    response_model=training_load_schema.ActivityTrainingLoadRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def get_activity_training_load(
    request: Request,
    activity_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> training_load_schema.ActivityTrainingLoadRead:
    """Retrieve the training load of one of the authenticated user's activities and how it was computed.

    The thresholds that are missing are listed when the activity has no load.
    """
    load = training_load_service.activity_load(token_user_id, activity_id, db)
    return training_load_schema.ActivityTrainingLoadRead(
        activity_id=activity_id,
        load=load.load,
        intensity_factor=load.intensity,
        method=load.method,
        threshold_metric=load.threshold_metric,
        threshold_value=load.threshold_value,
        threshold_source=load.threshold_source,
        missing_thresholds=list(load.missing),
        sport=load.sport,
    )
