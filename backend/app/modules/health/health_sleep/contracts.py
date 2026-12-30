"""The sleep record the server writes for a data source, never serialized as a request or response body.

It carries what a client never sets: whose the scores are and Garmin Connect's id of the night.
"""

from collections.abc import Sequence
from typing import ClassVar

from pydantic import Field, StrictStr

import core.partial_update as core_partial_update
import core.types as core_types
import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_sleep.schema as health_sleep_schema


class HealthSleepStageImport(health_sleep_schema.HealthSleepStageWrite):
    """A sleep stage the server writes; a profile import may hand over the stored number."""

    stage_type: health_sleep_schema.StoredSleepStageType | None = Field(default=None, description="Type of sleep stage")
    start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of the stage")
    end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of the stage")


class HealthSleepImport(health_data_sources_contracts.SourcedImport, health_sleep_schema.HealthSleepWrite):
    """Sleep record a provider sync, an app's batch or a profile import hands over.

    Only a profile import reads the provenance it may carry; the writer's data source decides what is stored.

    Attributes:
        sleep_score_origin (SleepScoreOrigin | None): Who computed the scores.
        garminconnect_sleep_id (StrictStr | None): Garmin Connect sleep record ID.
    """

    sleep_score_origin: health_sleep_schema.SleepScoreOrigin | None = Field(
        default=None, description="Who computed the sleep scores"
    )
    garminconnect_sleep_id: StrictStr | None = Field(
        default=None, min_length=1, description="Garmin Connect sleep record ID"
    )
    sleep_start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of sleep")
    sleep_end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of sleep")
    sleep_stages: Sequence[HealthSleepStageImport] | None = Field(
        default=None,
        max_length=health_sleep_schema.MAX_SLEEP_STAGES,
        description=health_sleep_schema.SLEEP_STAGES_DESCRIPTION,
    )


class HealthSleepImportUpdate(core_partial_update.NotClearable, health_sleep_schema.HealthSleepWrite):
    """Fields the server changes on a sleep record.

    Attributes:
        sleep_score_origin (SleepScoreOrigin | None): Who computed the scores.
        garminconnect_sleep_id (StrictStr | None): Garmin Connect sleep record ID.
    """

    not_clearable: ClassVar[tuple[str, ...]] = health_sleep_schema.HealthSleepUpdate.not_clearable

    sleep_score_origin: health_sleep_schema.SleepScoreOrigin | None = Field(
        default=None, description="Who computed the sleep scores"
    )
    garminconnect_sleep_id: StrictStr | None = Field(
        default=None, min_length=1, description="Garmin Connect sleep record ID"
    )
    sleep_start_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="Start time of sleep")
    sleep_end_time_gmt: core_types.ImportedInstant | None = Field(default=None, description="End time of sleep")
    sleep_stages: Sequence[HealthSleepStageImport] | None = Field(
        default=None,
        max_length=health_sleep_schema.MAX_SLEEP_STAGES,
        description=health_sleep_schema.SLEEP_STAGES_DESCRIPTION,
    )
