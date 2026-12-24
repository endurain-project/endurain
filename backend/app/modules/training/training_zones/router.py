"""Training zones API endpoints."""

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
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.schema as training_zones_schema
import modules.training.training_zones.service as training_zones_service

# Define the API router
router = APIRouter()


@router.get(
    "",
    response_model=training_zones_schema.TrainingZoneSetPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
def list_training_zone_sets(
    token_user_id: auth_dependencies.CurrentUserId,
    page: core_pagination.ListPage,
    db: core_dependencies.DbSession,
    kind: Annotated[
        training_zones_constants.ZoneKind | None,
        Query(description="Filter by kind of zones"),
    ] = None,
) -> training_zones_schema.TrainingZoneSetPage:
    """Retrieve one page of the authenticated user's saved zone sets, optionally for one kind of zones."""
    return training_zones_service.list_zone_sets(token_user_id, page, db, kind)


@router.get(
    "/effective",
    response_model=training_zones_schema.TrainingZonesEffectiveRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def get_effective_training_zones(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sport: Annotated[
        training_thresholds_constants.TrainingSport | None,
        Query(description="Sport the zones are in force for; the zones for all sports when omitted"),
    ] = None,
    on_date: Annotated[
        core_types.QueryDate | None,
        Query(alias="date", description="Local date the zones are in force on; today when omitted"),
    ] = None,
) -> training_zones_schema.TrainingZonesEffectiveRead:
    """Retrieve the heart-rate, power and pace zones in force for the authenticated user on a date and sport.

    Each kind is the user's saved set or, without one, the default, and says which. The edges are in bpm, watts or
    metres per second, ascending, and are null when a threshold the method needs is unknown on the date. A kind
    is null when no set and no default applies, such as pace zones without a sport or for swimming without a set.
    """
    return training_zones_service.effective_zones(token_user_id, sport, on_date, db)


@router.get(
    "/{zone_set_id}",
    response_model=training_zones_schema.TrainingZoneSetRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:read"])],
)
def get_training_zone_set(
    zone_set_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> training_zones_schema.TrainingZoneSetRead:
    """Retrieve one of the authenticated user's zone sets; its ``ETag`` is the version for ``If-Match``."""
    zone_set = training_zones_service.get_zone_set(token_user_id, zone_set_id, db)
    core_etag.set_etag(response, zone_set.version)
    return zone_set


@router.post(
    "",
    response_model=training_zones_schema.TrainingZoneSetRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"]), core_idempotency.Idempotent],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def create_training_zone_set(
    request: Request,
    zone_set: training_zones_schema.TrainingZoneSetCreate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> training_zones_schema.TrainingZoneSetRead:
    """Save a set of zones for the authenticated user, for one kind and sport.

    The user has one set per kind and sport, and a second one answers 409. A set for all sports applies to the
    sports with none of their own, for heart rate and power. Without a set the default zones apply.
    """
    created = training_zones_service.create_zone_set(token_user_id, zone_set, db)
    core_location.set_location(response, request, "get_training_zone_set", zone_set_id=created.id)
    core_etag.set_etag(response, created.version)
    return created


@router.put(
    "/{zone_set_id}",
    response_model=training_zones_schema.TrainingZoneSetRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def replace_training_zone_set(
    request: Request,
    zone_set_id: core_dependencies.UuidId,
    zone_set: training_zones_schema.TrainingZoneSetReplace,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> training_zones_schema.TrainingZoneSetRead:
    """Replace the method and the edges of one of the authenticated user's zone sets.

    Both fields are required. The kind and the sport of a set cannot change: delete it and save a new one. A method
    or edges that do not fit the set's kind and sport answer 400.
    """
    replaced = training_zones_service.replace_zone_set(token_user_id, zone_set_id, zone_set, db, if_match=if_match)
    core_etag.set_etag(response, replaced.version)
    return replaced


@router.delete(
    "/{zone_set_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["training:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_training_zone_set(
    request: Request,
    zone_set_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    if_match: core_dependencies.IfMatch,
    db: core_dependencies.DbSession,
) -> None:
    """Delete one of the authenticated user's zone sets, so the default zones apply again."""
    training_zones_service.delete_zone_set(token_user_id, zone_set_id, db, if_match=if_match)
