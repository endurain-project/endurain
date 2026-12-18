"""Garmin Connect health sync: body composition, daily steps and sleep."""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from enum import Enum
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy.orm import Session

import core.database as core_database
import core.logger as core_logger
import core.sync_range as core_sync_range
import core.sync_runner as core_sync_runner
import modules.garmin.client_service as garmin_client_service
import modules.garmin.constants as garmin_constants
import modules.garmin.rate_limit_store as garmin_rate_limit_store
import modules.garmin.service as garmin_service
import modules.garmin.sync_state_store as garmin_sync_state_store
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_sleep.schema as health_sleep_schema
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_steps.schema as health_steps_schema
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.integration_service as health_weight_integration
import modules.health.health_weight.schema as health_weight_schema

logger = core_logger.get_logger(__name__)


def _to_int(value: float | None) -> int | None:
    """Return ``value`` as an int, or ``None`` when Garmin Connect sent none."""
    return int(value) if value is not None else None


def _epoch_ms_to_utc(value: int | None) -> datetime | None:
    """Return the datetime a Garmin Connect millisecond epoch names, or ``None`` when it sent none."""
    return datetime.fromtimestamp(value / 1000, tz=UTC) if value else None


def _sleep_score(score: dict[str, Any] | None) -> health_sleep_schema.SleepScore | None:
    """Return the sleep score a Garmin Connect score entry names, or ``None`` when it names none.

    Args:
        score: One entry of the ``sleepScores`` payload.

    Returns:
        The score, or ``None`` when the entry is empty or its qualifier is unknown.
    """
    key = score.get("qualifierKey") if score else None
    return health_sleep_schema.SleepScore(key) if key in health_sleep_schema.SleepScore._value2member_map_ else None


class _SourcedRecord(Protocol):
    """A stored health record that names the source that wrote it."""

    @property
    def source(self) -> object:
        """The source that wrote the record."""
        ...


def _store[RecordT: BaseModel](
    user_id: uuid.UUID,
    record: RecordT,
    *,
    label: str,
    upsert: Callable[[uuid.UUID, RecordT, Session], object],
    keep_existing: Callable[[uuid.UUID, str, Session], bool] | None = None,
) -> bool:
    """Store a health record in a short session of its own: create the day's record, or update it.

    Args:
        user_id: The record's owner.
        record: The record built from Garmin Connect, carrying its ``date``.
        label: The kind of record, for the log.
        upsert: Stages the record, or an update to the owner's record for its date.
        keep_existing: Tells whether the owner's record for a date must be left as it is.

    Returns:
        True when the record was stored, False when an existing one was kept.
    """
    fields = record.model_dump()
    with core_database.SessionLocal() as db:
        if keep_existing is not None and keep_existing(user_id, str(fields["date"]), db):
            logger.debug(
                "Keeping existing non-Garmin health record",
                extra=core_logger.context(user_id=user_id, record=label, date=fields["date"]),
            )
            return False
        upsert(user_id, record, db)
        db.commit()
    logger.debug(
        "Garmin Connect health record stored",
        extra=core_logger.context(user_id=user_id, record=label, date=fields["date"]),
    )
    return True


def _keep_other_source(
    get_by_date: Callable[[uuid.UUID, str, Session], _SourcedRecord | None], garmin_source: Enum
) -> Callable[[uuid.UUID, str, Session], bool]:
    """Build the check that leaves a day's record alone unless Garmin Connect wrote it.

    A record the user entered, or another source wrote, is theirs: a sync neither replaces it nor
    blanks its fields.

    Args:
        get_by_date: Returns the owner's record for a date, or ``None``.
        garmin_source: The record type's Garmin Connect ``Source``.

    Returns:
        A ``keep_existing`` callable for :func:`_store`.
    """

    def keep(user_id: uuid.UUID, date: str, db: Session) -> bool:
        """Tell whether the owner's record for a date came from another source.

        Args:
            user_id: The record's owner.
            date: The record's date.
            db: Database session.

        Returns:
            True when a record exists and was not written by this Garmin Connect source.
        """
        existing = get_by_date(user_id, date, db)
        return existing is not None and existing.source != garmin_source.value

    return keep


def fetch_and_process_bc_by_dates(
    garminconnect_client: garmin_client_service.GarminClient,
    start_date: datetime,
    end_date: datetime,
    user_id: uuid.UUID,
) -> int:
    """Fetch and store body composition from Garmin Connect.

    Args:
        garminconnect_client: Authenticated Garmin Connect client.
        start_date: Start date for the retrieval.
        end_date: End date for the retrieval.
        user_id: The records' owner.

    Returns:
        Number of body composition records stored; a day whose record another source wrote is skipped.
    """
    garmin_bc = garminconnect_client.get_body_composition(start_date.date(), end_date.date())

    if not garmin_bc or not garmin_bc.get("dateWeightList"):
        logger.info(
            "No new Garmin Connect body composition found",
            extra=core_logger.context(user_id=user_id, start_date=start_date.date(), end_date=end_date.date()),
        )
        return 0

    keep_existing = _keep_other_source(
        health_weight_integration.get_health_weight_by_date, health_weight_schema.Source.GARMIN
    )
    count_processed = 0
    for bc in garmin_bc["dateWeightList"]:
        if bc["weight"] is None:
            continue

        # A metabolic age outside 1-150 years is a bad reading
        metabolic_age = bc.get("metabolicAge")
        if metabolic_age is not None and (metabolic_age < 1 or metabolic_age > 150):
            metabolic_age = None

        health_weight = health_weight_contracts.HealthWeightImport(
            date=bc["calendarDate"],
            weight_kg=bc["weight"] / 1000,
            bmi=bc["bmi"],
            body_fat_percent=bc["bodyFat"],
            body_water_percent=bc["bodyWater"],
            bone_mass_kg=(bc["boneMass"] / 1000 if bc["boneMass"] is not None else None),
            muscle_mass_kg=(bc["muscleMass"] / 1000 if bc["muscleMass"] is not None else None),
            physique_rating=bc["physiqueRating"],
            visceral_fat=bc["visceralFat"],
            metabolic_age=metabolic_age,
            source=health_weight_schema.Source.GARMIN,
        )
        stored = _store(
            user_id,
            health_weight,
            label="Body composition",
            upsert=health_weight_integration.upsert_health_weight,
            keep_existing=keep_existing,
        )
        count_processed += stored
    return count_processed


def fetch_and_process_ds_by_dates(
    garminconnect_client: garmin_client_service.GarminClient,
    start_date: datetime,
    end_date: datetime,
    user_id: uuid.UUID,
) -> int:
    """Fetch and store daily steps from Garmin Connect.

    Args:
        garminconnect_client: Authenticated Garmin Connect client.
        start_date: Start date for the retrieval.
        end_date: End date for the retrieval.
        user_id: The records' owner.

    Returns:
        Number of daily steps records stored; a day whose record another source wrote is skipped.
    """
    garmin_ds = garminconnect_client.get_daily_steps(start_date.date(), end_date.date())

    if not garmin_ds:
        logger.info(
            "No new Garmin Connect daily steps found",
            extra=core_logger.context(user_id=user_id, start_date=start_date.date(), end_date=end_date.date()),
        )
        return 0

    keep_existing = _keep_other_source(
        health_steps_integration.get_health_steps_by_date, health_steps_schema.Source.GARMIN
    )
    count_processed = 0
    for ds in garmin_ds:
        if ds["totalSteps"] is None:
            continue

        health_steps = health_steps_contracts.HealthStepsImport(
            date=ds["calendarDate"],
            steps=ds["totalSteps"],
            source=health_steps_schema.Source.GARMIN,
        )
        stored = _store(
            user_id,
            health_steps,
            label="Daily steps",
            upsert=health_steps_integration.upsert_health_steps,
            keep_existing=keep_existing,
        )
        count_processed += stored
    return count_processed


def _parse_sleep_stages(
    sleep_levels: list[dict[str, Any]] | None,
) -> list[health_sleep_contracts.HealthSleepStageImport]:
    """Build the sleep stages a Garmin Connect ``sleepLevels`` payload names.

    Args:
        sleep_levels: The payload's ``sleepLevels`` entries.

    Returns:
        The stages, skipping entries whose activity level is unknown or missing.
    """
    sleep_stages = []
    for level in sleep_levels or []:
        # Garmin activity levels map to stage types: 0=deep, 1=light, 2=REM, 3=awake
        activity_level = level.get("activityLevel")
        if not isinstance(activity_level, int):
            continue
        try:
            stage_type = health_sleep_schema.SleepStageType.from_stored(activity_level)
        except ValueError:
            continue

        start_gmt_str = level.get("startGMT")
        end_gmt_str = level.get("endGMT")
        start_gmt = (
            datetime.strptime(start_gmt_str, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=UTC) if start_gmt_str else None
        )
        end_gmt = datetime.strptime(end_gmt_str, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=UTC) if end_gmt_str else None

        sleep_stages.append(
            health_sleep_contracts.HealthSleepStageImport(
                stage_type=stage_type,
                start_time_gmt=start_gmt,
                end_time_gmt=end_gmt,
                duration_seconds=int((end_gmt - start_gmt).total_seconds()) if start_gmt and end_gmt else None,
            )
        )
    return sleep_stages


def _build_sleep(garmin_sleep: dict[str, Any], sleep_dto: dict[str, Any]) -> health_sleep_contracts.HealthSleepImport:
    """Build the sleep record a day's Garmin Connect sleep payload describes.

    Args:
        garmin_sleep: The whole sleep payload.
        sleep_dto: Its ``dailySleepDTO`` entry.

    Returns:
        The sleep record.
    """
    # NOTE: Garmin's ``*TimestampLocal`` epochs are already offset-shifted —
    # they encode the sleeper's WALL CLOCK, not an instant. Reading them with
    # ``tz=UTC`` therefore yields a datetime whose UTC components equal the
    # local wall clock, which is what every consumer of these two columns
    # wants (the edit form renders them straight into ``datetime-local``
    # inputs). The true instants live in the ``*_gmt`` pair.
    #
    # This is the same "wall clock wearing an instant's clothes" shape: the columns are ``timestamptz`` but do not
    # hold a meaningful instant. Deriving them from the GMT pair plus the
    # recording offset (which is exactly ``local - gmt``) would remove the
    # ambiguity; until then, do not convert or compare these values.
    sleep_scores = sleep_dto.get("sleepScores", {})
    hrv_status = garmin_sleep.get("hrvStatus")

    return health_sleep_contracts.HealthSleepImport(
        date=sleep_dto["calendarDate"],
        sleep_start_time_gmt=_epoch_ms_to_utc(sleep_dto.get("sleepStartTimestampGMT")),
        sleep_end_time_gmt=_epoch_ms_to_utc(sleep_dto.get("sleepEndTimestampGMT")),
        sleep_start_time_local=_epoch_ms_to_utc(sleep_dto.get("sleepStartTimestampLocal")),
        sleep_end_time_local=_epoch_ms_to_utc(sleep_dto.get("sleepEndTimestampLocal")),
        total_sleep_seconds=sleep_dto.get("sleepTimeSeconds"),
        nap_time_seconds=sleep_dto.get("napTimeSeconds"),
        unmeasurable_sleep_seconds=sleep_dto.get("unmeasurableSleepSeconds"),
        deep_sleep_seconds=sleep_dto.get("deepSleepSeconds"),
        light_sleep_seconds=sleep_dto.get("lightSleepSeconds"),
        rem_sleep_seconds=sleep_dto.get("remSleepSeconds"),
        awake_sleep_seconds=sleep_dto.get("awakeSleepSeconds"),
        avg_heart_rate=_to_int(sleep_dto.get("avgHeartRate")),
        min_heart_rate=None,
        max_heart_rate=None,
        avg_spo2_percent=_to_int(sleep_dto.get("averageSpO2Value")),
        lowest_spo2_percent=sleep_dto.get("lowestSpO2Value"),
        highest_spo2_percent=sleep_dto.get("highestSpO2Value"),
        avg_respiration=_to_int(sleep_dto.get("averageRespirationValue")),
        lowest_respiration=_to_int(sleep_dto.get("lowestRespirationValue")),
        highest_respiration=_to_int(sleep_dto.get("highestRespirationValue")),
        avg_stress_level=_to_int(sleep_dto.get("avgSleepStress")),
        awake_count=sleep_dto.get("awakeCount"),
        restless_moments_count=None,
        sleep_score_overall=sleep_scores.get("overall", {}).get("value"),
        sleep_score_duration=sleep_scores.get("totalDuration", {}).get("qualifierKey"),
        sleep_score_quality=sleep_scores.get("overall", {}).get("qualifierKey"),
        garminconnect_sleep_id=str(sleep_dto.get("id")),
        sleep_stages=_parse_sleep_stages(garmin_sleep.get("sleepLevels")) or None,
        source=health_sleep_schema.Source.GARMIN,
        hrv_status=(
            health_sleep_schema.HRVStatus(hrv_status)
            if hrv_status and hrv_status in health_sleep_schema.HRVStatus._value2member_map_
            else None
        ),
        resting_heart_rate=garmin_sleep.get("restingHeartRate"),
        avg_skin_temp_deviation=garmin_sleep.get("avgSkinTempDeviationC"),
        awake_count_score=_sleep_score(sleep_scores.get("awakeCount", {})),
        rem_percentage_score=_sleep_score(sleep_scores.get("remPercentage", {})),
        deep_percentage_score=_sleep_score(sleep_scores.get("deepPercentage", {})),
        light_percentage_score=_sleep_score(sleep_scores.get("lightPercentage", {})),
        avg_sleep_stress=_to_int(sleep_dto.get("avgSleepStress")),
        sleep_stress_score=_sleep_score(sleep_scores.get("stress", {})),
    )


def _is_other_source_sleep(user_id: uuid.UUID, date: str, db: Session) -> bool:
    """Tell whether the stored sleep record of a date came from another source than Garmin Connect.

    Rows created before ``source`` was stored are recognised by their Garmin sleep id.
    """
    existing = health_sleep_integration.get_health_sleep_by_date(user_id, date, db)
    return (
        existing is not None
        and existing.source != health_sleep_schema.Source.GARMIN
        and not existing.garminconnect_sleep_id
    )


def fetch_and_process_sleep_by_dates(
    garminconnect_client: garmin_client_service.GarminClient,
    start_date: datetime,
    end_date: datetime,
    user_id: uuid.UUID,
) -> int:
    """Fetch and process sleep data from Garmin Connect.

    Args:
        garminconnect_client: Authenticated Garmin Connect client.
        start_date: Start date for sleep data retrieval.
        end_date: End date for sleep data retrieval.
        user_id: ID of the user to process sleep data for.

    Returns:
        Number of sleep records processed.
    """
    count_processed = 0

    for garmin_sleep in garminconnect_client.get_sleep(start_date.date(), end_date.date()):
        sleep_dto = garmin_sleep.get("dailySleepDTO") if garmin_sleep else None
        # For a date without sleep Garmin may answer a DTO whose fields are all null
        if not sleep_dto or not sleep_dto.get("id") or not sleep_dto.get("sleepTimeSeconds"):
            logger.debug(
                "No Garmin Connect sleep data found",
                extra=core_logger.context(user_id=user_id, date=sleep_dto.get("calendarDate") if sleep_dto else None),
            )
            continue

        stored = _store(
            user_id,
            _build_sleep(garmin_sleep, sleep_dto),
            label="Sleep data",
            upsert=health_sleep_integration.upsert_health_sleep,
            keep_existing=_is_other_source_sleep,
        )
        count_processed += stored

    return count_processed


def _sync_chunk(
    client: garmin_client_service.GarminClient, first_day: date, last_day: date, user_id: uuid.UUID
) -> None:
    """Fetch and store one chunk of a user's body composition, daily steps and sleep.

    Args:
        client: Authenticated Garmin Connect client.
        first_day: First day of the chunk.
        last_day: Last day of the chunk, inclusive.
        user_id: The records' owner.
    """
    start_date = datetime.combine(first_day, datetime.min.time(), tzinfo=UTC)
    end_date = datetime.combine(last_day, datetime.max.time(), tzinfo=UTC)
    counts: dict[str, int] = {}
    for what, fetch in (
        ("body_composition", fetch_and_process_bc_by_dates),
        ("daily_steps", fetch_and_process_ds_by_dates),
        ("sleep_data", fetch_and_process_sleep_by_dates),
    ):
        counts[what] = fetch(client, start_date, end_date, user_id)
        logger.debug(
            "Garmin Connect health data processed",
            extra=core_logger.context(user_id=user_id, what=what, count=counts[what]),
        )
    logger.info(
        "Garmin Connect health chunk processed",
        extra=core_logger.context(counts, user_id=user_id, start_date=first_day, end_date=last_day),
    )


def _sync_days(
    user_id: uuid.UUID,
    first_day: date,
    last_day: date,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    *,
    deadline: float | None,
    on_chunk: Callable[[date, bool], None] | None = None,
) -> core_sync_runner.SyncOutcome:
    """Fetch and store a user's health data for whole days, in windows of ``HEALTH_WINDOW``, through one session.

    No database session is open while Garmin Connect is being called; each record is stored in its own short one.
    An expired token unlinks the account and notifies the user. A rate limit is recorded for every process and
    raised. Any other failure propagates, so a durable worker retries the sync.

    Args:
        user_id: The user to sync.
        first_day: First day to fetch.
        last_day: Last day to fetch, inclusive.
        rate_limits: The shared Garmin Connect rate-limit state.
        deadline: The ``time.monotonic()`` instant after which no further chunk starts, or ``None`` to fetch every
            chunk.
        on_chunk: Called after each chunk but the last with the first day still to fetch and whether the pass ends
            there.

    Returns:
        ``SYNCED`` when every chunk was fetched, ``MORE_LEFT`` when the deadline passed with chunks left, ``NOTHING``
        when the account is not linked or Garmin Connect rejected its token.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the account, carrying when the limit clears.
    """
    with garmin_service.linked_session(user_id, rate_limits) as session:
        if session is None:
            return core_sync_runner.SyncOutcome.NOTHING

        logger.info(
            "Started Garmin Connect health processing for date range",
            extra=core_logger.context(user_id=user_id, start_date=first_day, end_date=last_day),
        )
        client = session.client
        try:
            resume_at = core_sync_range.walk_days(
                first_day,
                last_day,
                garmin_constants.HEALTH_WINDOW,
                lambda chunk_first, chunk_last: _sync_chunk(client, chunk_first, chunk_last, user_id),
                on_chunk=on_chunk,
                deadline=deadline,
            )
        except garmin_client_service.GarminAuthRejectedError as err:
            garmin_service.handle_rejected_token(user_id, session, err)
            return core_sync_runner.SyncOutcome.NOTHING
        except garmin_client_service.GarminRateLimitedError as err:
            raise garmin_service.rate_limit_error(err, user_id, rate_limits) from err
    if resume_at is not None:
        logger.info(
            "Garmin Connect health processing stopped at its pass budget",
            extra=core_logger.context(user_id=user_id, cursor=resume_at),
        )
        return core_sync_runner.SyncOutcome.MORE_LEFT
    logger.info("Garmin Connect health processing finished", extra=core_logger.context(user_id=user_id))
    return core_sync_runner.SyncOutcome.SYNCED


def sync_health_window(
    start_date: date, end_date: date, user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore
) -> core_sync_runner.SyncOutcome:
    """Fetch and store one user's Garmin Connect health data for a few whole days, in one pass.

    Args:
        start_date: First day to fetch.
        end_date: Last day to fetch, inclusive.
        user_id: The user to sync.
        rate_limits: The shared Garmin Connect rate-limit state.

    Returns:
        ``SYNCED`` when the data was synced, ``NOTHING`` when the account is not linked or was rejected.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the account, carrying when the limit clears.
    """
    return _sync_days(user_id, start_date, end_date, rate_limits, deadline=None)


def sync_health_for_dates(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    states: garmin_sync_state_store.GarminSyncStateStore,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
    *,
    start_date: date,
    end_date: date,
    deadline: float | None,
) -> core_sync_runner.SyncOutcome:
    """Run one pass of a user's health range sync, from where its last pass stopped.

    The range and the cursor are read from the sync's state, and the cursor is recorded after each chunk but the
    last, so a pass that stops (at its deadline or on a rate limit) resumes at the first chunk not yet fetched. A pass
    whose state expired while it waited restores it from the range it was queued with and starts again at its first
    day; each day's records are upserted, so the days fetched twice are stored once. The range, the cursor, the
    restore and the checkpoint come from :func:`core.sync_runner.ranged_pass`.

    Args:
        user_id: The user to sync.
        job_id: The sync's job, whose state holds the range and the cursor.
        states: Shared store of the sync's state.
        rate_limits: The shared Garmin Connect rate-limit state.
        start_date: First day of the range the sync was queued with.
        end_date: Last day of that range, inclusive.
        deadline: The ``time.monotonic()`` instant after which no further chunk starts, or ``None`` to fetch the
            rest of the range in this pass.

    Returns:
        ``SYNCED`` when the whole range is fetched, ``MORE_LEFT`` when the deadline passed with chunks left,
        ``NOTHING`` when a newer sync superseded this one, the sync's state holds no range or the account is not
        linked or was rejected.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the account, carrying when the limit clears.
        StateUnavailableError: When the sync's state cannot be read or restored.
    """
    return core_sync_runner.ranged_pass(
        states,
        user_id,
        garmin_constants.SyncKind.HEALTH,
        job_id,
        lambda first_day, last_day, on_chunk: _sync_days(
            user_id, first_day, last_day, rate_limits, deadline=deadline, on_chunk=on_chunk
        ),
        start_date=start_date,
        end_date=end_date,
    )
