"""Training thresholds, efforts and zone sets as the application stores them, for tests on the real database."""

import uuid
from datetime import date

import jasil.runtime as platform_runtime
from sqlalchemy import select
from sqlalchemy.orm import Session

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.recompute_claim_store as training_load_recompute_claim_store
import modules.training.training_load.service as training_load_service
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_zones.crud as training_zones_crud
import modules.training.training_zones.schema as training_zones_schema
from tests._factories.activities import make_activity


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
    normalized_graded_speed: float | None = 3.0,
    moving_seconds: float | None = None,
    hr_graded_meters: tuple[float, ...] | None = None,
    hr_moving_seconds: tuple[float, ...] | None = None,
    recorded_seconds: float | None = None,
    hr_rejected: bool = False,
) -> activity_streams_contracts.TrainingEffort:
    """Stage the training effort of an activity through the module's upsert function (flushed, not committed).

    Args:
        db: Database session.
        activity: The activity the effort belongs to.
        hr_min_bpm: The lowest bpm of the histogram; the default histogram is an hour at 150 bpm.
        hr_seconds: The seconds held at each bpm from ``hr_min_bpm`` up.
        normalized_graded_speed: The normalized grade-adjusted moving speed in m/s.
        moving_seconds: The moving time it covers; when not given, an hour with a speed, or ``None`` without one.
        hr_graded_meters: The grade-adjusted meters covered at each bpm of ``hr_seconds``.
        hr_moving_seconds: The seconds ``hr_graded_meters`` were covered in; both are given or neither.
        recorded_seconds: The time the samples hold; when not given, the sum of ``hr_seconds``, a recording whose every
            second has a heart rate, or ``None`` without a histogram.
        hr_rejected: Whether the cleaning refused the samples' heart rate.

    Returns:
        The staged effort, stamped with the stamp of the activity's samples as they are stored now, so it is current;
        it has no stamp when the activity has no samples.
    """
    if recorded_seconds is None and hr_seconds is not None:
        recorded_seconds = sum(hr_seconds)
    if moving_seconds is None and normalized_graded_speed is not None:
        moving_seconds = 3600.0
    samples = activity_streams_models.ActivitySamples
    effort = activity_streams_contracts.TrainingEffort(
        hr_min_bpm=hr_min_bpm,
        hr_seconds=hr_seconds,
        normalized_graded_speed=normalized_graded_speed,
        moving_seconds=moving_seconds,
        hr_graded_meters=hr_graded_meters,
        hr_moving_seconds=hr_moving_seconds,
        recorded_seconds=recorded_seconds,
        hr_rejected=hr_rejected,
        samples_stored_at=db.scalar(select(samples.stored_at).where(samples.activity_id == activity.id)),
    )
    training_load_crud.upsert_effort(activity.id, activity.user_id, effort, db)
    db.flush()
    return effort


def make_zone_set(db: Session, user_id: uuid.UUID, **overrides: object) -> training_zones_schema.TrainingZoneSetRead:
    """Stage a zone set through the module's create function (flushed, not committed).

    Args:
        db: Database session.
        user_id: The set's owner.
        **overrides: Field values of ``TrainingZoneSetCreate``, replacing the defaults of heart-rate zones for all
            sports as a percentage of the max heart rate, with edges at 55, 65, 75 and 85.

    Returns:
        The staged set.
    """
    values: dict[str, object] = {
        "kind": "heart_rate",
        "sport": None,
        "method": "percent_max_hr",
        "edges_percent": [55, 65, 75, 85],
    }
    values.update(overrides)
    return training_zones_crud.create_zone_set(
        user_id, training_zones_schema.TrainingZoneSetCreate.model_validate(values), db
    )


def make_detected_threshold(
    db: Session,
    user_id: uuid.UUID,
    *,
    metric: training_thresholds_constants.ThresholdMetric = training_thresholds_constants.ThresholdMetric.THRESHOLD_HR,
    sport: training_thresholds_constants.TrainingSport | None = training_thresholds_constants.TrainingSport.RUN,
    value: int = 170,
    effective_from: date = date(2024, 1, 1),
    activity_id: uuid.UUID | None = None,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Stage a detected threshold value next to the user's other detected values (flushed, not committed).

    The value is staged through ``replace_detected``, which keeps exactly the values it is given, so the user's
    stored detected values are passed along with the new one.

    Args:
        db: Database session.
        user_id: The value's owner.
        metric: Which threshold; a threshold heart rate by default.
        sport: The sport, or ``None`` for all sports; running by default.
        value: The value, in the metric's unit.
        effective_from: The day it took effect.
        activity_id: The activity it was detected from; a new activity of the user when not given.

    Returns:
        The staged value.
    """
    detected = training_thresholds_contracts.DetectedThreshold(
        metric=metric,
        sport=sport,
        value=value,
        effective_from=effective_from,
        activity_id=activity_id if activity_id is not None else make_activity(db, user_id).id,
    )
    kept = [
        training_thresholds_contracts.DetectedThreshold(
            metric=row.metric,
            sport=row.sport,
            value=row.value,
            effective_from=row.effective_from,
            activity_id=row.activity_id,
        )
        for row in training_thresholds_crud.list_thresholds(user_id, db)
        if row.source == training_thresholds_constants.ThresholdSource.DETECTED and row.activity_id is not None
    ]
    kept = [row for row in kept if (row.metric, row.sport, row.effective_from) != (metric, sport, effective_from)]
    training_thresholds_crud.replace_detected(user_id, [*kept, detected], db)
    return next(
        row
        for row in training_thresholds_crud.list_thresholds(user_id, db)
        if (row.metric, row.sport, row.effective_from) == (metric, sport, effective_from)
    )


def recompute_loads(db: Session, user_id: uuid.UUID) -> None:
    """Request and run the recompute of a user's stored daily loads, as the events of a change do; commits.

    Args:
        db: Database session.
        user_id: The user whose activities, thresholds or settings the test changed.
    """
    training_load_service.request_recompute(user_id, db)
    claims = training_load_recompute_claim_store.RecomputeClaimStore(platform_runtime.get_active_platform().state)
    training_load_service.recompute(user_id, claims, db)
