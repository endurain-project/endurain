"""ORM↔schema transformation for training zone sets.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.training.training_zones.models as training_zones_models
import modules.training.training_zones.schema as training_zones_schema


def to_read_schema(
    zone_set: training_zones_models.TrainingZoneSet,
) -> training_zones_schema.TrainingZoneSetRead:
    """Transform a zone set ORM row into its read schema.

    Args:
        zone_set: The ORM row.

    Returns:
        The zone set as a schema.
    """
    return training_zones_schema.TrainingZoneSetRead.model_validate(zone_set)
