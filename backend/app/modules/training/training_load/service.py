"""Training load: settle each activity's effort, and compute loads, fitness, fatigue and form from it.

Only what depends on the activity alone, its effort, is stored. A load is computed when read, from the effort, the
activity's summary and the thresholds in force on the activity's day, so back-dating a threshold changes the loads it
covers.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.date_range as core_date_range
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.contracts as training_load_contracts
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.maths as training_load_maths
import modules.training.training_load.schema as training_load_schema
import modules.training.training_thresholds.constants as thresholds_constants
import modules.training.training_thresholds.contracts as thresholds_contracts
import modules.training.training_thresholds.integration_service as thresholds_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)

_METRIC = thresholds_constants.ThresholdMetric

#: The sports whose load is measured by heart rate before any other method.
type _HeartRateFirst = Collection[thresholds_constants.TrainingSport]

#: A method's result: the load and the intensity factor, ``None`` when its inputs cannot give a load.
type _Result = tuple[float, float | None] | None


@dataclass(frozen=True)
class _Candidate:
    """A load method whose data an activity has.

    Attributes:
        method: The method.
        metrics: The thresholds it needs, the one the load is measured against first.
        compute: Gives the result from the values of ``metrics``.
    """

    method: training_load_constants.TrainingLoadMethod
    metrics: tuple[_METRIC, ...]
    compute: Callable[[Mapping[_METRIC, float]], _Result]


def settle_effort(activity_id: uuid.UUID, db: Session) -> bool:
    """Store the effort of an activity from its samples, or delete it when the activity has no samples.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        ``True`` when an effort row was written, empty when the samples hold no effort; ``False`` when the activity is
        gone, has no owner or is multisport (a parent has no load of its own), or has no samples.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if (
        activity is None
        or activity.user_id is None
        or activity.activity_type is activity_constants.ActivityType.MULTISPORT
    ):
        return False
    effort = activity_streams_integration.training_effort_of(activity, db)
    if effort is None:
        training_load_crud.delete_effort(activity_id, db)
    else:
        training_load_crud.upsert_effort(activity_id, activity.user_id, effort, db)
    db.commit()
    logger.debug("Settled an activity's training effort", extra=core_logger.context(activity_id=activity_id))
    return effort is not None


def activity_load(user_id: uuid.UUID, activity_id: uuid.UUID, db: Session) -> training_load_contracts.ActivityLoad:
    """Compute the training load of one of a user's activities.

    A multisport activity has the sum of the loads of its legs and nothing else.

    Args:
        user_id: The requester, who must own the activity.
        activity_id: The activity.
        db: Database session.

    Returns:
        The load, the method and threshold that gave it, and the thresholds whose absence leaves it without one.

    Raises:
        NotFoundError: If the activity does not exist or belongs to someone else.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id != user_id:
        raise core_exceptions.NotFoundError("Activity not found")
    if activity.activity_type is not activity_constants.ActivityType.MULTISPORT:
        loads = _loads_of(user_id, [activity_id], db)
        if not loads:
            raise core_exceptions.NotFoundError("Activity not found")
        return loads[0]
    leg_ids = activity_integration.get_leg_ids_by_parent([activity_id], db).get(activity_id, [])
    legs = [leg.load for leg in _loads_of(user_id, leg_ids, db) if leg.load is not None]
    return training_load_contracts.ActivityLoad(
        load=sum(legs) if legs else None,
        intensity=None,
        method=None,
        threshold_metric=None,
        threshold_value=None,
        threshold_source=None,
        missing=(),
    )


def get_settings(user_id: uuid.UUID, db: Session) -> training_load_schema.TrainingLoadSettingsRead:
    """Return how a user's training load is measured.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The settings.

    Raises:
        NotFoundError: If the user has no settings.
    """
    return training_load_crud.get_settings(user_id, db)


def update_settings(
    user_id: uuid.UUID, data: training_load_schema.TrainingLoadSettingsUpdate, db: Session, *, if_match: str
) -> training_load_schema.TrainingLoadSettingsRead:
    """Replace how a user's training load is measured, and commit.

    Loads are computed when read, so the change applies to every activity at once.

    Args:
        user_id: The user.
        data: The new settings.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings.

    Raises:
        NotFoundError: If the user has no settings.
        PreconditionFailedError: If the settings changed since the client read them.
    """
    with core_etag.refuse_stale_write(
        db,
        "training load settings",
        lambda: training_load_crud.settings_exist(user_id, db),
        "Training load settings not found",
    ):
        updated = training_load_crud.update_settings(user_id, data, db, if_match=if_match)
        db.commit()
    logger.info("Updated the training load settings", extra=core_logger.context(user_id=user_id))
    return updated


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the training load settings of a profile archive over the ones the account has.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        The number of settings staged.
    """
    staged = 0
    for archived in records:
        try:
            data = training_load_schema.TrainingLoadSettingsUpdate.model_validate(
                {"heart_rate_first_sports": archived.get("heart_rate_first_sports")}
            )
        except ValidationError:
            logger.warning("Skipped invalid training load settings")
            continue
        # A system writer (the profile importer), so it names no version.
        training_load_crud.update_settings(user_id, data, db, if_match="*")
        staged += 1
    return staged


def load_series(
    user_id: uuid.UUID, date_range: core_date_range.DateRange, db: Session
) -> list[training_load_contracts.DayValues]:
    """Compute the load, fitness, fatigue and form of each day of a window.

    Fitness and fatigue are averages over the user's whole history, so a window shows the values of the full series.

    Args:
        user_id: The athlete.
        date_range: The window; it ends on the user's local today and spans 90 days unless it says otherwise.
        db: Database session.

    Returns:
        One entry per day of the window, oldest first.

    Raises:
        InvalidInputError: If the window ends after the user's local today, starts after it ends, or spans more than
            1096 days.
    """
    today = users_integration.local_today(user_id, db)
    end = date_range.end_date or today
    start = date_range.start_date or end - timedelta(days=training_load_constants.DEFAULT_WINDOW_DAYS - 1)
    if end > today:
        raise core_exceptions.InvalidInputError("The window must not end in the future")
    if start > end:
        raise core_exceptions.InvalidInputError("The window must not start after it ends")
    if (end - start).days + 1 > training_load_constants.MAX_WINDOW_DAYS:
        raise core_exceptions.InvalidInputError(
            f"The window must not span more than {training_load_constants.MAX_WINDOW_DAYS} days"
        )
    timeline = thresholds_integration.threshold_timeline(user_id, None, end, db)
    k = _hrss_exponent(user_id, db)
    heart_rate_first = training_load_crud.get_settings(user_id, db).heart_rate_first_sports
    daily: dict[date, float] = {}
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_training_load_inputs(user_id, db, after_id=after_id, end_date=end),
        lambda inputs: inputs.id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        efforts = training_load_crud.get_efforts([inputs.id for inputs in page], db)
        for inputs in page:
            load = _load_of(inputs, efforts.get(inputs.id), timeline, k, heart_rate_first).load
            if load is not None:
                daily[inputs.local_date] = daily.get(inputs.local_date, 0.0) + load
    first_day = min((day for day, load in daily.items() if load > 0), default=start)
    return training_load_maths.daily_series(daily, first_day, start, end)


def _hrss_exponent(user_id: uuid.UUID, db: Session) -> float:
    """Return the heart rate stress exponent of a user: the women's for a woman, the men's for anyone else.

    Raises:
        NotFoundError: If the user does not exist.
    """
    user = users_integration.require_user(user_id, db)
    if users_schema.Gender(user.gender) is users_schema.Gender.FEMALE:
        return training_load_constants.HRSS_K_FEMALE
    return training_load_constants.HRSS_K_MALE


def _loads_of(
    user_id: uuid.UUID, activity_ids: Collection[uuid.UUID], db: Session
) -> list[training_load_contracts.ActivityLoad]:
    """Compute the loads of stand-alone activities or legs, in the order they started on.

    Args:
        user_id: The owner.
        activity_ids: The activities; one that is not a stand-alone activity or a leg is left out.
        db: Database session.

    Returns:
        The load of each activity found.
    """
    inputs = activity_integration.list_training_load_inputs(user_id, db, activity_ids=activity_ids)
    if not inputs:
        return []
    efforts = training_load_crud.get_efforts([found.id for found in inputs], db)
    days = [found.local_date for found in inputs]
    timeline = thresholds_integration.threshold_timeline(user_id, min(days), max(days), db)
    k = _hrss_exponent(user_id, db)
    heart_rate_first = training_load_crud.get_settings(user_id, db).heart_rate_first_sports
    return [_load_of(found, efforts.get(found.id), timeline, k, heart_rate_first) for found in inputs]


def _sport_of(activity_type: activity_constants.ActivityType) -> thresholds_constants.TrainingSport | None:
    """Return the sport of an activity type, ``None`` for a type that belongs to no sport."""
    sport = activity_constants.SPORT_BY_ACTIVITY_TYPE.get(activity_type.stored)
    return None if sport is None else thresholds_constants.TrainingSport(sport)


def _candidates(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    sport: thresholds_constants.TrainingSport | None,
    k: float,
    heart_rate_first: _HeartRateFirst,
) -> list[_Candidate]:
    """Return the methods whose data an activity has, in priority order.

    The order is power, swim, pace, heart rate, or heart rate before the others for a sport in ``heart_rate_first``.

    Args:
        inputs: What the activity's summary says.
        effort: What its samples say, ``None`` when they say nothing.
        sport: Its sport.
        k: The heart rate stress exponent of its owner.
        heart_rate_first: The sports its owner measures by heart rate first.

    Returns:
        The candidates; each is a method the activity could be measured by, if the thresholds exist.
    """
    seconds = inputs.active_seconds or 0.0
    candidates: list[_Candidate] = []
    power = inputs.normalized_power
    # A method applies only to the sports its threshold is recorded for, so it never names one the athlete cannot enter.
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.FTP] and power is not None and power > 0 and seconds > 0:
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.POWER,
                (_METRIC.FTP,),
                lambda values: training_load_maths.power_load(seconds, power, values[_METRIC.FTP]),
            )
        )
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.CSS] and inputs.distance > 0:
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.SWIM,
                (_METRIC.CSS,),
                lambda values: training_load_maths.swim_load(seconds, inputs.distance, values[_METRIC.CSS]),
            )
        )
    speed = _speed_of(inputs, effort)
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.THRESHOLD_PACE] and speed is not None and seconds > 0:
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.PACE,
                (_METRIC.THRESHOLD_PACE,),
                lambda values: training_load_maths.pace_load(seconds, speed, values[_METRIC.THRESHOLD_PACE]),
            )
        )
    heart_rate = _heart_rate_method(inputs, effort, seconds, k)
    if heart_rate is not None:
        candidates.insert(0 if sport in heart_rate_first else len(candidates), heart_rate)
    return candidates


def _speed_of(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
) -> float | None:
    """Return the speed a pace load measures: the grade-adjusted one of the samples, else distance over active time."""
    if effort is not None and effort.graded_speed is not None:
        return effort.graded_speed
    seconds = inputs.active_seconds or 0.0
    return inputs.distance / seconds if inputs.distance > 0 and seconds > 0 else None


def _heart_rate_method(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    seconds: float,
    k: float,
) -> _Candidate | None:
    """Return the heart rate method when the activity has a heart-rate histogram, or an average with active time."""
    metrics = (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)
    method = training_load_constants.TrainingLoadMethod.HEART_RATE
    if effort is not None and effort.hr_min_bpm is not None and effort.hr_seconds is not None:
        hr_min_bpm, hr_seconds = effort.hr_min_bpm, effort.hr_seconds
        return _Candidate(
            method,
            metrics,
            lambda values: training_load_maths.hrss_from_histogram(
                hr_min_bpm,
                hr_seconds,
                values[_METRIC.RESTING_HR],
                values[_METRIC.MAX_HR],
                values[_METRIC.THRESHOLD_HR],
                k,
            ),
        )
    average_hr = inputs.average_hr
    if average_hr is not None and seconds > 0:
        return _Candidate(
            method,
            metrics,
            lambda values: training_load_maths.hrss_from_average(
                seconds,
                average_hr,
                values[_METRIC.RESTING_HR],
                values[_METRIC.MAX_HR],
                values[_METRIC.THRESHOLD_HR],
                k,
            ),
        )
    return None


def _load_of(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    timeline: thresholds_contracts.ThresholdTimeline,
    k: float,
    heart_rate_first: _HeartRateFirst = (),
) -> training_load_contracts.ActivityLoad:
    """Compute the load of a stand-alone activity or a leg by the first method whose data and thresholds exist.

    The methods run in the order of :func:`_candidates`. When none applies, the load is ``None`` and
    ``missing`` names the thresholds that the methods with data lacked, in method order; a threshold that resolves
    but cannot be used (a threshold heart rate not above the resting one) is not missing.

    Args:
        inputs: What the activity's summary says.
        effort: What its samples say, ``None`` when they say nothing.
        timeline: The athlete's thresholds.
        k: The heart rate stress exponent of the athlete.
        heart_rate_first: The sports the athlete measures by heart rate first.

    Returns:
        The load.
    """
    sport = _sport_of(inputs.activity_type)
    missing: list[_METRIC] = []
    for candidate in _candidates(inputs, effort, sport, k, heart_rate_first):
        resolved = {
            metric: found
            for metric in candidate.metrics
            if (found := timeline.resolve(metric, sport, inputs.local_date)) is not None
        }
        lacking = [metric for metric in candidate.metrics if metric not in resolved]
        if lacking:
            missing.extend(metric for metric in lacking if metric not in missing)
            continue
        result = candidate.compute({metric: found.value for metric, found in resolved.items()})
        if result is None:
            continue
        threshold = resolved[candidate.metrics[0]]
        return training_load_contracts.ActivityLoad(
            load=result[0],
            intensity=result[1],
            method=candidate.method,
            threshold_metric=candidate.metrics[0],
            threshold_value=threshold.value,
            threshold_source=threshold.source,
            missing=(),
        )
    return training_load_contracts.ActivityLoad(None, None, None, None, None, None, tuple(missing))
