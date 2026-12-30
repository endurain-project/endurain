"""Garmin-export health history: the daily steps, nights and weigh-ins of a Garmin data export.

The export holds them as JSON, in another shape than Garmin Connect's API answers. ``UDSFile_*.json`` has a summary of
each day, ``*_sleepData.json`` the nights, ``*_healthStatusData.json`` the overnight HRV and ``*_userBioMetrics.json``
the weigh-ins. A record is stored as the user's Garmin Connect source, whether or not they linked an account: a day
that source has already only gains what it lacks, as a synced night holds more than the export says about it.
"""

import os
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from fnmatch import fnmatchcase
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import core.text_imports as core_text_imports
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_ingestion.contracts as health_ingestion_contracts
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_weight.contracts as health_weight_contracts
import modules.integrations.garmin.constants as garmin_constants
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)

_PATTERNS = (
    garmin_constants.BULK_IMPORT_DAYS_PATTERN,
    garmin_constants.BULK_IMPORT_NIGHTS_PATTERN,
    garmin_constants.BULK_IMPORT_HEALTH_STATUS_PATTERN,
    garmin_constants.BULK_IMPORT_BODY_PATTERN,
)
_NOTHING = health_contracts.StoredDays(created=(), updated=(), changed_days=(), unchanged=0)
_DAY_SECONDS = 24 * 60 * 60
#: The largest offset from UTC a time zone has.
_MAX_UTC_OFFSET = timedelta(hours=14)


@dataclass
class _Files:
    """What the export's files of one kind list.

    Attributes:
        entries: The entries of the files that could be read.
        found: How many files there are.
        failed: How many could not be read.
    """

    entries: list[Any] = field(default_factory=list)
    found: int = 0
    failed: int = 0


@dataclass
class _Days[RecordT: BaseModel]:
    """The records built from the export's entries.

    Attributes:
        records: The record of each day; the last one built for a day wins.
        skipped: Entries that hold a value but make no record.
    """

    records: dict[date, RecordT] = field(default_factory=dict)
    skipped: int = 0

    def add(self, schema: type[RecordT], values: Mapping[str, object]) -> None:
        """Build a day's record from values that fit it, or count the entry as skipped."""
        try:
            record = schema.model_validate(values)
        except ValidationError:
            self.skipped += 1
            return
        day = getattr(record, "date", None)
        if day is None:
            self.skipped += 1
        else:
            self.records[day] = record


def is_export_health_file(member_name: str) -> bool:
    """Whether a member of a Garmin data export holds health history the import reads.

    Args:
        member_name: The member's path inside the export.

    Returns:
        True for a visible file of daily summaries, nights, health status or weigh-ins.
    """
    return any(_matches(member_name, pattern) for pattern in _PATTERNS)


def _matches(member_name: str, pattern: str) -> bool:
    base = os.path.basename(member_name)
    return fnmatchcase(base, pattern) and not base.startswith(".") and not member_name.startswith("__MACOSX/")


def _read(
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
    pattern: str,
    budget: core_text_imports.JsonBudget,
) -> _Files:
    """Read the export's files of one kind; one that cannot be read is counted and costs only its own entries.

    One that holds more than is left of the budget cannot be read either.
    """
    files = _Files()
    for name in sorted(name for name in member_names if _matches(name, pattern)):
        files.found += 1
        try:
            entries = budget.load(read_member(name, core_file_uploads.MAX_READ_MEMBER_BYTES) or b"")
        except (*core_file_uploads.UNREADABLE_MEMBER_ERRORS, core_exceptions.DomainError, ValueError):
            entries = None
        if isinstance(entries, list):
            files.entries.extend(entries)
        else:
            files.failed += 1
            logger.warning(
                "Bulk import: a health file of the Garmin export cannot be read",
                extra=core_logger.context(files=pattern),
            )
    return files


def _number(value: object, lowest: float, highest: float) -> float | None:
    """Return a number of an entry if it is one within the bounds, or ``None``."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not lowest <= value <= highest:
        return None
    return value


def _whole(value: object, lowest: int, highest: int) -> int | None:
    """Return a number of an entry rounded to a whole one, as the sync stores it, if it is within the bounds."""
    number = _number(value, lowest, highest)
    return None if number is None else round(number)


def _tenths(value: object, lowest: float, highest: float) -> float | None:
    """Return a number of an entry with one decimal, if it is within the bounds."""
    number = _number(value, lowest, highest)
    return None if number is None else round(float(number), 1)


def _time(value: object) -> datetime | None:
    """Return a time of an entry, which the export writes without an offset, or ``None`` when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UTC)
    except ValueError:
        return None


def _mapping(value: object) -> Mapping[str, Any]:
    """Return an object nested in an entry, empty when there is none."""
    return value if isinstance(value, dict) else {}


def _by_day(entries: Iterable[object]) -> dict[str, Mapping[str, Any]]:
    """Index entries by their ``calendarDate``."""
    return {
        entry["calendarDate"]: entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("calendarDate"), str)
    }


def _utc_offset(day: Mapping[str, Any]) -> timedelta | None:
    """Return the local time's offset from UTC when a day started, from its summary, or ``None`` if it does not say."""
    local, gmt = _time(day.get("wellnessStartTimeLocal")), _time(day.get("wellnessStartTimeGmt"))
    if local is None or gmt is None or abs(local - gmt) > _MAX_UTC_OFFSET:
        return None
    return local - gmt


def _local_time(instant: datetime | None, day: Mapping[str, Any], zone: ZoneInfo) -> datetime | None:
    """Return an instant of a day's night in the local time of that day.

    A day's summary gives only the offset the day started with, and the clocks may change during the night. Where that
    offset is the one of the athlete's zone, the zone says what the instant's own offset is; elsewhere, as on a
    journey, the day's offset holds.

    Args:
        instant: The instant, or ``None``.
        day: The day's summary.
        zone: The athlete's timezone.

    Returns:
        The local time, or ``None`` without an instant or when the summary does not say the day's offset.
    """
    offset, day_start = _utc_offset(day), _time(day.get("wellnessStartTimeGmt"))
    if instant is None or offset is None or day_start is None:
        return None
    if day_start.astimezone(zone).utcoffset() == offset:
        offset = instant.astimezone(zone).utcoffset() or timedelta()
    return instant + offset


def _build_steps(entries: Iterable[object]) -> _Days[health_steps_contracts.HealthStepsImport]:
    """Build the steps of each day a summary counts them for."""
    days = _Days[health_steps_contracts.HealthStepsImport]()
    for entry in entries:
        if not isinstance(entry, dict):
            days.skipped += 1
        elif entry.get("totalSteps") is not None:
            days.add(
                health_steps_contracts.HealthStepsImport,
                {"date": entry.get("calendarDate"), "steps": entry["totalSteps"]},
            )
    return days


def _overnight_hrv(status: Mapping[str, Any]) -> float | None:
    """Return the night's average HRV in milliseconds from a day's health status, or ``None`` when it has none."""
    metrics = status.get("metrics")
    for metric in metrics if isinstance(metrics, list) else []:
        if _mapping(metric).get("type") == "HRV":
            return _tenths(metric.get("value"), 1, 300)
    return None


def _build_nights(
    entries: Iterable[object],
    summaries: Mapping[str, Mapping[str, Any]],
    statuses: Mapping[str, Mapping[str, Any]],
    zone: ZoneInfo,
) -> _Days[health_sleep_contracts.HealthSleepImport]:
    """Build the nights, each with the resting heart rate and overnight HRV of its day.

    The export has a score only as a number where the sync stores a word, so those stay empty, as do the stages'
    timeline and the HRV status, which it does not have.

    Args:
        entries: The entries of the export's nights.
        summaries: The summary of each day.
        statuses: The health status of each day.
        zone: The athlete's timezone.

    Returns:
        The nights.
    """
    days = _Days[health_sleep_contracts.HealthSleepImport]()
    for entry in entries:
        if not isinstance(entry, dict):
            days.skipped += 1
            continue
        stages = {
            name: _whole(entry.get(key), 0, _DAY_SECONDS)
            for name, key in (
                ("deep_sleep_seconds", "deepSleepSeconds"),
                ("light_sleep_seconds", "lightSleepSeconds"),
                ("rem_sleep_seconds", "remSleepSeconds"),
            )
        }
        total = sum(seconds or 0 for seconds in stages.values())
        if total == 0:
            # The export lists some days without a night.
            continue
        day = str(entry.get("calendarDate"))
        summary = summaries.get(day, {})
        start, end = _time(entry.get("sleepStartTimestampGMT")), _time(entry.get("sleepEndTimestampGMT"))
        spo2 = _mapping(entry.get("spo2SleepSummary"))
        stress = _whole(entry.get("avgSleepStress"), 0, 100)
        naps = entry.get("napList")
        days.add(
            health_sleep_contracts.HealthSleepImport,
            {
                "date": entry.get("calendarDate"),
                "sleep_start_time_gmt": start,
                "sleep_end_time_gmt": end,
                "sleep_start_time_local": _local_time(start, summary, zone),
                "sleep_end_time_local": _local_time(end, summary, zone),
                "total_sleep_seconds": total,
                **stages,
                "awake_sleep_seconds": _whole(entry.get("awakeSleepSeconds"), 0, _DAY_SECONDS),
                "unmeasurable_sleep_seconds": _whole(entry.get("unmeasurableSeconds"), 0, _DAY_SECONDS),
                "nap_time_seconds": sum(
                    _whole(_mapping(nap).get("napTimeSec"), 0, _DAY_SECONDS) or 0
                    for nap in (naps if isinstance(naps, list) else [])
                )
                or None,
                "avg_respiration": _tenths(entry.get("averageRespiration"), 0, 100),
                "lowest_respiration": _tenths(entry.get("lowestRespiration"), 0, 100),
                "highest_respiration": _tenths(entry.get("highestRespiration"), 0, 100),
                "avg_spo2_percent": _tenths(spo2.get("averageSPO2"), 70, 100),
                "lowest_spo2_percent": _whole(spo2.get("lowestSPO2"), 70, 100),
                "avg_stress_level": stress,
                "avg_sleep_stress": stress,
                "awake_count": _whole(entry.get("awakeCount"), 0, _DAY_SECONDS),
                "restless_moments_count": _whole(entry.get("restlessMomentCount"), 0, _DAY_SECONDS),
                "sleep_score_overall": _whole(_mapping(entry.get("sleepScores")).get("overallScore"), 0, 100),
                "resting_heart_rate": _whole(summary.get("restingHeartRate"), 20, 220),
                "overnight_hrv_ms": _overnight_hrv(statuses.get(day, {})),
            },
        )
    return days


def _build_weigh_ins(entries: Iterable[object]) -> _Days[health_weight_contracts.HealthWeightImport]:
    """Build the weight of each day from its last weigh-in. A body composition of zero is one the scale did not read."""
    days = _Days[health_weight_contracts.HealthWeightImport]()
    weigh_ins = []
    for entry in entries:
        if not isinstance(entry, dict):
            days.skipped += 1
        elif entry.get("weight") is not None:
            weigh_ins.append((_mapping(entry["weight"]), _mapping(entry.get("metaData"))))
    # The times are ISO 8601 in one format, so their text sorts as they do.
    for weight, meta in sorted(weigh_ins, key=lambda weigh_in: str(weigh_in[0].get("timestampGMT"))):
        grams = _number(weight.get("weight"), 1, 500_000)
        day = meta.get("calendarDate")
        if grams is None or not isinstance(day, str):
            days.skipped += 1
            continue
        composition = {
            name: value / divisor
            for name, key, divisor, highest in (
                ("bmi", "bmi", 1, 100),
                ("body_fat_percent", "bodyFat", 1, 100),
                ("body_water_percent", "bodyWater", 1, 100),
                ("bone_mass_kg", "boneMass", 1000, 500_000),
                ("muscle_mass_kg", "muscleMass", 1000, 500_000),
            )
            if (value := _number(weight.get(key), 0, highest))
        }
        days.add(
            health_weight_contracts.HealthWeightImport,
            {"date": day[:10], "weight_kg": grams / 1000, **composition},
        )
    return days


def _store(
    user_id: uuid.UUID, batch: health_ingestion_contracts.HealthBatch, db: Session
) -> health_ingestion_contracts.StoredBatch:
    """Stage what the user's Garmin Connect source lacks; an export without a record gives them no source."""
    if batch.is_empty():
        return health_ingestion_contracts.StoredBatch(sleep=_NOTHING, steps=_NOTHING, weight=_NOTHING, water=_NOTHING)
    data_source = health_data_sources_integration.ensure_provider_source(user_id, garmin_constants.PROVIDER_NAME, db)
    return health_ingestion_integration.store_batch(user_id, data_source, batch, db, fill=True)


def _result(
    kind: activity_ingestion_integration.ImportItemKind,
    files: _Files,
    skipped: int,
    stored: health_contracts.StoredDays,
) -> activity_ingestion_integration.ImportedHealth:
    """Say what importing the records of one kind did."""
    return activity_ingestion_integration.ImportedHealth(
        kind=kind,
        created=stored.created,
        updated=stored.updated,
        unchanged=stored.unchanged,
        skipped=skipped,
        files_failed=files.failed,
    )


def import_export_health(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    member_names: Collection[str],
    db: Session,
) -> list[activity_ingestion_integration.ImportedHealth]:
    """Stage the health history of a Garmin data export as the user's Garmin Connect source.

    A day another source has keeps that source's record next to the new one.

    Args:
        user_id: The records' owner.
        read_member: Reads a member of the archive by name.
        member_names: The archive's member names, among which the health files are found.
        db: Database session; the caller commits.

    Returns:
        What importing the steps, the weight and the sleep did, leaving out a kind the export has no file of.
    """
    # Every kind is in memory until the nights are built, so they share one budget.
    budget = core_text_imports.JsonBudget(garmin_constants.BULK_IMPORT_MAX_JSON_VALUES)
    summaries = _read(read_member, member_names, garmin_constants.BULK_IMPORT_DAYS_PATTERN, budget)
    body = _read(read_member, member_names, garmin_constants.BULK_IMPORT_BODY_PATTERN, budget)
    nights = _read(read_member, member_names, garmin_constants.BULK_IMPORT_NIGHTS_PATTERN, budget)
    statuses = _read(read_member, member_names, garmin_constants.BULK_IMPORT_HEALTH_STATUS_PATTERN, budget)
    # A health status says something about a night only.
    nights.failed += statuses.failed
    steps = _build_steps(summaries.entries)
    weights = _build_weigh_ins(body.entries)
    zone = ZoneInfo(users_integration.resolve_timezone(user_id, db))
    sleep = _build_nights(nights.entries, _by_day(summaries.entries), _by_day(statuses.entries), zone)
    batch = health_ingestion_contracts.HealthBatch(
        sleep=list(sleep.records.values()), steps=list(steps.records.values()), weight=list(weights.records.values())
    )
    stored = _store(user_id, batch, db)
    kinds = activity_ingestion_integration.ImportItemKind
    return [
        _result(kind, files, skipped, days)
        for kind, files, skipped, days in (
            (kinds.STEPS, summaries, steps.skipped, stored.steps),
            (kinds.WEIGHT, body, weights.skipped, stored.weight),
            (kinds.SLEEP, nights, sleep.skipped, stored.sleep),
        )
        if files.found
    ]
