"""Garmin Connect as a health provider: fetch body composition, daily steps and sleep, and map them to records.

The shared health sync asks for the days, stores what comes back and handles resume and rate limits
(:mod:`modules.health.health_ingestion`).
"""

import functools
import uuid
from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

from pydantic import ValidationError

import core.logger as core_logger
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_weight.contracts as health_weight_contracts
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.service as garmin_service

logger = core_logger.get_logger(__name__)


#: Garmin's activity level of a sleep stage, and the stage it is.
_STAGE_OF_LEVEL = {
    0: health_sleep_schema.SleepStageType.DEEP,
    1: health_sleep_schema.SleepStageType.LIGHT,
    2: health_sleep_schema.SleepStageType.REM,
    3: health_sleep_schema.SleepStageType.AWAKE,
}


def _whole(value: float | None) -> int | None:
    """Return ``value`` rounded to a whole number, or ``None`` when Garmin Connect sent none."""
    return round(value) if value is not None else None


def _tenths(value: float | None) -> float | None:
    """Return ``value`` with one decimal, or ``None`` when Garmin Connect sent none."""
    return round(float(value), 1) if value is not None else None


def _epoch_ms_to_utc(value: int | None) -> datetime | None:
    """Return the datetime a Garmin Connect millisecond epoch names, or ``None`` when it sent none."""
    return datetime.fromtimestamp(value / 1000, tz=UTC) if value else None


def _epoch_ms_to_clock(value: int | None) -> datetime | None:
    """Return the wall clock a Garmin Connect ``*TimestampLocal`` epoch holds, which is shifted by the UTC offset."""
    instant = _epoch_ms_to_utc(value)
    return instant.replace(tzinfo=None) if instant is not None else None


def _sleep_score(score: dict[str, Any] | None) -> health_sleep_schema.SleepScore | None:
    """Return the sleep score a Garmin Connect score entry names, or ``None`` when it names none.

    Args:
        score: One entry of the ``sleepScores`` payload.

    Returns:
        The score, or ``None`` when the entry is empty or its qualifier is unknown.
    """
    key = score.get("qualifierKey") if score else None
    return health_sleep_schema.SleepScore(key) if key in health_sleep_schema.SleepScore._value2member_map_ else None


def _fitting[
    RecordT: (
        health_sleep_contracts.HealthSleepImport,
        health_steps_contracts.HealthStepsImport,
        health_weight_contracts.HealthWeightImport,
    )
](schema: type[RecordT], values: Mapping[str, object]) -> RecordT | None:
    """Build a record from what Garmin Connect reports, without the readings Endurain does not take.

    A reading outside the bounds of its field is left out and the rest of the day is kept, so one bad reading costs
    neither the day nor the sync.

    Args:
        schema: The record to build.
        values: The day's values by field.

    Returns:
        The record, or ``None`` when what is left makes none.
    """
    try:
        return schema.model_validate(values)
    except ValidationError as err:
        refused = {str(error["loc"][0]) for error in err.errors() if error["loc"]}
    logger.warning(
        "Garmin Connect reported values that cannot be stored",
        extra=core_logger.context(record=schema.__name__, date=values.get("date"), fields=sorted(refused)),
    )
    try:
        record = schema.model_validate({name: value for name, value in values.items() if name not in refused})
    except ValidationError:
        return None
    return record if record.date is not None else None


def _last_weigh_ins(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the last weigh-in of each day, as a day has one record and the entries come in no promised order.

    Args:
        entries: The ``dateWeightList`` entries; one without a weight is left out.

    Returns:
        One entry per day.
    """
    last: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry["weight"] is None:
            continue
        listed = last.get(entry["calendarDate"])
        if listed is None or (entry.get("timestampGMT") or 0) > (listed.get("timestampGMT") or 0):
            last[entry["calendarDate"]] = entry
    return list(last.values())


def _build_weights(garmin_bc: dict[str, Any] | None) -> list[health_weight_contracts.HealthWeightImport]:
    """Build the weight of each day a Garmin Connect body composition payload has a weigh-in for.

    Args:
        garmin_bc: The payload.

    Returns:
        One record per day.
    """
    weights = []
    for bc in _last_weigh_ins((garmin_bc or {}).get("dateWeightList") or []):
        # A metabolic age outside 1-150 years is a bad reading
        metabolic_age = bc.get("metabolicAge")
        if metabolic_age is not None and (metabolic_age < 1 or metabolic_age > 150):
            metabolic_age = None
        weight = _fitting(
            health_weight_contracts.HealthWeightImport,
            {
                "date": bc["calendarDate"],
                "weight_kg": bc["weight"] / 1000,
                "bmi": bc["bmi"],
                "body_fat_percent": bc["bodyFat"],
                "body_water_percent": bc["bodyWater"],
                "bone_mass_kg": bc["boneMass"] / 1000 if bc["boneMass"] is not None else None,
                "muscle_mass_kg": bc["muscleMass"] / 1000 if bc["muscleMass"] is not None else None,
                "physique_rating": bc["physiqueRating"],
                "visceral_fat": bc["visceralFat"],
                "metabolic_age": metabolic_age,
            },
        )
        if weight is not None and weight.weight_kg is not None:
            weights.append(weight)
    return weights


def _build_steps(garmin_ds: list[dict[str, Any]] | None) -> list[health_steps_contracts.HealthStepsImport]:
    """Build the steps of each day Garmin Connect counts them for.

    Args:
        garmin_ds: The daily steps payload.

    Returns:
        One record per day.
    """
    days = (
        _fitting(health_steps_contracts.HealthStepsImport, {"date": ds["calendarDate"], "steps": ds["totalSteps"]})
        for ds in garmin_ds or []
        if ds["totalSteps"] is not None
    )
    return [day for day in days if day is not None and day.steps is not None]


def _parse_sleep_stages(sleep_levels: list[dict[str, Any]] | None) -> list[dict[str, object]]:
    """Build the sleep stages a Garmin Connect ``sleepLevels`` payload names.

    Args:
        sleep_levels: The payload's ``sleepLevels`` entries.

    Returns:
        The stages, skipping entries whose activity level is unknown or missing.
    """
    sleep_stages: list[dict[str, object]] = []
    for level in sleep_levels or []:
        stage_type = _STAGE_OF_LEVEL.get(level.get("activityLevel", -1))
        if stage_type is None:
            continue

        start_gmt_str = level.get("startGMT")
        end_gmt_str = level.get("endGMT")
        start_gmt = (
            datetime.strptime(start_gmt_str, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=UTC) if start_gmt_str else None
        )
        end_gmt = datetime.strptime(end_gmt_str, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=UTC) if end_gmt_str else None

        sleep_stages.append(
            {
                "stage_type": stage_type,
                "start_time_gmt": start_gmt,
                "end_time_gmt": end_gmt,
                "duration_seconds": int((end_gmt - start_gmt).total_seconds()) if start_gmt and end_gmt else None,
            }
        )
    return sleep_stages


def _overnight_hrv(value: float | None) -> float | None:
    """Return a night's average HRV in milliseconds, or ``None`` for the 0 of a night without one."""
    return value if value is not None and 1 <= value <= 300 else None


def _build_sleep(
    garmin_sleep: dict[str, Any], sleep_dto: dict[str, Any]
) -> health_sleep_contracts.HealthSleepImport | None:
    """Build the sleep record a day's Garmin Connect sleep payload describes.

    A field Garmin Connect sends no value for is left unset, so storing the record keeps the value a night already has:
    the two ways to link an account do not reach the same fields, and Garmin Connect drops some of old nights.

    Args:
        garmin_sleep: The whole sleep payload.
        sleep_dto: Its ``dailySleepDTO`` entry.

    Returns:
        The sleep record, or ``None`` when the night cannot be stored.
    """
    sleep_scores = sleep_dto.get("sleepScores") or {}
    overall = sleep_scores.get("overall") or {}
    hrv_status = garmin_sleep.get("hrvStatus")

    reported = {
        "date": sleep_dto["calendarDate"],
        "sleep_start_time_gmt": _epoch_ms_to_utc(sleep_dto.get("sleepStartTimestampGMT")),
        "sleep_end_time_gmt": _epoch_ms_to_utc(sleep_dto.get("sleepEndTimestampGMT")),
        "sleep_start_time_local": _epoch_ms_to_clock(sleep_dto.get("sleepStartTimestampLocal")),
        "sleep_end_time_local": _epoch_ms_to_clock(sleep_dto.get("sleepEndTimestampLocal")),
        "total_sleep_seconds": sleep_dto.get("sleepTimeSeconds"),
        "nap_time_seconds": sleep_dto.get("napTimeSeconds"),
        "unmeasurable_sleep_seconds": sleep_dto.get("unmeasurableSleepSeconds"),
        "deep_sleep_seconds": sleep_dto.get("deepSleepSeconds"),
        "light_sleep_seconds": sleep_dto.get("lightSleepSeconds"),
        "rem_sleep_seconds": sleep_dto.get("remSleepSeconds"),
        "awake_sleep_seconds": sleep_dto.get("awakeSleepSeconds"),
        "avg_heart_rate": _whole(sleep_dto.get("avgHeartRate")),
        "avg_spo2_percent": _tenths(sleep_dto.get("averageSpO2Value")),
        "lowest_spo2_percent": sleep_dto.get("lowestSpO2Value"),
        "highest_spo2_percent": sleep_dto.get("highestSpO2Value"),
        "avg_respiration": sleep_dto.get("averageRespirationValue"),
        "lowest_respiration": sleep_dto.get("lowestRespirationValue"),
        "highest_respiration": sleep_dto.get("highestRespirationValue"),
        "avg_stress_level": _whole(sleep_dto.get("avgSleepStress")),
        "awake_count": sleep_dto.get("awakeCount"),
        "sleep_score_overall": overall.get("value"),
        "sleep_score_duration": _sleep_score(sleep_scores.get("totalDuration")),
        "sleep_score_quality": _sleep_score(overall),
        "garminconnect_sleep_id": str(sleep_dto["id"]) if sleep_dto.get("id") else None,
        "sleep_stages": _parse_sleep_stages(garmin_sleep.get("sleepLevels")) or None,
        "hrv_status": (
            health_sleep_schema.HRVStatus(hrv_status)
            if hrv_status and hrv_status in health_sleep_schema.HRVStatus._value2member_map_
            else None
        ),
        "overnight_hrv_ms": _overnight_hrv(garmin_sleep.get("avgOvernightHrv")),
        "restless_moments_count": garmin_sleep.get("restlessMomentsCount"),
        "resting_heart_rate": garmin_sleep.get("restingHeartRate"),
        "avg_skin_temp_deviation": garmin_sleep.get("avgSkinTempDeviationC"),
        "awake_count_score": _sleep_score(sleep_scores.get("awakeCount")),
        "rem_percentage_score": _sleep_score(sleep_scores.get("remPercentage")),
        "deep_percentage_score": _sleep_score(sleep_scores.get("deepPercentage")),
        "light_percentage_score": _sleep_score(sleep_scores.get("lightPercentage")),
        "avg_sleep_stress": _whole(sleep_dto.get("avgSleepStress")),
        "sleep_stress_score": _sleep_score(sleep_scores.get("stress")),
    }
    return _fitting(
        health_sleep_contracts.HealthSleepImport,
        {name: value for name, value in reported.items() if value is not None},
    )


def _build_night(garmin_sleep: dict[str, Any] | None) -> health_sleep_contracts.HealthSleepImport | None:
    """Build the night of a day, if Garmin Connect has a sleep for it.

    A day with only a resting heart rate makes no night: the first source that has a record gives a day its value, so
    it would hide the night another source has.

    Args:
        garmin_sleep: The day's sleep payload.

    Returns:
        The day's record, or ``None`` for a day without sleep.
    """
    sleep_dto = garmin_sleep.get("dailySleepDTO") if garmin_sleep else None
    # For a date without sleep Garmin may answer a DTO whose fields are all null
    if not garmin_sleep or not sleep_dto or not sleep_dto.get("calendarDate") or not sleep_dto.get("sleepTimeSeconds"):
        return None
    night = _build_sleep(garmin_sleep, sleep_dto)
    return night if night is not None and night.total_sleep_seconds is not None else None


def _fetch_window(
    client: garmin_client_service.GarminClient, first_day: date, last_day: date
) -> Iterator[health_ingestion_contracts.HealthBatch]:
    """Fetch the body composition, daily steps and sleep of a few whole days.

    The sleep of a username and password link takes a call per day, so each night is a batch of its own: a rate limit
    then costs none of the nights fetched before it.

    Args:
        client: The account's client.
        first_day: First day to fetch.
        last_day: Last day to fetch, inclusive.

    Yields:
        The weights, the steps and then each night, once fetched.
    """
    yield health_ingestion_contracts.HealthBatch(
        weight=_build_weights(client.get_body_composition(first_day, last_day))
    )
    yield health_ingestion_contracts.HealthBatch(steps=_build_steps(client.get_daily_steps(first_day, last_day)))
    for garmin_sleep in client.get_sleep(first_day, last_day):
        night = _build_night(garmin_sleep)
        if night is not None:
            yield health_ingestion_contracts.HealthBatch(sleep=[night])


@contextmanager
def open_account(
    user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore
) -> Generator[health_ingestion_contracts.FetchWindow]:
    """Open a user's Garmin Connect account for one pass of a health sync.

    No database session is open while Garmin Connect is being called. An expired token unlinks the account and notifies
    the user. A rate limit is recorded for every process and raised.

    Args:
        user_id: The user to sync.
        rate_limits: The shared Garmin Connect rate-limit state.

    Yields:
        What fetches a window of days through the account's session.

    Raises:
        HealthAccountUnavailableError: When the account is not linked or Garmin Connect rejected its token.
        TooManyRequestsError: When Garmin Connect rate limits the account, carrying when the limit clears.
    """
    with garmin_service.linked_session(user_id, rate_limits) as session:
        if session is None:
            raise health_ingestion_contracts.HealthAccountUnavailableError
        try:
            yield functools.partial(_fetch_window, session.client)
        except garmin_client_service.GarminAuthRejectedError as err:
            garmin_service.handle_rejected_token(user_id, session, err, rate_limits)
            raise health_ingestion_contracts.HealthAccountUnavailableError from err
        except garmin_client_service.GarminRateLimitedError as err:
            raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err
