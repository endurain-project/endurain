"""Settle activities' calories: estimate those their source did not record and add up the multisport activities.

Settling is idempotent and reads only stored values, so every trigger runs the same work: a created activity, an edit
of its time, a change to its owner's birthdate, sex or weight, and the daily sweep that catches what an event missed.
An activity whose estimate did not change is not written.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import jasil.orm as jasil_orm
from sqlalchemy.orm import Session

import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_calories.estimation as estimation
import modules.health.health_weight.integration_service as health_weight_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)

_SEX_BY_GENDER = {users_schema.Gender.MALE: estimation.Sex.MALE, users_schema.Gender.FEMALE: estimation.Sex.FEMALE}

#: The calories of an activity and the method that gave them, ``(None, None)`` for none.
type _Calories = tuple[int | None, activity_constants.CaloriesMethod | None]


@dataclass(frozen=True)
class _Owner:
    """What estimating reads of an activity's owner.

    Attributes:
        birthdate: The owner's birthdate, ``None`` when they gave none.
        sex: The owner's sex, ``None`` when it is unspecified.
        weights: The owner's weights by date, oldest first.
    """

    birthdate: date | None
    sex: estimation.Sex | None
    weights: tuple[tuple[date, float], ...]

    def body_on(self, day: date) -> estimation.Body:
        """Return the owner as they were on a day.

        Args:
            day: The activity's local date.

        Returns:
            The owner's weight, age and sex that day.
        """
        return estimation.Body(
            weight_kg=estimation.weight_on(self.weights, day),
            age=estimation.age_on(self.birthdate, day),
            sex=self.sex,
        )


def _load_owner(user_id: uuid.UUID, db: Session) -> _Owner | None:
    """Read what estimating needs of a user, or ``None`` when the user is gone."""
    user = users_integration.get_user(user_id, db)
    if user is None:
        return None
    weights = sorted(
        (record.date, record.weight_kg)
        for record in health_weight_integration.list_health_weight(user_id, db)
        if record.date is not None and record.weight_kg is not None
    )
    return _Owner(user.birthdate, _SEX_BY_GENDER.get(users_schema.Gender(user.gender)), tuple(weights))


def _changed_calories(
    owner: _Owner, activities: Sequence[activity_contracts.CaloriesInputs]
) -> dict[uuid.UUID, _Calories]:
    """Estimate each activity's calories and keep the estimates that differ from what it holds.

    Args:
        owner: The activities' owner.
        activities: Activities whose calories are not recorded.

    Returns:
        The new calories of each activity whose calories change.
    """
    changed: dict[uuid.UUID, _Calories] = {}
    for activity in activities:
        estimate = estimation.estimate(
            activity_type=activity.activity_type,
            active_seconds=activity.active_seconds,
            average_power=activity.average_power,
            average_hr=activity.average_hr,
            body=owner.body_on(activity.local_date),
        )
        calories: _Calories = (estimate.calories, estimate.method) if estimate is not None else (None, None)
        if calories != (activity.calories, activity.calories_method):
            changed[activity.id] = calories
    return changed


def estimate_for(
    user_id: uuid.UUID,
    *,
    activity_type: activity_constants.ActivityType,
    active_seconds: float | None,
    average_power: int | None,
    average_hr: int | None,
    local_date: date,
    db: Session,
) -> estimation.Estimate | None:
    """Return the calories an activity with these inputs would be given, writing nothing.

    For a caller that has not stored the activity, or has not stored the values it is about to take: the same
    owner's weight, age and sex the settlement reads, and the same first method that applies.

    Args:
        user_id: The owner whose body the estimate is made for.
        activity_type: The activity's type.
        active_seconds: Its active (timer) time.
        average_power: Its average power in watts.
        average_hr: Its average heart rate in bpm.
        local_date: The day it starts on, in its own timezone.
        db: Database session.

    Returns:
        The estimate, or ``None`` when no method applies or the owner is gone.
    """
    owner = _load_owner(user_id, db)
    if owner is None:
        return None
    return estimation.estimate(
        activity_type=activity_type,
        active_seconds=active_seconds,
        average_power=average_power,
        average_hr=average_hr,
        body=owner.body_on(local_date),
    )


def stage_activity_calories(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> None:
    """Stage the calories of one activity, estimated when its source recorded none; the caller commits.

    Args:
        activity_id: The activity.
        user_id: Its owner.
        db: Database session.
    """
    owner = _load_owner(user_id, db)
    if owner is None:
        return
    activities = activity_integration.list_calorie_inputs(user_id, db, activity_ids=[activity_id])
    activity_integration.write_calories(user_id, _changed_calories(owner, activities), db)
    logger.debug("Staged an activity's calories", extra=core_logger.context(activity_id=activity_id))


def stage_settle_activity(
    activity_id: uuid.UUID, user_id: uuid.UUID, parent_activity_id: uuid.UUID | None, db: Session
) -> None:
    """Stage the calories of an activity and of the multisport activity it is a leg of; the caller commits.

    Args:
        activity_id: The activity.
        user_id: Its owner.
        parent_activity_id: The multisport activity it is a leg of, ``None`` when it is none.
        db: Database session.
    """
    stage_activity_calories(activity_id, user_id, db)
    parent_ids = [activity_id] if parent_activity_id is None else [activity_id, parent_activity_id]
    activity_integration.add_up_multisport_calories(user_id, db, parent_ids=parent_ids)


def settle_activity(
    activity_id: uuid.UUID, user_id: uuid.UUID, parent_activity_id: uuid.UUID | None, db: Session
) -> None:
    """Settle the calories of a created or an edited activity and of the multisport activity it is a leg of.

    Args:
        activity_id: The created or edited activity.
        user_id: Its owner.
        parent_activity_id: The multisport activity it is a leg of, ``None`` when it is none.
        db: Database session.
    """
    stage_settle_activity(activity_id, user_id, parent_activity_id, db)
    db.commit()
    logger.debug("Settled a created activity's calories", extra=core_logger.context(activity_id=activity_id))


def settle_user(
    user_id: uuid.UUID, db: Session, *, start_date: date | None = None, end_date: date | None = None
) -> int:
    """Settle the calories of a user's activities, a page at a time, then add up their multisport activities.

    Args:
        user_id: The owner.
        db: Database session.
        start_date: Settle only activities that started on or after this local date.
        end_date: Settle only activities that started before this local date.

    Returns:
        The number of activities whose calories changed, multisport ones excepted.
    """
    owner = _load_owner(user_id, db)
    if owner is None:
        return 0
    changed = 0
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_calorie_inputs(
            user_id, db, after_id=after_id, start_date=start_date, end_date=end_date
        ),
        lambda activity: activity.id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        values = _changed_calories(owner, page)
        activity_integration.write_calories(user_id, values, db)
        db.commit()
        changed += len(values)
    activity_integration.add_up_multisport_calories(user_id, db)
    db.commit()
    logger.debug("Settled a user's calories", extra=core_logger.context(user_id=user_id, changed=changed))
    return changed


def _days_weighed_by(weights: Sequence[tuple[date, float]], day: date) -> tuple[date | None, date | None]:
    """Return the activity days whose weight is the one recorded on a day, or was until it changed.

    An activity takes the latest weight on or before its day, else the earliest one, so a record moves the activities
    from its day up to the next record's, and also every activity before it when no record is earlier.

    Args:
        weights: The owner's weights by date, oldest first, as they are now.
        day: The date whose record was created, changed or deleted.

    Returns:
        The first day, ``None`` for every day before, and the day after the last, ``None`` for every day after.
    """
    start = day if any(weighed < day for weighed, _kg in weights) else None
    end = next((weighed for weighed, _kg in weights if weighed > day), None)
    return start, end


def settle_after_weight_change(user_id: uuid.UUID, dates: Sequence[date], db: Session) -> int:
    """Settle the calories of the activities whose weight a change to the owner's weight records moved.

    Args:
        user_id: The owner.
        dates: The dates whose record was created, changed or deleted.
        db: Database session.

    Returns:
        The number of activities whose calories changed, multisport ones excepted.
    """
    owner = _load_owner(user_id, db)
    if owner is None:
        return 0
    changed = 0
    for day in dates:
        start_date, end_date = _days_weighed_by(owner.weights, day)
        changed += settle_user(user_id, db, start_date=start_date, end_date=end_date)
    return changed


def sweep(db: Session) -> int:
    """Settle the calories of every user's activities.

    Reconciliation net for the calorie subscribers, and the estimate of the activities stored before estimates
    existed: it reaches an activity whose event was missed, one restored from an archive, one a better source or a
    reprocess left without calories, and one whose owner's body changed while no event said so. A user whose settling
    fails is rolled back and logged, and the sweep moves on to the next; the next sweep tries them again. A database
    out of reach stops the sweep, as every later user would fail too.

    Args:
        db: Database session.

    Returns:
        The number of activities whose calories changed, multisport ones excepted.
    """
    changed = 0
    for owners in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_activity_owner_ids(db, after_id=after_id),
        lambda user_id: user_id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        for user_id in owners:
            try:
                changed += settle_user(user_id, db)
            except Exception as err:
                db.rollback()
                if jasil_orm.is_database_unavailable(err):
                    raise
                logger.warning(
                    "Could not settle a user's calories; the sweep moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id),
                )
    extra = core_logger.context(changed=changed)
    if changed:
        logger.info("Calorie sweep complete", extra=extra)
    else:
        logger.debug("Calorie sweep complete", extra=extra)
    return changed
