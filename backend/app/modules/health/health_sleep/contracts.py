"""Typed seams of the sleep records for other modules, never serialized as a request or response body.

The sleep records the server writes itself carry the provenance (``source``) a client never sets; every
server-side writer of ``source`` takes one of their shapes. ``HealthSleepNew`` and ``HealthSleepChange`` name what
the service and crud accept from either writer: a client's request body or one of these shapes.
``RestingHeartRateStats`` is what the training thresholds read of a user's nights.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import ClassVar

from pydantic import Field, StrictStr

import core.partial_update as core_partial_update
import core.types as core_types
import modules.health.health_sleep.schema as health_sleep_schema


class HealthSleepStageImport(health_sleep_schema.HealthSleepStageWrite):
    """A sleep stage the server writes: a provider sync or a profile import, which may hand over the stored number."""

    stage_type: health_sleep_schema.StoredSleepStageType | None = Field(default=None, description="Type of sleep stage")
    start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of the stage")
    end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of the stage")


class HealthSleepImport(health_sleep_schema.HealthSleepWrite):
    """Sleep record written by the server itself: a provider sync or a profile import.

    Unlike :class:`HealthSleepCreate` it carries the provenance, which a client never sets. Every
    server-side writer of ``source`` takes ``Health<Kind>Import`` (create) or ``Health<Kind>ImportUpdate``.

    Attributes:
        garminconnect_sleep_id (StrictStr | None): Garmin Connect sleep record ID.
        source (Source): The source the record came from; ``manual`` when none is given.
    """

    garminconnect_sleep_id: StrictStr | None = Field(
        default=None, min_length=1, description="Garmin Connect sleep record ID"
    )
    source: health_sleep_schema.Source = Field(
        default=health_sleep_schema.Source.MANUAL, validate_default=True, description="Source of the sleep data"
    )
    sleep_start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of sleep")
    sleep_end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of sleep")
    sleep_stages: Sequence[HealthSleepStageImport] | None = Field(
        default=None,
        max_length=health_sleep_schema.MAX_SLEEP_STAGES,
        description=health_sleep_schema.SLEEP_STAGES_DESCRIPTION,
    )


class HealthSleepImportUpdate(core_partial_update.NotClearable, health_sleep_schema.HealthSleepWrite):
    """Fields a provider sync or a profile import changes on a sleep record, provenance included.

    Attributes:
        garminconnect_sleep_id (StrictStr | None): Garmin Connect sleep record ID.
        source (Source | None): The source the record came from.
    """

    not_clearable: ClassVar[tuple[str, ...]] = (*health_sleep_schema.HealthSleepUpdate.not_clearable, "source")

    garminconnect_sleep_id: StrictStr | None = Field(
        default=None, min_length=1, description="Garmin Connect sleep record ID"
    )
    source: health_sleep_schema.Source | None = Field(default=None, description="Source of the sleep data")
    sleep_start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of sleep")
    sleep_end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of sleep")
    sleep_stages: Sequence[HealthSleepStageImport] | None = Field(
        default=None,
        max_length=health_sleep_schema.MAX_SLEEP_STAGES,
        description=health_sleep_schema.SLEEP_STAGES_DESCRIPTION,
    )


#: A sleep record to create: a client's, or the server's own from a provider sync or a profile import.
HealthSleepNew = health_sleep_schema.HealthSleepCreate | HealthSleepImport


#: A sleep change to apply: a client's PATCH, or the server's own from a provider sync or a profile import.
HealthSleepChange = health_sleep_schema.HealthSleepUpdate | HealthSleepImportUpdate


@dataclass(frozen=True, kw_only=True)
class RestingHeartRateStats:
    """The resting heart rate of a user's nights in a date range.

    Attributes:
        median: The median resting heart rate, in bpm; can have a fraction.
        nights: How many nights had a resting heart rate.
        latest_date: The date of the latest of those nights.
    """

    median: float
    nights: int
    latest_date: date
