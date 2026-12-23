"""Garmin-export health history: the daily steps, nights and weigh-ins of a Garmin data export.

The export holds them as JSON, in another shape than Garmin Connect's API answers. ``UDSFile_*.json`` has a summary of
each day, ``*_sleepData.json`` the nights, ``*_healthStatusData.json`` the overnight HRV and ``*_userBioMetrics.json``
the weigh-ins. A record is stored as the user's Garmin Connect source, whether or not they linked an account: a day
that source has already only gains what it lacks, as a synced night holds more than the export says about it.
"""

import json
import math
import os
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from fnmatch import fnmatchcase
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import core.logger as core_logger
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.garmin.constants as garmin_constants
import modules.health.contracts as health_contracts
import modules.health.health_data_sources.constants as health_data_sources_constants
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.integration_service as health_steps_integration
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.integration_service as health_weight_integration

logger = core_logger.get_logger(__name__)

_GARMIN = health_data_sources_constants.DataSourceKind.GARMIN
_PATTERNS = (
    garmin_constants.BULK_IMPORT_DAYS_PATTERN,
    garmin_constants.BULK_IMPORT_NIGHTS_PATTERN,
    garmin_constants.BULK_IMPORT_HEALTH_STATUS_PATTERN,
    garmin_constants.BULK_IMPORT_BODY_PATTERN,
)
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
    read_member: activity_ingestion_integration.ArchiveMemberReader, member_names: Collection[str], pattern: str
) -> _Files:
    """Read the export's files of one kind; one that cannot be read is counted and costs only its own entries."""
    files = _Files()
    for name in sorted(name for name in member_names if _matches(name, pattern)):
        files.found += 1
        try:
            entries = json.loads(read_member(name, core_file_uploads.MAX_READ_MEMBER_BYTES) or b"")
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
    """Return a number of an entry without its decimals, as the sync stores it, if it is within the bounds."""
    number = _number(value, lowest, highest)
    return None if number is None else math.floor(number)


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


def _build_steps(entries: Iterable[object]) -> _Days[health_steps_contracts.HealthStepsImport]:
    """Build the steps of each day a summary counts them for."""
    days = _Days[health_steps_contracts.HealthStepsImport]()
    for entry in entries:
        if not isinstance(entry, dict):
            days.skipped += 1
        elif entry.get("totalSteps") is not None:
            days.add(
                health_steps_contracts.HealthStepsImport,
                {"date": entry.get("calendarDate"), "steps": entry["totalSteps"], "source": _GARMIN},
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
    entries: Iterable[object], summaries: Mapping[str, Mapping[str, Any]], statuses: Mapping[str, Mapping[str, Any]]
) -> _Days[health_sleep_contracts.HealthSleepImport]:
    """Build the nights, each with the resting heart rate and overnight HRV of its day.

    The export has a score only as a number where the sync stores a word, so those stay empty, as do the stages'
    timeline and the HRV status, which it does not have.

    Args:
        entries: The entries of the export's nights.
        summaries: The summary of each day.
        statuses: The health status of each day.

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
        offset = _utc_offset(summary)
        spo2 = _mapping(entry.get("spo2SleepSummary"))
        stress = _whole(entry.get("avgSleepStress"), 0, 100)
        naps = entry.get("napList")
        days.add(
            health_sleep_contracts.HealthSleepImport,
            {
                "date": entry.get("calendarDate"),
                "source": _GARMIN,
                "sleep_start_time_gmt": start,
                "sleep_end_time_gmt": end,
                "sleep_start_time_local": start + offset if start and offset is not None else None,
                "sleep_end_time_local": end + offset if end and offset is not None else None,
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
                "avg_spo2_percent": _whole(spo2.get("averageSPO2"), 70, 100),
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
            {"date": day[:10], "weight_kg": grams / 1000, "source": _GARMIN, **composition},
        )
    return days


def _store[RecordT: BaseModel](
    kind: activity_ingestion_integration.ImportItemKind,
    files: _Files,
    days: _Days[RecordT],
    fill: Callable[
        [uuid.UUID, health_data_sources_constants.DataSourceKind, Iterable[RecordT], Session],
        health_contracts.FilledRecords,
    ],
    user_id: uuid.UUID,
    db: Session,
) -> activity_ingestion_integration.ImportedHealth:
    """Stage the records of one kind and say what that did."""
    filled = fill(user_id, _GARMIN, days.records.values(), db)
    return activity_ingestion_integration.ImportedHealth(
        kind=kind,
        created=filled.created,
        updated=filled.updated,
        unchanged=filled.unchanged,
        skipped=days.skipped,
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
    summaries = _read(read_member, member_names, garmin_constants.BULK_IMPORT_DAYS_PATTERN)
    body = _read(read_member, member_names, garmin_constants.BULK_IMPORT_BODY_PATTERN)
    nights = _read(read_member, member_names, garmin_constants.BULK_IMPORT_NIGHTS_PATTERN)
    statuses = _read(read_member, member_names, garmin_constants.BULK_IMPORT_HEALTH_STATUS_PATTERN)
    # A health status says something about a night only.
    nights.failed += statuses.failed
    imported = []
    if summaries.found:
        imported.append(
            _store(
                activity_ingestion_integration.ImportItemKind.STEPS,
                summaries,
                _build_steps(summaries.entries),
                health_steps_integration.fill_health_steps,
                user_id,
                db,
            )
        )
    if body.found:
        imported.append(
            _store(
                activity_ingestion_integration.ImportItemKind.WEIGHT,
                body,
                _build_weigh_ins(body.entries),
                health_weight_integration.fill_health_weight,
                user_id,
                db,
            )
        )
    if nights.found:
        imported.append(
            _store(
                activity_ingestion_integration.ImportItemKind.SLEEP,
                nights,
                _build_nights(nights.entries, _by_day(summaries.entries), _by_day(statuses.entries)),
                health_sleep_integration.fill_health_sleep,
                user_id,
                db,
            )
        )
    return imported
