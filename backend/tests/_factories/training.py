"""Training thresholds and efforts as the application stores them, for tests on the real database."""

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
import modules.training.training_load.crud as training_load_crud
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


def make_effort(
    db: Session,
    activity: activity_schema.ActivityRead,
    *,
    hr_min_bpm: int | None = 150,
    hr_seconds: tuple[float, ...] | None = (3600.0,),
    graded_speed: float | None = 3.0,
) -> activity_streams_contracts.TrainingEffort:
    """Stage the training effort of an activity through the module's upsert function (flushed, not committed).

    Args:
        db: Database session.
        activity: The activity the effort belongs to.
        hr_min_bpm: The lowest bpm of the histogram; the default histogram is an hour at 150 bpm.
        hr_seconds: The seconds held at each bpm from ``hr_min_bpm`` up.
        graded_speed: The grade-adjusted moving speed in m/s.

    Returns:
        The staged effort, stamped with the stamp of the activity's samples as they are stored now, so it is current;
        it has no stamp when the activity has no samples.
    """
    samples = activity_streams_models.ActivitySamples
    effort = activity_streams_contracts.TrainingEffort(
        hr_min_bpm=hr_min_bpm,
        hr_seconds=hr_seconds,
        graded_speed=graded_speed,
        samples_stored_at=db.scalar(select(samples.stored_at).where(samples.activity_id == activity.id)),
    )
    training_load_crud.upsert_effort(activity.id, activity.user_id, effort, db)
    db.flush()
    return effort
