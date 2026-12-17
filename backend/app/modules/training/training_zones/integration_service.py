"""The training zones surface other modules may call."""

import modules.training.training_zones.constants as training_zones_constants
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
