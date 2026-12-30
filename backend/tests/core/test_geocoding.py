"""Tests for the reverse-geocoding configuration and its mapping onto the substrate."""

import jasil.container as platform_container
import jasil.settings as jasil_settings
import pytest
from jasil.backends.geocoding_http import NullGeocoding

import core.config as core_config
import core.geocoding as core_geocoding


def _config(**overrides) -> core_geocoding.GeocodingConfig:
    values = dict(
        service=core_geocoding.GeocodingService.NOMINATIM,
        host=None,
        use_https=True,
        rate_limit=1.0,
    )
    values.update(overrides)
    return core_geocoding.GeocodingConfig(**values)


class TestToGeocodingSettings:
    def test_none_is_unset(self):
        assert core_geocoding.to_geocoding_settings(None) == jasil_settings.GeocodingSettings()

    @pytest.mark.parametrize(
        ("service", "default_host"),
        [
            (core_geocoding.GeocodingService.NOMINATIM, "nominatim.openstreetmap.org"),
            (core_geocoding.GeocodingService.PHOTON, "photon.komoot.io"),
        ],
    )
    def test_no_host_means_the_default_host(self, service, default_host):
        result = core_geocoding.to_geocoding_settings(_config(service=service))

        assert result.uri == f"{service.value}://{default_host}"

    def test_hosts_and_rate_limit_are_mapped(self):
        config = _config(service=core_geocoding.GeocodingService.PHOTON, host="photon.example.com", rate_limit=2.5)

        result = core_geocoding.to_geocoding_settings(config)

        assert result.uri == "photon://photon.example.com"
        assert result.rate_limit == 2.5

    def test_cleartext_uses_the_http_scheme(self):
        result = core_geocoding.to_geocoding_settings(_config(host="nominatim.example.org:8080", use_https=False))

        assert result.uri == "nominatim+http://nominatim.example.org:8080"

    def test_geocode_maps_co_is_a_nominatim_host_with_a_bearer_token(self):
        config = _config(service=core_geocoding.GeocodingService.GEOCODE, host="ignored.example.com", api_key="k")

        result = core_geocoding.to_geocoding_settings(config)

        assert result.uri == "nominatim://geocode.maps.co"
        assert result.credential == jasil_settings.GeocodingCredential(
            placement="header", name="Authorization", value="Bearer k"
        )

    @pytest.mark.parametrize(
        "service", [core_geocoding.GeocodingService.NOMINATIM, core_geocoding.GeocodingService.PHOTON]
    )
    def test_a_key_without_a_header_name_is_not_sent(self, service):
        result = core_geocoding.to_geocoding_settings(_config(service=service, api_key="k"))

        assert result.credential is None

    def test_a_path_and_a_key_header_reach_a_hosted_photon(self):
        config = _config(
            service=core_geocoding.GeocodingService.PHOTON,
            host="app.chibigeo.com",
            path="/v1/photon",
            api_key="k",
            api_key_header="X-Api-Key",
        )

        result = core_geocoding.to_geocoding_settings(config)

        assert result.uri == "photon://app.chibigeo.com/v1/photon"
        assert result.credential == jasil_settings.GeocodingCredential(placement="header", name="X-Api-Key", value="k")

    def test_a_key_header_without_a_key_sends_no_credential(self):
        assert core_geocoding.to_geocoding_settings(_config(api_key_header="X-Api-Key")).credential is None

    def test_geocode_maps_co_ignores_the_path_and_the_key_header(self):
        config = _config(
            service=core_geocoding.GeocodingService.GEOCODE, path="/v1", api_key="k", api_key_header="X-Api-Key"
        )

        result = core_geocoding.to_geocoding_settings(config)

        assert result.uri == "nominatim://geocode.maps.co"
        assert result.credential is not None
        assert result.credential.name == "Authorization"

    def test_geocode_maps_co_without_a_key_disables_geocoding(self, tmp_path):
        config = _config(service=core_geocoding.GeocodingService.GEOCODE)
        settings = jasil_settings.JasilSettings(
            data_dir=str(tmp_path), geocoding=core_geocoding.to_geocoding_settings(config)
        )

        platform = platform_container.build_platform(settings)
        try:
            assert isinstance(platform.geocoding, NullGeocoding)
        finally:
            platform.close()

    def test_user_agent_identifies_endurain(self):
        result = core_geocoding.to_geocoding_settings(_config())

        assert result.user_agent == f"Endurain/{core_config.API_VERSION} (ReverseGeocoding)"
