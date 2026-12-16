"""The training thresholds surface other modules may call."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.service as training_thresholds_service
import modules.users.users_profile.contracts as users_profile_contracts


def effective_threshold(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: str | None,
    on_date: date,
    db: Session,
) -> training_thresholds_contracts.ResolvedThreshold | None:
    """Return a threshold in force on a date and where it came from: entered, measured or estimated.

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


def profile_section() -> users_profile_contracts.ProfileArchiveSection:
    """Return the training thresholds' section of a profile export and import.

    Returns:
        The section, which archives every threshold value and restores them, or the max heart rate of an
        archive from before v0.23.
    """
    return users_profile_contracts.ProfileArchiveSection(
        key=training_thresholds_constants.PROFILE_SECTION_KEY,
        export=training_thresholds_service.export_profile_section,
        restore=training_thresholds_service.restore_profile_section,
    )
