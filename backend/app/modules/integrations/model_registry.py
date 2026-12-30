"""Collect ORM model contributions from the integrations packages."""

import modules.integrations.garmin.model_registry as garmin_model_registry
import modules.integrations.strava.model_registry as strava_model_registry

MODEL_MODULES = (
    *garmin_model_registry.MODEL_MODULES,
    *strava_model_registry.MODEL_MODULES,
)
