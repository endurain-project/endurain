"""Whether the detail of an activity is outside the days its owner's account sees in detail.

An administrator can limit how many days back an account's activity detail is served. The age of an activity is counted
in whole UTC days from the start it is stored with, never from the start a viewer reads: the owner may hide that one,
and an exact cutoff would give it away. A leg takes the start of its multisport activity, so both open and close
together. Only what sends detail to a user asks here; the calculations read every sample whatever its age.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, time, timedelta

from sqlalchemy.orm import Session

import modules.activities.activity.crud as activity_crud
import modules.users.users.integration_service as users_integration


def get_detail_days(user_id: uuid.UUID, db: Session) -> int | None:
    """Return the detail window of an account.

    Args:
        user_id: The account.
        db: Database session.

    Returns:
        How many days back the account sees detail, or ``None`` when nothing limits it.
    """
    return users_integration.get_account_limits(user_id, db).activity_detail_days


def is_outside(start: datetime, detail_days: int | None) -> bool:
    """Return whether an activity's start is outside a detail window.

    Args:
        start: The activity's stored start.
        detail_days: How many days back detail is seen, or ``None`` without a limit.

    Returns:
        True when the activity is older than the window.
    """
    if detail_days is None:
        return False
    return datetime.now(UTC).date() - start.astimezone(UTC).date() > timedelta(days=detail_days)


def first_open_instant(detail_days: int | None) -> datetime | None:
    """Return the earliest start that is inside a detail window, for a query that filters many activities.

    The rule of :func:`is_outside` as a bound on the start: an activity is inside exactly when it started at or after
    the returned instant.

    Args:
        detail_days: How many days back detail is seen, or ``None`` without a limit.

    Returns:
        The start of the first UTC day served, or ``None`` without a limit.
    """
    if detail_days is None:
        return None
    return datetime.combine(datetime.now(UTC).date() - timedelta(days=detail_days), time.min, tzinfo=UTC)


def _days_when_outside(user_id: uuid.UUID, start: datetime, db: Session) -> int | None:
    """Return the detail window of an account when a start is outside it.

    Args:
        user_id: The activity's owner.
        start: The activity's stored start.
        db: Database session.

    Returns:
        How many days back the account sees detail, or ``None`` when the start is within them or nothing limits the
        account.
    """
    days = get_detail_days(user_id, db)
    return days if is_outside(start, days) else None


def get_locked_detail_days(activity_id: uuid.UUID, db: Session) -> int | None:
    """Return the detail window an activity is outside of.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        How many days back its owner's account sees detail when the activity is older, or ``None`` when its detail is
        served. Only the owner may read the number: it bounds a start the owner may hide.
    """
    recorded = activity_crud.list_owners_and_starts([activity_id], db).get(activity_id)
    return None if recorded is None else _days_when_outside(*recorded, db)


def list_locked_activity_ids(activity_ids: Collection[uuid.UUID], db: Session) -> set[uuid.UUID]:
    """Return which of several activities are outside the detail window of their owner.

    Args:
        activity_ids: The activities.
        db: Database session.

    Returns:
        The ids of those whose detail is not served.
    """
    recorded = activity_crud.list_owners_and_starts(activity_ids, db)
    limits = users_integration.list_account_limits({owner_id for owner_id, _ in recorded.values()}, db)
    return {
        activity_id
        for activity_id, (owner_id, start) in recorded.items()
        if is_outside(start, limits[owner_id].activity_detail_days)
    }


def is_original_file_locked(activity_id: uuid.UUID, db: Session) -> bool:
    """Return whether the original file of an activity holds an activity outside its owner's detail window.

    One file can hold several activities, and it is sent whole.

    Args:
        activity_id: An activity with an original file.
        db: Database session.

    Returns:
        True when any activity of the file is outside the window.
    """
    recorded = activity_crud.get_owner_and_earliest_start_in_file(activity_id, db)
    return recorded is not None and _days_when_outside(*recorded, db) is not None
