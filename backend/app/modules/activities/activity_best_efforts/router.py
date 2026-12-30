"""Authenticated routes for the best efforts of an activity."""

from fastapi import APIRouter, Security

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_best_efforts.service as activity_best_efforts_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.get(
    "/best-efforts",
    response_model=activity_best_efforts_schema.ActivityBestEffortsPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def list_activity_best_efforts(
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_best_efforts_schema.ActivityBestEffortsPage:
    """Return one page of the activity's best efforts, with the matching total.

    A best effort is the fastest time over a distance or the highest mean power over a window within the activity. The
    longest-distance and most-elevation records are listed too when the activity took a place in them. Places are as
    of when the activity was done and count only the activities you may see, so they can differ between viewers. An
    activity older than the days its owner's account sees in detail answers an empty page, with `detail_locked` true
    when it has any.
    """
    return activity_best_efforts_service.list_activity_best_efforts(
        activity_id,
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
    )
