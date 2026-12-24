"""Training thresholds API endpoints."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, Security, status

import core.dependencies as core_dependencies
import core.etag as core_etag
import core.idempotency as core_idempotency
import core.location as core_location
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import core.types as core_types
import modules.auth.dependencies as auth_dependencies
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_thresholds.service as training_thresholds_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=training_thresholds_schema.TrainingThresholdPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
def list_training_thresholds(
    token_user_id: auth_dependencies.CurrentUserId,
    page: core_pagination.ListPage,
    db: core_dependencies.DbSession,
    metric: Annotated[
        training_thresholds_constants.ThresholdMetric | None,
        Query(description="Filter by threshold metric"),
    ] = None,
) -> training_thresholds_schema.TrainingThresholdPage:
    """Retrieve one page of the authenticated user's recorded threshold values, optionally for one metric."""
    return training_thresholds_service.list_thresholds(token_user_id, page, db, metric)


@router.get(
    "/effective",
    response_model=training_thresholds_schema.TrainingThresholdsEffectiveRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def get_effective_training_thresholds(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sport: Annotated[
        training_thresholds_constants.TrainingSport | None,
        Query(description="Sport the values are in force for; the values for all sports when omitted"),
    ] = None,
    on_date: Annotated[
        core_types.QueryDate | None,
        Query(alias="date", description="Local date the values are in force on; today when omitted"),
    ] = None,
) -> training_thresholds_schema.TrainingThresholdsEffectiveRead:
    """Retrieve every threshold in force for the authenticated user on a date and sport.

    Each value says where it came from: entered by the user, detected from the user's activities, measured from
    sleep records or estimated from age.
    """
    return training_thresholds_service.effective_thresholds(token_user_id, sport, on_date, db)


@router.get(
    "/{threshold_id}",
    response_model=training_thresholds_schema.TrainingThresholdRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
def get_training_threshold(
    threshold_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Retrieve one of the authenticated user's threshold values; its ``ETag`` is the version for ``If-Match``.

    A value says whether it was entered or detected from an activity, and names that activity.
    """
    threshold = training_thresholds_service.get_threshold(token_user_id, threshold_id, db)
    core_etag.set_etag(response, threshold.version)
    return threshold


@router.post(
    "",
    response_model=training_thresholds_schema.TrainingThresholdRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"]), core_idempotency.Idempotent],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def create_training_threshold(
    request: Request,
    threshold: training_thresholds_schema.TrainingThresholdCreate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Record a threshold value for the authenticated user.

    The detected values it overrides, those of the same threshold and sport (of every sport for a value for all
    sports) dated on or after it, are deleted.
    """
    created = training_thresholds_service.create_threshold(token_user_id, threshold, db)
    core_location.set_location(response, request, "get_training_threshold", threshold_id=created.id)
    core_etag.set_etag(response, created.version)
    return created


@router.patch(
    "/{threshold_id}",
    response_model=training_thresholds_schema.TrainingThresholdRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_training_threshold(
    request: Request,
    threshold_id: core_dependencies.UuidId,
    threshold: training_thresholds_schema.TrainingThresholdUpdate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Edit the value or the start date of one of the authenticated user's entered threshold values.

    A value detected from an activity cannot be edited and answers 409; record your own value instead. Moving the date
    of a value deletes the detected values on or after the new date that it now overrides.
    """
    updated = training_thresholds_service.update_threshold(
        token_user_id, threshold_id, threshold, db, if_match=if_match
    )
    core_etag.set_etag(response, updated.version)
    return updated


@router.delete(
    "/{threshold_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_training_threshold(
    request: Request,
    threshold_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    if_match: core_dependencies.IfMatch,
    db: core_dependencies.DbSession,
) -> None:
    """Delete one of the authenticated user's entered threshold values.

    A value detected from an activity cannot be deleted and answers 409; record your own value instead.
    """
    training_thresholds_service.delete_threshold(token_user_id, threshold_id, db, if_match=if_match)
