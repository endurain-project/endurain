"""Both providers register themselves on the activities provider registry.

The registration is what replaced ingestion importing Strava and Garmin. If a
provider stops registering, refresh silently returns nothing for it — so the
wiring is asserted rather than assumed.
"""

import pytest

import core.sync_range as core_sync_range
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.integration_service as garmin_provider_registry
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.integration_service as strava_integration


@pytest.fixture(autouse=True)
def _empty_registry():
    provider_registry.clear()
    yield
    provider_registry.clear()


class TestProviderRegistration:
    def test_strava_registers_itself(self):
        strava_integration.register_activity_provider()

        assert [p.name for p in provider_registry.registered()] == [strava_constants.PROVIDER_NAME]

    def test_garmin_registers_itself(self):
        garmin_provider_registry.register_activity_provider()

        assert [p.name for p in provider_registry.registered()] == [garmin_constants.PROVIDER_NAME]

    def test_the_two_providers_do_not_collide(self):
        strava_integration.register_activity_provider()
        garmin_provider_registry.register_activity_provider()

        assert len(provider_registry.registered()) == 2

    def test_registering_twice_is_idempotent(self):
        """Both entrypoints register; a re-run must not double the fetch."""
        strava_integration.register_activity_provider()
        strava_integration.register_activity_provider()

        assert len(provider_registry.registered()) == 1

    def test_both_providers_walk_activities_in_checkpoint_sized_chunks(self):
        strava_integration.register_activity_provider()
        garmin_provider_registry.register_activity_provider()

        assert {p.name: p.window for p in provider_registry.registered()} == {
            strava_constants.PROVIDER_NAME: core_sync_range.WindowLimit(None),
            garmin_constants.PROVIDER_NAME: core_sync_range.WindowLimit(None),
        }
