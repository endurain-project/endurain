"""The operations other modules may call on the training load settings.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid

from sqlalchemy.orm import Session

import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.schema as training_load_schema
import modules.training.training_load.service as training_load_service
import modules.users.users_profile.contracts as users_profile_contracts


def create_settings(user_id: uuid.UUID, db: Session) -> training_load_schema.TrainingLoadSettingsRead:
    """Stage the default training load settings of a new user.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The staged settings.
    """
    return training_load_crud.create_settings(user_id, db)


def _export_settings(user_id: uuid.UUID, db: Session) -> list[training_load_schema.TrainingLoadSettingsRead]:
    """Return a user's settings as the one-record list an archive carries."""
    return [training_load_crud.get_settings(user_id, db)]


def profile_section() -> users_profile_contracts.ProfileRecordsSection:
    """Return the training load settings' section of a profile export and import.

    Returns:
        The section, which exports a user's settings and replaces the ones the account has with the archived ones.
    """
    return users_profile_contracts.ProfileRecordsSection(
        key=training_load_constants.PROFILE_SECTION_KEY,
        export=_export_settings,
        restore=training_load_service.restore_profile_records,
    )
