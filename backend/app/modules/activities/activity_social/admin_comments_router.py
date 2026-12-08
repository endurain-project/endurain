"""Admin API endpoints for the comments one user wrote, served under ``/users/{user_id}/activity-comments``."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Security, status

import core.dependencies as core_dependencies
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_social.service as activity_social_service
import modules.auth.dependencies as auth_dependencies
import modules.auth.schema as auth_schema

router = APIRouter()


@router.get(
    "/{user_id}/activity-comments",
    response_model=activity_social_schema.UserActivityCommentPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activity-comments:read"])],
)
def list_activity_comments_user(
    user_id: core_dependencies.UuidId,
    db: core_dependencies.DbSession,
    cursor: Annotated[str | None, Query()] = None,
    num_records: Annotated[int | None, Query(ge=1, le=core_pagination.MAX_NUM_RECORDS)] = None,
) -> activity_social_schema.UserActivityCommentPage:
    """Return one page of every comment a user wrote, on any activity, newest first.

    Comments by an inactive account are included. The page is empty when the user wrote none or does not exist.
    """
    return activity_social_service.list_user_comments(
        user_id, cursor, num_records or core_pagination.DEFAULT_NUM_RECORDS, db
    )


@router.post(
    "/{user_id}/activity-comments/{comment_id}/delete",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activity-comments:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_activity_comment_user(
    request: Request,
    user_id: core_dependencies.UuidId,
    comment_id: core_dependencies.UuidId,
    body: auth_schema.StepUpRequest,
    verify_step_up: auth_dependencies.StepUpVerifierDep,
    db: core_dependencies.DbSession,
) -> None:
    """Delete a comment a user wrote, on any activity.

    Needs the administrator's own step-up verification in `step_up`. Not found when the comment does not exist or
    the user did not write it. The deletion is recorded in the audit trail.
    """
    activity_social_service.delete_user_comment(user_id, comment_id, body.step_up, verify_step_up, db)
