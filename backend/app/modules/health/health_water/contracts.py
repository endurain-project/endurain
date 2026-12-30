"""The water record the server writes for a data source, never serialized as a request or response body."""

import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_water.schema as health_water_schema


class HealthWaterImport(health_data_sources_contracts.SourcedImport, health_water_schema.HealthWaterCreate):
    """Water record a provider sync, an app's batch or a profile import hands over.

    Only a profile import reads the provenance it may carry; the writer's data source decides what is stored.
    """
