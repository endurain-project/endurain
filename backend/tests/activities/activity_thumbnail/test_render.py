"""The thumbnail renderer against a real HTTP tile server: what it asks for, what it sends and what it draws."""

import io
import uuid

import pytest
from PIL import Image

import core.config as core_config
import core.exceptions as core_exceptions
import core.route_map as core_route_map
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_thumbnail.render as thumbnail_render

_TYPE = activity_constants.ActivityType
_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_ROUTE = [activity_streams_contracts.RouteLine(activity_type=_TYPE.RUN, points=((38.70, -9.10), (38.72, -9.14)))]


def _render(tile_url: str, **kwargs):
    return thumbnail_render.render_activity_thumbnail(_ID, _ROUTE, tile_url=tile_url, **kwargs)


class TestRender:
    def test_the_route_is_drawn_over_the_served_tiles_as_a_webp_of_the_thumbnail_size(self, tile_server):
        data = _render(tile_server.url(), user_agent="Endurain test")

        with Image.open(io.BytesIO(data)) as image:
            assert (image.format, image.size) == ("WEBP", (1200, 400))
        assert tile_server.requests
        assert {headers["user-agent"] for _, headers in tile_server.requests} == {"Endurain test"}

    def test_the_tiles_are_asked_for_by_zoom_column_and_row(self, tile_server):
        _render(tile_server.url())

        paths = [path for path, _ in tile_server.requests]
        assert all(len(path.strip("/").split("/")) == 3 and path.endswith(".png") for path in paths)

    def test_a_route_with_fewer_than_two_points_in_all_renders_nothing_and_asks_for_nothing(self, tile_server):
        one_point = activity_streams_contracts.RouteLine(activity_type=_TYPE.RUN, points=((1.0, 2.0),))
        for route in ([], [one_point]):
            assert thumbnail_render.render_activity_thumbnail(_ID, route, tile_url=tile_server.url()) is None

        assert tile_server.requests == []

    def test_a_stadia_url_without_a_key_renders_nothing_and_asks_for_nothing(self, tile_server):
        assert _render(tile_server.url("tiles.stadiamaps.com")) is None

        assert tile_server.requests == []

    def test_a_stadia_key_travels_in_the_authorization_header_and_never_in_the_url(self, tile_server):
        assert _render(tile_server.url("tiles.stadiamaps.com"), api_key="secret-key") is not None

        assert {headers["authorization"] for _, headers in tile_server.requests} == {"Stadia-Auth secret-key"}
        assert not any("secret-key" in path for path, _ in tile_server.requests)

    @pytest.mark.parametrize("host", ["notstadiamaps.com", "tiles.example.test"])
    def test_a_lookalike_host_gets_no_stadia_authorization_and_renders_without_a_key(self, tile_server, host):
        assert _render(tile_server.url(host)) is not None

        assert all("authorization" not in headers for _, headers in tile_server.requests)

    def test_a_key_for_another_provider_is_refused_over_plain_http_and_asks_for_nothing(self, tile_server):
        assert _render(tile_server.url("tiles.example.test"), api_key="secret-key") is None

        assert tile_server.requests == []

    def test_a_key_for_another_provider_travels_in_the_query_over_https(self, tls_tile_server):
        data = _render(tls_tile_server.url("tiles.example.test"), api_key="secret-key")

        assert data is not None
        assert {path.partition("?")[2] for path, _ in tls_tile_server.requests} == {"api_key=secret-key"}
        assert all("authorization" not in headers for _, headers in tls_tile_server.requests)

    def test_a_key_is_appended_after_an_existing_query_with_an_ampersand(self, tls_tile_server):
        url = tls_tile_server.url("tiles.example.test").replace(".png", ".png?style=day")

        assert _render(url, api_key="secret-key") is not None

        assert {path.partition("?")[2] for path, _ in tls_tile_server.requests} == {"style=day&api_key=secret-key"}

    def test_a_tile_server_that_fails_is_unavailable_and_the_error_leaves_no_key_behind(self, tile_server):
        tile_server.status = 500

        with pytest.raises(core_exceptions.ServiceUnavailableError) as raised:
            _render(tile_server.url("tiles.stadiamaps.com"), api_key="secret-key")

        assert raised.value.__cause__ is None and raised.value.__suppress_context__ is True
        assert "secret-key" not in repr(raised.value)

    def test_a_failing_tile_server_is_logged_with_its_status_and_neither_the_key_nor_the_host(
        self, tls_tile_server, caplog, capsys
    ):
        tls_tile_server.status = 403

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            _render(tls_tile_server.url("tiles.example.test"), api_key="secret-key")

        assert {path.partition("?")[2] for path, _ in tls_tile_server.requests} == {"api_key=secret-key"}
        [record] = [r for r in caplog.records if r.getMessage() == "Thumbnail generation failed"]
        assert (record.levelname, record.error_type) == ("WARNING", "TileFetchError")
        assert record.reason == f"HTTP 403 ({len(tls_tile_server.requests)} attempts)"
        output = capsys.readouterr().out + "".join(str(r.__dict__) for r in caplog.records)
        assert "secret-key" not in output and "tiles.example.test" not in output

    def test_a_tile_host_the_network_policy_refuses_is_a_processing_error_and_is_never_dialled(
        self, tile_server, monkeypatch, caplog
    ):
        monkeypatch.setattr(core_config.settings, "SSRF_ALLOWED_HOSTS", [])

        with pytest.raises(core_exceptions.ProcessingError):
            _render(tile_server.url())

        assert tile_server.requests == []
        [record] = [r for r in caplog.records if r.getMessage() == "Thumbnail generation failed"]
        assert record.error_type == "UnsafeTileServerError" and not hasattr(record, "reason")

    def test_a_url_template_with_other_placeholders_still_renders(self, tile_server):
        url = tile_server.url().replace("{z}/", "{s}/{z}/").replace(".png", "{r}.png")

        assert _render(url) is not None


class TestTrackColor:
    @pytest.mark.parametrize(
        ("activity_type", "color"),
        [
            (_TYPE.TRAIL_RUN, "#b42318"),
            (_TYPE.GRAVEL_RIDE, "#466e15"),
            (_TYPE.OPEN_WATER_SWIMMING, "#185fa5"),
            (_TYPE.SNOW_SHOEING, "#854f0b"),
            (_TYPE.MULTISPORT, "#0f6e56"),
            (_TYPE.TRANSITION, "#5f5e5a"),
        ],
    )
    def test_a_sport_is_drawn_in_the_colour_of_its_category_as_the_frontend_draws_it(self, activity_type, color):
        assert thumbnail_render.track_color(activity_type) == color


class TestLines:
    def test_each_line_is_drawn_in_the_colour_of_its_sport_in_longitude_latitude_order(self, monkeypatch):
        requests: list[core_route_map.RouteMapRenderRequest] = []
        monkeypatch.setattr(core_route_map, "render", lambda request: requests.append(request) or b"webp")
        swim = activity_streams_contracts.RouteLine(
            activity_type=_TYPE.OPEN_WATER_SWIMMING, points=((38.70, -9.10), (38.71, -9.11))
        )
        ride = activity_streams_contracts.RouteLine(activity_type=_TYPE.RIDE, points=((38.72, -9.12),))

        assert thumbnail_render.render_activity_thumbnail(
            _ID, [swim, ride], tile_url="https://tiles.test/{z}/{x}/{y}.png"
        )

        assert [request.lines for request in requests] == [
            (
                core_route_map.RouteMapLine(coordinates=((-9.10, 38.70), (-9.11, 38.71)), color="#185fa5"),
                core_route_map.RouteMapLine(coordinates=((-9.12, 38.72),), color="#466e15"),
            )
        ]


class TestLocate:
    def test_a_point_of_the_route_is_found_where_the_thumbnail_draws_it(self, tile_server):
        # The thumbnail marks the start of the route, so its marker shows where the renderer put that point.
        with Image.open(io.BytesIO(_render(tile_server.url()))) as image:
            pixels = image.convert("RGB")
            green = [
                (x, y)
                for x in range(pixels.width)
                for y in range(pixels.height)
                if (pixel := pixels.getpixel((x, y)))[1] > pixel[0] + 30 and pixel[1] > pixel[2] + 60
            ]
        drawn = (sum(x for x, _ in green) / len(green), sum(y for _, y in green) / len(green))

        outline = activity_streams_contracts.RouteOutline(lines=tuple(_ROUTE), point=(38.70, -9.10))
        x, y = thumbnail_render.locate_on_thumbnail(outline)

        assert (x * 1200, y * 400) == pytest.approx(drawn, abs=1.5)
