"""Authenticated routes for activity lengths."""

from fastapi import APIRouter, Security

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_lengths.service as activity_lengths_service
import modules.auth.dependencies as auth_dependencies

router = APIRouter()


@router.get(
    "/lengths",
    response_model=activity_lengths_schema.ActivityLengthsPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def list_activity_lengths(
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    page: core_pagination.ChildPage,
) -> activity_lengths_schema.ActivityLengthsPage:
    """Return one page of the activity's lengths, with the matching total."""
    return activity_lengths_service.list_activity_lengths(
        activity_id,
        token_user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
    )
