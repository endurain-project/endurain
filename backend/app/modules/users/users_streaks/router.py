"""Weekly streak API endpoints."""

from fastapi import APIRouter, Request, Response, Security

import core.dependencies as core_dependencies
import core.etag as core_etag
import core.rate_limit as core_rate_limit
import modules.auth.dependencies as auth_dependencies
import modules.users.users_streaks.schema as streaks_schema
import modules.users.users_streaks.service as streaks_service

router = APIRouter()


@router.get(
    "/streak",
    response_model=streaks_schema.UserStreakRead | None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.EXPENSIVE_READ)
def read_profile_streak(
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    clock: core_dependencies.PlatformClock,
    db: core_dependencies.DbSession,
) -> streaks_schema.UserStreakRead | None:
    """Return the authenticated user's weekly streak, or null while it is off.

    The streak is the number of weeks in a row that reached the user's weekly target, which counts days with an
    activity or activities. The answer has the current and the longest streak, the progress of the current week and
    the last 12 weeks.
    """
    return streaks_service.read_own_streak(token_user_id, db, now=clock.now())


@router.get(
    "/streak-settings",
    response_model=streaks_schema.UserStreakSettingsRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account"])],
)
def read_profile_streak_settings(
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
) -> streaks_schema.UserStreakSettingsRead:
    """Return what a week needs to keep the authenticated user's streak, and whether they keep one."""
    settings = streaks_service.get_settings(token_user_id, db)
    core_etag.set_etag(response, settings.version)
    return settings


@router.put(
    "/streak-settings",
    response_model=streaks_schema.UserStreakSettingsRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.WRITE)
def edit_profile_streak_settings(
    request: Request,
    settings: streaks_schema.UserStreakSettingsUpdate,
    token_user_id: auth_dependencies.CurrentUserId,
    db: core_dependencies.DbSession,
    response: Response,
    if_match: core_dependencies.IfMatch,
) -> streaks_schema.UserStreakSettingsRead:
    """Replace what a week needs to keep the authenticated user's streak.

    The streak is off until `enabled` is set. The new settings apply to past weeks too. An empty list of activity
    types counts every type.
    """
    updated = streaks_service.edit_settings(token_user_id, settings, db, if_match=if_match)
    core_etag.set_etag(response, updated.version)
    return updated
