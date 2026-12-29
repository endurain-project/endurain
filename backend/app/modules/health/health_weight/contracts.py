"""The weight record the server writes for a data source, never serialized as a request or response body."""

import modules.health.health_data_sources.contracts as health_data_sources_contracts
import modules.health.health_weight.schema as health_weight_schema


class HealthWeightImport(health_data_sources_contracts.SourcedImport, health_weight_schema.HealthWeightCreate):
    """Weight record a provider sync, an app's batch or a profile import hands over.

    Only a profile import reads the provenance it may carry; the writer's data source decides what is stored.
    """
