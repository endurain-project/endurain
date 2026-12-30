"""The training zones surface other modules may call."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.contracts as training_zones_contracts
import modules.training.training_zones.service as training_zones_service
import modules.users.users_profile.contracts as users_profile_contracts


def profile_section() -> users_profile_contracts.ProfileArchiveSection:
    """Return the training zones' section of a profile export and import.

    Returns:
        The section, which archives every zone set and restores them.
    """
    return users_profile_contracts.ProfileArchiveSection(
        key=training_zones_constants.PROFILE_SECTION_KEY,
        export=training_zones_service.export_profile_section,
        restore=training_zones_service.restore_profile_section,
    )


def zones_in_force(
    user_id: uuid.UUID,
    sport: str | None,
    on_date: date,
    db: Session,
) -> training_zones_contracts.ZonesInForce:
    """Return the zones in force for an athlete, a sport and a day, as absolute edges.

    Args:
        user_id: The athlete.
        sport: A sport of ``ACTIVITY_TYPES_BY_SPORT``, or ``None`` for the zones for all sports.
        on_date: The local date, such as the day of an activity.
        db: Database session.

    Returns:
        Per kind, the method and edges, or ``None`` when there are none: no set and no default applies, or a
        threshold the method needs is unknown on the day.
    """
    return training_zones_service.zones_in_force(
        user_id,
        training_thresholds_constants.TrainingSport(sport) if sport is not None else None,
        on_date,
        db,
    )
