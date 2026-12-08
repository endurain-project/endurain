"""API routes for kudos and comments on an activity.

Thin HTTP adapter: who may give kudos or comment, the block rule and who may see the givers live in
:mod:`modules.activities.activity_social.service`.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, Security, status

import core.dependencies as core_dependencies
import core.idempotency as core_idempotency
import core.location as core_location
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.activities.activity.dependencies as activity_dependencies
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_social.service as activity_social_service
import modules.auth.dependencies as auth_dependencies

# Define the API router
router = APIRouter()


@router.get(
    "/kudos",
    response_model=activity_social_schema.ActivityKudosPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def list_activity_kudos(
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    cursor: Annotated[str | None, Query()] = None,
    num_records: Annotated[int | None, Query(ge=1, le=core_pagination.MAX_NUM_RECORDS)] = None,
) -> activity_social_schema.ActivityKudosPage:
    """Return one page of the users who gave kudos to an activity, newest first.

    Only the activity's owner and the owner's accepted followers see who gave kudos. The page is empty for everyone
    else, and when the activity is not readable by the caller.
    """
    return activity_social_service.list_kudos(
        activity_id, token_user_id, cursor, num_records or core_pagination.DEFAULT_NUM_RECORDS, db
    )


@router.post(
    "/kudos",
    response_model=activity_social_schema.ActivityKudosRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Security(auth_dependencies.check_scopes, scopes=["activity-interactions:write"]),
        core_idempotency.Idempotent,
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def give_activity_kudos(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> activity_social_schema.ActivityKudosRead:
    """Give kudos to an activity the caller may read.

    Not found when the activity is not readable by the caller or either user has blocked the other. Forbidden on the
    caller's own activity. Conflict when the caller already gave kudos to it.
    """
    created = activity_social_service.give_kudos(activity_id, token_user_id, db)
    core_location.set_location(response, request, "read_activity_kudos", activity_id=activity_id, kudos_id=created.id)
    return created


@router.get(
    "/kudos/{kudos_id}",
    response_model=activity_social_schema.ActivityKudosRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def read_activity_kudos(
    activity_id: activity_dependencies.ActivityId,
    kudos_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> activity_social_schema.ActivityKudosRead:
    """Return one kudos on an activity.

    Not found when the activity is not readable by the caller, the kudos does not exist, or it is another user's and
    the caller may not see who gave kudos. The caller can always read their own.
    """
    return activity_social_service.get_kudos(activity_id, kudos_id, token_user_id, db)


@router.delete(
    "/kudos/{kudos_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activity-interactions:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def remove_activity_kudos(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    kudos_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> None:
    """Take back the caller's own kudos.

    Not found when the kudos does not exist or is not the caller's.
    """
    activity_social_service.remove_kudos(activity_id, kudos_id, token_user_id, db)


@router.get(
    "/comments",
    response_model=activity_social_schema.ActivityCommentPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def list_activity_comments(
    activity_id: activity_dependencies.ActivityId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    cursor: Annotated[str | None, Query()] = None,
    num_records: Annotated[int | None, Query(ge=1, le=core_pagination.MAX_NUM_RECORDS)] = None,
) -> activity_social_schema.ActivityCommentPage:
    """Return one page of the comments on an activity, newest first.

    The page is empty when the activity is not readable by the caller. Comments by inactive accounts are left out.
    """
    return activity_social_service.list_comments(
        activity_id, token_user_id, cursor, num_records or core_pagination.DEFAULT_NUM_RECORDS, db
    )


@router.post(
    "/comments",
    response_model=activity_social_schema.ActivityCommentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Security(auth_dependencies.check_scopes, scopes=["activity-interactions:write"]),
        core_idempotency.Idempotent,
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def post_activity_comment(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    comment: activity_social_schema.ActivityCommentCreate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> activity_social_schema.ActivityCommentRead:
    """Post a plain-text comment on an activity the caller may read.

    Not found when the activity is not readable by the caller or either user has blocked the other. Conflict when the
    caller already has the most comments allowed on the activity.
    """
    created = activity_social_service.post_comment(activity_id, token_user_id, comment.body, db)
    core_location.set_location(
        response, request, "read_activity_comment", activity_id=activity_id, comment_id=created.id
    )
    return created


@router.get(
    "/comments/{comment_id}",
    response_model=activity_social_schema.ActivityCommentRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activities:read"])],
)
def read_activity_comment(
    activity_id: activity_dependencies.ActivityId,
    comment_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> activity_social_schema.ActivityCommentRead:
    """Return one comment on an activity.

    Not found when the activity is not readable by the caller, the comment does not exist, or its author is inactive.
    """
    return activity_social_service.get_comment(activity_id, comment_id, token_user_id, db)


@router.delete(
    "/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["activity-interactions:write"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def delete_activity_comment(
    request: Request,
    activity_id: activity_dependencies.ActivityId,
    comment_id: core_dependencies.UuidId,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
) -> None:
    """Delete a comment as its author or as the owner of the activity.

    Not found when the comment does not exist or the caller is neither its author nor the activity's owner. An owner
    deleting another user's comment is audited.
    """
    activity_social_service.delete_comment(activity_id, comment_id, token_user_id, db)
