"""ORM↔schema transformation for training thresholds.

``crud`` calls these at its edges so ORM rows never leave the persistence layer.
"""

import modules.training.training_thresholds.models as training_thresholds_models
import modules.training.training_thresholds.schema as training_thresholds_schema


def to_read_schema(
    threshold: training_thresholds_models.TrainingThreshold,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Transform a threshold ORM row into its read schema.

    Args:
        threshold: The ORM row.

    Returns:
        The threshold as a schema.
    """
    return training_thresholds_schema.TrainingThresholdRead.model_validate(threshold)
