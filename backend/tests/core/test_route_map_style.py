"""A map URL that names a MapLibre style."""

import uuid

import pytest

import core.route_map as core_route_map
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_thumbnail.render as thumbnail_render
import modules.server_settings.schema as settings_schema
import modules.server_settings.tile_service as tile_service

STYLE_URL = "https://maps.example.com/style.json"


@pytest.mark.parametrize("url", [STYLE_URL, f"{STYLE_URL}?key=abc", "http://localhost:8080/Light.JSON"])
def test_a_style_url_is_recognised(url: str) -> None:
    assert core_route_map.is_map_style_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://tile.example.com/{z}/{x}/{y}.png",
        "https://tile.example.com/{z}/{x}/{y}.json",
        "https://maps.example.com/planet.pmtiles",
        "file:///style.json",
        "https://maps.example.com/tiles?file=style.json",
    ],
)
def test_other_urls_are_not_styles(url: str) -> None:
    assert not core_route_map.is_map_style_url(url)


def test_a_style_thumbnail_is_drawn_without_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no request may leave for a style URL")

    monkeypatch.setattr(core_route_map, "_ensure_safe_url", refuse)
    monkeypatch.setattr(core_route_map, "_pinned_get", refuse)
    line = activity_streams_contracts.RouteLine(
        activity_type=activity_constants.ActivityType.RUN, points=((40.0, -105.0), (40.01, -105.02))
    )
    data = thumbnail_render.render_activity_thumbnail(uuid.uuid4(), [line], tile_url=STYLE_URL, api_key="secret")
    assert data is not None
    assert data[8:12] == b"WEBP"


def test_the_settings_accept_a_style_url() -> None:
    assert settings_schema.ServerSettingsBase.validate_tileserver_url(STYLE_URL) == STYLE_URL


def test_a_style_url_is_not_resolved_when_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the server must not look the style host up")

    monkeypatch.setattr(tile_service.core_network, "url_rejection_reason", refuse)
    tile_service.reject_unsafe_tileserver(STYLE_URL)
