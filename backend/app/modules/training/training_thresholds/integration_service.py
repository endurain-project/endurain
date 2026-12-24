"""The training thresholds surface other modules may call."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy.orm import Session

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.estimates as training_thresholds_estimates
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_thresholds.service as training_thresholds_service
import modules.users.users_profile.contracts as users_profile_contracts


def effective_threshold(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: str | None,
    on_date: date,
    db: Session,
) -> training_thresholds_contracts.ResolvedThreshold | None:
    """Return a threshold in force on a date and where it came from: entered, detected, measured or estimated.

    Args:
        user_id: The athlete.
        metric: The threshold.
        sport: A sport of ``ACTIVITY_TYPES_BY_SPORT``, or ``None`` for the value for all sports.
        on_date: The local date, such as the day of an activity.
        db: Database session.

    Returns:
        The value and its source, or ``None`` when none is known.
    """
    return training_thresholds_service.effective_threshold(
        user_id,
        metric,
        training_thresholds_constants.TrainingSport(sport) if sport is not None else None,
        on_date,
        db,
    )


def threshold_timeline(
    user_id: uuid.UUID, first_day: date | None, last_day: date, db: Session
) -> training_thresholds_contracts.ThresholdTimeline:
    """Load the athlete's thresholds once, to resolve them on many dates and sports without further queries.

    Args:
        user_id: The athlete.
        first_day: The first date that will be resolved, or ``None`` for every date up to ``last_day``.
        last_day: The last date that will be resolved.
        db: Database session.

    Returns:
        The timeline; its ``resolve`` answers as ``effective_threshold`` does for any date in the range.
    """
    return training_thresholds_service.load_timeline(user_id, first_day, last_day, db)


def estimate_max_hr(birthdate: date, on_date: date) -> int:
    """Return the ``220 - age`` max heart rate estimate on a date.

    With no value in force, the threshold detection records a max heart rate only above it, so a first easy activity
    does not set one lower than the estimate it would replace.

    Args:
        birthdate: The athlete's date of birth.
        on_date: The date to take the age on.

    Returns:
        The estimated max heart rate, in bpm.
    """
    return training_thresholds_estimates.estimate_max_hr(birthdate, on_date)


def aged_heart_rate(value: int, measured_on: date, on_date: date) -> float:
    """Return what a heart rate measured on a day is worth on another, as it declines with age.

    The threshold detection compares a new measure with the aged value.

    Args:
        value: The heart rate measured, in bpm.
        measured_on: The day it was measured.
        on_date: The day to age it to; a day before the measurement leaves it unchanged.

    Returns:
        The unrounded heart rate, in bpm.
    """
    return training_thresholds_estimates.aged_heart_rate(value, measured_on, on_date)


def lock_user_thresholds(user_id: uuid.UUID, db: Session) -> None:
    """Lock the athlete's threshold values until the caller's transaction ends.

    The detection takes it before it reads the entered values, so a value the athlete records meanwhile waits
    for the detected values to be stored, and then deletes the ones it overrides.

    Args:
        user_id: The athlete.
        db: Database session.
    """
    training_thresholds_crud.lock_user_thresholds(user_id, db)


def list_entered_thresholds(user_id: uuid.UUID, db: Session) -> list[training_thresholds_schema.TrainingThresholdRead]:
    """Return the threshold values the athlete entered, leaving out the detected ones.

    Args:
        user_id: The athlete.
        db: Database session.

    Returns:
        The entered values.
    """
    return training_thresholds_crud.list_entered_thresholds(user_id, db)


def replace_detected_thresholds(
    user_id: uuid.UUID, detected: Sequence[training_thresholds_contracts.DetectedThreshold], db: Session
) -> int:
    """Stage the athlete's detected threshold values so they are exactly the given ones.

    Stages ``training_thresholds.detected_changed`` when a value changed. The caller commits.

    Args:
        user_id: The athlete.
        detected: The detected values the athlete should have.
        db: Database session.

    Returns:
        How many values were inserted, updated or deleted.

    Raises:
        ConflictError: If a detected value is on a date for which the athlete entered a value for the same
            threshold and sport.
    """
    return training_thresholds_service.replace_detected_thresholds(user_id, detected, db)


def profile_section() -> users_profile_contracts.ProfileArchiveSection:
    """Return the training thresholds' section of a profile export and import.

    Returns:
        The section, which archives every threshold value and restores them.
    """
    return users_profile_contracts.ProfileArchiveSection(
        key=training_thresholds_constants.PROFILE_SECTION_KEY,
        export=training_thresholds_service.export_profile_section,
        restore=training_thresholds_service.restore_profile_section,
    )
