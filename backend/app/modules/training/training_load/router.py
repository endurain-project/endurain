"""Training load API endpoints."""

import uuid

from fastapi import APIRouter, Request, Response, Security

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.etag as core_etag
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.training.training_load.contracts as training_load_contracts
import modules.training.training_load.schema as training_load_schema
import modules.training.training_load.service as training_load_service

# Define the API router
router = APIRouter()


def _activity_load_read(
    activity_id: uuid.UUID, load: training_load_contracts.ActivityLoad
) -> training_load_schema.ActivityTrainingLoadRead:
    """Return the response shape of an activity's load.

    Args:
        activity_id: The activity.
        load: Its load.

    Returns:
        The load as it is served.
    """
    return training_load_schema.ActivityTrainingLoadRead(
        activity_id=activity_id,
        detail_locked=load.detail_locked,
        load=load.load,
        intensity_factor=load.intensity,
        method=load.method,
        threshold_metric=load.threshold_metric,
        threshold_value=load.threshold_value,
        threshold_source=load.threshold_source,
        missing_thresholds=list(load.missing),
    )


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

    The window is a range of local dates; the last 90 days when no window is given. The days older than the ones your
    account sees in activity detail are left out, up to `locked_through`; the others keep their values.
    `by_type` splits the load of a day between the types of its activities.
    `week` compares the 7 days before the last day of the window with the weeks before them, and `trend` follows the
    long-term average of the daily load over 28 days. Neither depends on the first day of the window. `week` is
    withheld when it reads a day older than the ones your account sees in activity detail, and `trend` when the day its
    numbers compare with is one: `detail_locked` is then true and the other values are `null`. A `trend` that is null
    for any other reason keeps `detail_locked` false.
    """
    series = training_load_service.load_series(token_user_id, date_range, db)
    return training_load_schema.TrainingLoadSeriesRead(
        start_date=series.start_date,
        end_date=series.end_date,
        days=[training_load_schema.TrainingLoadDayRead.model_validate(day) for day in series.days],
        updating=series.updating,
        locked_through=series.locked_through,
        detail_days=series.detail_days,
        week=training_load_schema.TrainingWeekLoadRead.model_validate(series.week),
        trend=training_load_schema.TrainingLoadTrendRead.model_validate(series.trend),
    )


@router.get(
    "/activities",
    response_model=training_load_schema.ActivityTrainingLoadPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def list_activity_training_loads(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ListPage,
    date_range: core_date_range.DateRangeQuery,
) -> training_load_schema.ActivityTrainingLoadPage:
    """List the training loads of the authenticated user's activities, newest first, with the matching total.

    They are the activities `GET /activities` lists for the same dates, and each item is what
    `GET /training/load/activities/{activity_id}` answers.
    """
    loads, total = training_load_service.page_activity_loads(token_user_id, page, date_range, db)
    return training_load_schema.ActivityTrainingLoadPage.build(
        [_activity_load_read(activity_id, load) for activity_id, load in loads.items()],
        total,
        page.page_number,
        page.num_records,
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

    When no method measures the activity, the thresholds that would measure it are listed, whether its load is then
    estimated or there is none. With `detail_locked` true the activity is older than the days your account sees in
    detail, and every other value is `null`.
    """
    return _activity_load_read(activity_id, training_load_service.activity_load(token_user_id, activity_id, db))


@router.get(
    "/settings",
    response_model=training_load_schema.TrainingLoadSettingsRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
def get_training_load_settings(
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> training_load_schema.TrainingLoadSettingsRead:
    """Retrieve how the authenticated user's training load is measured.

    The settings name the sports measured by heart rate first, among the sports that have another method.
    """
    settings = training_load_service.get_settings(token_user_id, db)
    core_etag.set_etag(response, settings.version)
    return settings


@router.put(
    "/settings",
    response_model=training_load_schema.TrainingLoadSettingsRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def update_training_load_settings(
    request: Request,
    settings: training_load_schema.TrainingLoadSettingsUpdate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> training_load_schema.TrainingLoadSettingsRead:
    """Replace how the authenticated user's training load is measured.

    Only a sport that has another method than heart rate is accepted. Loads are computed when read, so the change
    applies to every activity at once.
    """
    updated = training_load_service.update_settings(token_user_id, settings, db, if_match=if_match)
    core_etag.set_etag(response, updated.version)
    return updated
