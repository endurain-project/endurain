"""Collect ORM model contributions from installed training packages."""

import modules.training.training_thresholds.model_registry as training_thresholds_model_registry

MODEL_MODULES = (*training_thresholds_model_registry.MODEL_MODULES,)
