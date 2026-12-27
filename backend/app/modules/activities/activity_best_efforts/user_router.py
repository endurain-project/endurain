"""Authenticated routes for the records of a user and the best efforts behind them."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Security

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_best_efforts.constants as activity_best_efforts_constants
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_best_efforts.service as activity_best_efforts_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.get(
    "/{user_id}/records",
    response_model=activity_best_efforts_schema.UserRecordsRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_user_records(
    request: Request,
    user_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    sport: Annotated[activity_best_efforts_constants.RecordSport, Query(description="The sport of the records")],
) -> activity_best_efforts_schema.UserRecordsRead:
    """Return a user's records for one sport: the three best efforts of each record, best first.

    Only the activities you may see count, and one hidden from everyone counts for nobody. For another user, an
    activity that hides what a record ranks is left out of that record. Records are over all time.
    """
    return activity_best_efforts_service.read_user_records(user_id, token_user_id, db, sport=sport)


@router.get(
    "/{user_id}/best-efforts",
    response_model=activity_best_efforts_schema.BestEffortHistoryPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def list_user_best_efforts(
    request: Request,
    user_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    record_type: Annotated[activity_constants.RecordType, Query(description="The record")],
    cursor: Annotated[str | None, Query(description="`next_cursor` of the page before")] = None,
    num_records: Annotated[
        int | None,
        Query(ge=1, le=core_pagination.MAX_NUM_RECORDS, description="Number of efforts per page"),
    ] = None,
) -> activity_best_efforts_schema.BestEffortHistoryPage:
    """Return every effort of a user for one record, newest activity first, a page at a time.

    Activities older than the days the user's account sees in activity detail are left out, for every caller. For
    another user, only the activities you may see are listed, without the ones that hide what the record ranks or
    their start time.
    """
    return activity_best_efforts_service.list_user_best_efforts(
        user_id,
        token_user_id,
        db,
        record_type=record_type,
        cursor=cursor,
        num_records=num_records or core_pagination.DEFAULT_NUM_RECORDS,
    )
