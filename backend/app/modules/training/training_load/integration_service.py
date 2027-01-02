"""The operations other modules may call on the training load settings and the training efforts.

The writes stage; the caller owns the unit of work and commits.
"""

import uuid
from collections.abc import Collection

from sqlalchemy.orm import Session

import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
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


def create_computation(user_id: uuid.UUID, db: Session) -> None:
    """Stage the row that says a new user's stored daily loads are current.

    Args:
        user_id: The user.
        db: Database session.
    """
    training_load_crud.create_computation(user_id, db)


def get_current_efforts(
    activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_streams_contracts.TrainingEffort]:
    """Return current-version efforts whose samples stamp and trim bounds still match their activities.

    Performs no access check: which activities the caller may read is decided before this is reached.

    Args:
        activity_ids: The activities to read, already scoped to the caller.
        db: Database session.

    Returns:
        The efforts by activity; an activity whose effort is missing, old or computed from different inputs is absent.
    """
    ids = list(activity_ids)
    trim_windows = activity_integration.get_trim_windows(ids, db)
    return training_load_crud.get_current_efforts(ids, db, trim_windows=trim_windows)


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
