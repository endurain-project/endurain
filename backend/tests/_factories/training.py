"""Training thresholds as the application stores them, for tests on the real database."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.schema as training_thresholds_schema


def make_threshold(
    db: Session, user_id: uuid.UUID, **overrides: object
) -> training_thresholds_schema.TrainingThresholdRead:
    """Stage a threshold value through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The value's owner.
        **overrides: Field values of ``TrainingThresholdCreate``, replacing the defaults of a max heart rate of 190
            for all sports, effective 1 January 2024.

    Returns:
        The staged value.
    """
    values: dict[str, object] = {"metric": "max_hr", "sport": None, "value": 190, "effective_from": date(2024, 1, 1)}
    values.update(overrides)
    return training_thresholds_crud.create_threshold(
        user_id, training_thresholds_schema.TrainingThresholdCreate.model_validate(values), db
    )
