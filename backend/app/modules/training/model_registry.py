"""Collect ORM model contributions from installed training packages."""

import modules.training.training_load.model_registry as training_load_model_registry
import modules.training.training_thresholds.model_registry as training_thresholds_model_registry
import modules.training.training_zones.model_registry as training_zones_model_registry

MODEL_MODULES = (
    *training_load_model_registry.MODEL_MODULES,
    *training_thresholds_model_registry.MODEL_MODULES,
    *training_zones_model_registry.MODEL_MODULES,
)
