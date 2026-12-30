"""Routes for signed-in users' views of another user's profile."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Security

import core.date_range as core_date_range
import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.users.users_profile.schema as profile_schema
import modules.users.users_profile.service as profile_service

router = APIRouter()


@router.get(
    "/{user_id}/overview",
    response_model=profile_schema.UserProfileOverviewRead,
    dependencies=[
        Security(
            auth_dependencies.check_scopes,
            scopes=["users:read", "activities:read", "followers:read"],
        )
    ],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_user_profile_overview(
    request: Request,
    user_id: core_dependencies.UuidId,
    requester_user_id: auth_dependencies.CurrentUserId,
    clock: core_dependencies.PlatformClock,
    db: core_dependencies.DbSession,
    anchor_date: Annotated[
        core_date_range.WindowDate | None,
        Query(
            alias="date",
            description="The viewer's local calendar date for current-week and current-month values.",
        ),
    ] = None,
) -> profile_schema.UserProfileOverviewRead:
    """Return the public profile and summary values the profile page displays."""
    return profile_service.get_user_profile_overview(
        user_id,
        requester_user_id,
        db,
        now=clock.now(),
        anchor_date=anchor_date,
    )
