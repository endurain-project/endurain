"""Application logic for the weekly streak and its settings.

A streak is calculated from the activities whenever it is read and never stored, so a changed setting, an imported
activity or a deleted one applies to past weeks at once.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.calendar as core_calendar
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.integration_service as activities_integration
import modules.users.users.integration_service as users_integration
import modules.users.users_privacy_settings.integration_service as users_privacy_settings_integration
import modules.users.users_streaks.constants as streaks_constants
import modules.users.users_streaks.crud as streaks_crud
import modules.users.users_streaks.schema as streaks_schema
import modules.users.users_streaks.utils as streaks_utils

logger = core_logger.get_logger(__name__)


def get_settings(user_id: uuid.UUID, db: Session) -> streaks_schema.UserStreakSettingsRead:
    """Return what a week needs to keep a user's streak.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The settings.

    Raises:
        NotFoundError: If the user has no settings.
    """
    settings = streaks_crud.get_by_user_id(user_id, db)
    if settings is None:
        raise core_exceptions.NotFoundError("Streak settings not found")
    return settings


def edit_settings(
    user_id: uuid.UUID, settings: streaks_schema.UserStreakSettingsUpdate, db: Session, *, if_match: str
) -> streaks_schema.UserStreakSettingsRead:
    """Replace what a week needs to keep a user's streak, and commit.

    Args:
        user_id: The user.
        settings: The new settings.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings.

    Raises:
        NotFoundError: If the user has no settings.
        PreconditionFailedError: If the settings changed since the client read them.
    """
    with core_etag.refuse_stale_write(
        db,
        "streak settings",
        lambda: streaks_crud.get_by_user_id(user_id, db) is not None,
        "Streak settings not found",
    ):
        updated = streaks_crud.edit_settings(user_id, settings, db, if_match=if_match)
        db.commit()
    logger.info("Updated the streak settings", extra=core_logger.context(user_id=user_id))
    return updated


def read_own_streak(user_id: uuid.UUID, db: Session, *, now: datetime) -> streaks_schema.UserStreakRead | None:
    """Return a user's own weekly streak.

    Args:
        user_id: The user.
        db: Database session.
        now: The current time; an activity that starts later does not count.

    Returns:
        The streak over all of the user's activities, or None when the user keeps no streak.

    Raises:
        NotFoundError: If the user has no streak settings.
    """
    return _calculate(user_id, user_id, db, now=now)


def read_streak(
    user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session, *, now: datetime
) -> streaks_schema.UserStreakRead | None:
    """Return a user's weekly streak as a viewer of their profile may see it.

    Does not check that the owner's account is active: the caller reads the public profile first, which does.

    Args:
        user_id: The streak's owner.
        requester_user_id: The authenticated viewer.
        db: Database session.
        now: The current time; an activity that starts later does not count.

    Returns:
        The streak over the activities the viewer may see, or None when the owner keeps no streak or does not share
        it.

    Raises:
        NotFoundError: If the owner has no streak settings.
    """
    if user_id != requester_user_id:
        privacy_settings = users_privacy_settings_integration.get_privacy_settings(user_id, db)
        if privacy_settings is None or not privacy_settings.streak_shared:
            return None
    return _calculate(user_id, requester_user_id, db, now=now)


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: dict[str, dict[uuid.UUID, uuid.UUID]], db: Session
) -> int:
    """Stage the streak settings of a profile archive over the ones the account has.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        The number of settings staged.
    """
    staged = 0
    for archived in records:
        try:
            settings = streaks_schema.UserStreakSettingsUpdate.model_validate(
                {
                    name: archived[name]
                    for name in streaks_schema.UserStreakSettingsUpdate.model_fields
                    if name in archived
                }
            )
        except ValidationError:
            logger.warning("Skipped invalid streak settings")
            continue
        # A system writer (the profile importer), so it names no version.
        streaks_crud.edit_settings(user_id, settings, db, if_match="*")
        staged += 1
    return staged


def _calculate(
    user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session, *, now: datetime
) -> streaks_schema.UserStreakRead | None:
    """Calculate a user's streak from the activities the requester may see, or return None when it is off."""
    settings = get_settings(user_id, db)
    if not settings.enabled:
        return None
    user = users_integration.require_user(user_id, db)
    weeks = activities_integration.count_weekly_activity(
        user_id,
        requester_user_id,
        db,
        first_weekday_index=core_calendar.get_weekday_index(user.first_day_of_week),
        activity_types=settings.activity_types,
        started_by=now,
    )
    counts_days = settings.target_unit is streaks_constants.StreakTargetUnit.DAYS
    counts = {week.week_start: week.active_day_count if counts_days else week.activity_count for week in weeks}
    today = users_integration.local_today(user_id, db)
    owner_week = core_calendar.get_week_start(today, user.first_day_of_week)
    # An activity started in a timezone ahead of the owner's may already be in the week after the owner's.
    current_week = max([owner_week, *counts])
    active_days = activities_integration.list_active_days(
        user_id,
        requester_user_id,
        db,
        start_date=current_week,
        end_date=current_week + timedelta(days=streaks_constants.DAYS_PER_WEEK - 1),
        activity_types=settings.activity_types,
        started_by=now,
    )
    return streaks_utils.calculate_weekly_streak(
        counts,
        current_week,
        active_days=active_days,
        today=today,
        target_unit=settings.target_unit,
        min_per_week=settings.min_per_week,
    )
