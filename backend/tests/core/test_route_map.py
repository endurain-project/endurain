"""Tests for the SSRF-safe static route-map renderer."""

import socket
from collections.abc import Iterator
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image
from staticmap import StaticMap
from staticmap.staticmap import _lat_to_y, _lon_to_x
from urllib3.exceptions import NewConnectionError, ReadTimeoutError

import core.route_map as core_route_map
from core.route_map import (
    RouteMapLine,
    RouteMapRenderRequest,
    TileFetchError,
    UnsafeTileServerError,
    _GuardedStaticMap,
    locate,
    render,
)

_TILE_HOST = "tiles.example.com"
_PUBLIC_ADDRESS = "93.184.216.34"
_OTHER_PUBLIC_ADDRESS = "93.184.216.35"


def _png_tile() -> bytes:
    tile = BytesIO()
    Image.new("RGB", (256, 256), "white").save(tile, "PNG")
    return tile.getvalue()


@pytest.fixture
def dns(monkeypatch):
    """Return a function that sets what the resolver answers for the tile host, counting the lookups."""
    lookups: list[str] = []

    def answer(*addresses: str) -> list[str]:
        def getaddrinfo(host, port, *args, **kwargs):
            lookups.append(host)
            if not addresses:
                raise socket.gaierror("Name or service not known")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in addresses]

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        return lookups

    return answer


class _TileServer:
    """The tile server the pinned connection pool dials: records the connections and answers tiles."""

    def __init__(self, body: bytes = b"tile", status: int = 200) -> None:
        self.body = body
        self.status = status
        self.first_statuses: Iterator[int] = iter(())
        self.pools: list[dict] = []
        self.requests: list[dict] = []
        self.closed = 0
        self.refusing: set[str] = set()
        self.error: Exception | None = None

    def pool(self, address, **kwargs):
        server = self
        server.pools.append({"address": address, **kwargs})

        class Pool:
            def request(self, method, target, **options):
                server.requests.append({"method": method, "target": target, **options})
                if address in server.refusing:
                    raise NewConnectionError(None, "Failed to establish a new connection: [Errno 111] refused")
                if server.error is not None:
                    raise server.error
                return SimpleNamespace(status=next(server.first_statuses, server.status), data=server.body)

            def close(self):
                server.closed += 1

        return Pool()


@pytest.fixture
def tile_server(monkeypatch):
    server = _TileServer(body=_png_tile())
    monkeypatch.setattr(core_route_map, "HTTPSConnectionPool", server.pool)
    return server


def _request(*lines: RouteMapLine) -> RouteMapRenderRequest:
    return RouteMapRenderRequest(
        lines=lines or (RouteMapLine(coordinates=((-9.0, 38.0), (-9.1, 38.1)), color="#00aa00"),),
        tile_url="https://tiles.example.com/{z}/{x}/{y}.png",
        background_color="#ffffff",
        headers={"User-Agent": "Endurain"},
        width=1200,
        height=400,
        line_width=4,
        marker_outer_color="#ffffff",
        marker_outer_radius=20,
        start_color="#00ff00",
        end_color="#ff0000",
        marker_inner_radius=13,
        quality=75,
        encoder_method=6,
    )


class TestRenderRouteMap:
    def test_renders_a_webp_image_from_the_tiles_of_the_validated_host(self, dns, tile_server):
        dns(_PUBLIC_ADDRESS)

        data = render(_request())

        image = Image.open(BytesIO(data))
        assert image.format == "WEBP"
        assert image.size == (1200, 400)

    def test_every_tile_request_has_a_bounded_timeout(self, dns, tile_server):
        dns(_PUBLIC_ADDRESS)

        render(_request())

        assert {request["timeout"] for request in tile_server.requests} == {_request().request_timeout_seconds}

    def test_rejects_a_private_tile_target_before_rendering(self, dns, tile_server):
        dns("10.0.0.5")

        with pytest.raises(UnsafeTileServerError):
            render(_request())

        assert tile_server.pools == []

    def test_resolves_the_tile_host_once_for_every_tile_of_a_render(self, dns, tile_server):
        lookups = dns(_PUBLIC_ADDRESS)

        render(_request())

        assert len(tile_server.requests) > 1
        assert lookups == [_TILE_HOST]
        assert {pool["address"] for pool in tile_server.pools} == {_PUBLIC_ADDRESS}

    def test_names_the_host_when_it_cannot_be_resolved(self, dns, caplog):
        dns()

        with pytest.raises(UnsafeTileServerError):
            render(_request())

        assert caplog.records[-1].host == _TILE_HOST

    def test_a_tile_server_that_does_not_serve_every_tile_fails_with_the_status_and_no_tile_url(
        self, dns, tile_server, capsys
    ):
        dns(_PUBLIC_ADDRESS)
        tile_server.status = 503
        request = _request()
        keyed = RouteMapRenderRequest(**{**request.__dict__, "tile_url": f"{request.tile_url}?api_key=secret-key"})

        with pytest.raises(TileFetchError) as raised:
            render(keyed)

        assert str(raised.value) == f"HTTP 503 ({len(tile_server.requests)} attempts)"
        assert raised.value.__cause__ is None and raised.value.__suppress_context__ is True
        printed = capsys.readouterr().out
        assert "request failed [503]" in printed
        assert "secret-key" not in printed and _TILE_HOST not in printed

    def test_a_connection_error_is_reported_by_its_class_name_without_its_text(self, dns, tile_server):
        dns(_PUBLIC_ADDRESS)
        tile_server.error = ReadTimeoutError(None, "/1/2/3.png?api_key=secret-key", "Read timed out.")

        with pytest.raises(TileFetchError) as raised:
            render(_request())

        assert str(raised.value) == f"ReadTimeoutError ({len(tile_server.requests)} attempts)"

    def test_every_reason_is_reported_with_its_count(self, dns, tile_server):
        dns(_PUBLIC_ADDRESS)
        tile_server.status = 403
        tile_server.first_statuses = iter([429, 429])

        with pytest.raises(TileFetchError) as raised:
            render(_request())

        assert str(raised.value) == f"HTTP 403 ({len(tile_server.requests) - 2} attempts), HTTP 429 (2 attempts)"

    def test_a_runtime_error_without_a_failed_tile_is_not_reported_as_one(self, dns, tile_server, monkeypatch):
        dns(_PUBLIC_ADDRESS)

        def fail(*_args):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(StaticMap, "_draw_base_layer", fail)

        with pytest.raises(RuntimeError, match="can't start new thread") as raised:
            render(_request())

        assert not isinstance(raised.value, TileFetchError)

    def test_a_render_dials_the_next_validated_address_when_one_refuses_the_connection(self, dns, tile_server):
        dns(_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS)
        tile_server.refusing = {_PUBLIC_ADDRESS}

        data = render(_request())

        assert Image.open(BytesIO(data)).format == "WEBP"
        assert {pool["address"] for pool in tile_server.pools} == {_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS}

    def test_fewer_than_two_coordinates_in_all_is_refused(self):
        short = _request(RouteMapLine(coordinates=((-9.0, 38.0),), color="#00aa00"))

        with pytest.raises(ValueError, match="two route coordinates"):
            render(short)

    def test_a_line_without_coordinates_is_refused(self):
        empty = RouteMapLine(coordinates=(), color="#00aa00")

        with pytest.raises(ValueError, match="no coordinates"):
            render(_request(empty, *_request().lines))

    def test_no_lines_are_refused(self):
        with pytest.raises(ValueError, match="two route coordinates"):
            render(RouteMapRenderRequest(**{**_request().__dict__, "lines": ()}))

    def test_each_line_is_drawn_in_its_colour_and_the_markers_sit_at_the_route_ends(
        self, dns, tile_server, monkeypatch
    ):
        dns(_PUBLIC_ADDRESS)
        drawn_lines, drawn_markers = [], []
        add_line, add_marker = StaticMap.add_line, StaticMap.add_marker
        monkeypatch.setattr(StaticMap, "add_line", lambda map_, line: (drawn_lines.append(line), add_line(map_, line)))
        monkeypatch.setattr(
            StaticMap, "add_marker", lambda map_, marker: (drawn_markers.append(marker), add_marker(map_, marker))
        )
        swim = RouteMapLine(coordinates=((-9.0, 38.0), (-9.1, 38.1)), color="#185fa5")
        transition = RouteMapLine(coordinates=((-9.1, 38.1),), color="#5f5e5a")
        ride = RouteMapLine(coordinates=((-9.2, 38.2), (-9.3, 38.3)), color="#466e15")

        render(_request(swim, transition, ride))

        assert [(line.coords, line.color, line.width) for line in drawn_lines] == [
            ([(-9.0, 38.0), (-9.1, 38.1)], "#185fa5", 4),
            ([(-9.2, 38.2), (-9.3, 38.3)], "#466e15", 4),
        ]
        assert [(marker.coord, marker.color) for marker in drawn_markers] == [
            ((-9.0, 38.0), "#ffffff"),
            ((-9.0, 38.0), "#00ff00"),
            ((-9.3, 38.3), "#ffffff"),
            ((-9.3, 38.3), "#ff0000"),
        ]


def _outline(line: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
    """Reduce a line to its ends and two corners of the box around it."""
    if len(line) < 2:
        return line
    longitudes, latitudes = zip(*line, strict=True)
    return (line[0], (min(longitudes), min(latitudes)), (max(longitudes), max(latitudes)), line[-1])


class TestLocate:
    @pytest.mark.parametrize(
        "lines",
        [
            [((-9.0, 38.0), (-9.2, 38.05), (-9.1, 38.1))],
            [((-9.0, 38.0), (-9.1, 38.1)), ((-9.1, 38.1),), ((-9.3, 38.3), (-9.2, 38.2))],
            [((12.0, 78.0),), ((12.4, 78.3), (12.1, 78.1))],
            [((-9.0, 38.0), (-9.0, 38.0))],
        ],
        ids=["bent", "several lines", "a lone first point", "standing still"],
    )
    def test_each_point_lies_where_the_renderer_draws_it(self, dns, tile_server, monkeypatch, lines):
        dns(_PUBLIC_ADDRESS)
        views = []
        draw_features = StaticMap._draw_features
        monkeypatch.setattr(
            StaticMap, "_draw_features", lambda map_, image: (views.append(map_), draw_features(map_, image))
        )
        route = [RouteMapLine(coordinates=line, color="#00aa00") for line in lines]
        render(_request(*route))
        [view] = views
        points = [point for line in lines for point in line]
        drawn = [
            (view._x_to_px(_lon_to_x(lon, view.zoom)) / 1200, view._y_to_px(_lat_to_y(lat, view.zoom)) / 400)
            for lon, lat in points
        ]

        outlines = [RouteMapLine(coordinates=_outline(line), color="#00aa00") for line in lines]

        for given in (route, outlines):
            found = [locate(given, point, width=1200, height=400, marker_radius=20) for point in points]

            # The renderer rounds to whole pixels.
            assert [x for x, _ in found] == pytest.approx([x for x, _ in drawn], abs=1 / 1200)
            assert [y for _, y in found] == pytest.approx([y for _, y in drawn], abs=1 / 400)

    @pytest.mark.parametrize("lines", [[], [RouteMapLine(coordinates=(), color="#00aa00")]])
    def test_a_route_that_is_not_drawn_is_refused(self, lines):
        with pytest.raises(ValueError, match="no coordinates"):
            locate(lines, (-9.0, 38.0), width=1200, height=400, marker_radius=20)


class TestGuardedStaticMap:
    @staticmethod
    def _map(tile_url: str = f"https://{_TILE_HOST}/{{z}}/{{x}}/{{y}}.png") -> _GuardedStaticMap:
        return _GuardedStaticMap(
            100,
            100,
            tile_url=tile_url,
            pinned_host=_TILE_HOST,
            pinned_addresses=(_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS),
        )

    def test_pins_each_request_to_the_validated_address(self, dns, tile_server):
        lookups = dns(_PUBLIC_ADDRESS)
        tile_server.body = b"tile"

        result = self._map().get("1/2/3", timeout=10, headers={})

        assert result == (200, b"tile")
        assert lookups == []
        assert tile_server.pools == [
            {"address": _PUBLIC_ADDRESS, "port": 443, "assert_hostname": _TILE_HOST, "server_hostname": _TILE_HOST}
        ]
        assert tile_server.requests == [
            {
                "method": "GET",
                "target": "/1/2/3.png",
                "headers": {"Host": _TILE_HOST},
                "timeout": 10,
                "redirect": False,
                "retries": False,
            }
        ]
        assert tile_server.closed == 1

    def test_uses_the_shared_default_timeout_when_staticmap_omits_one(self, tile_server):
        self._map().get("1/2/3", headers={})

        assert tile_server.requests[0]["timeout"] == _request().request_timeout_seconds

    def test_refuses_a_tile_url_on_another_host(self, tile_server):
        with pytest.raises(UnsafeTileServerError):
            self._map("https://other.example.com/{z}/{x}/{y}.png").get("1/2/3", headers={})

        assert tile_server.pools == []

    def test_dials_the_next_validated_address_when_one_refuses_the_connection(self, tile_server):
        tile_server.refusing = {_PUBLIC_ADDRESS}
        tile_server.body = b"tile"

        result = self._map().get("1/2/3", headers={})

        assert result == (200, b"tile")
        assert [pool["address"] for pool in tile_server.pools] == [_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS]
        assert tile_server.closed == 2

    def test_a_connection_every_address_refuses_raises_the_last_refusal(self, tile_server):
        tile_server.refusing = {_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS}

        with pytest.raises(NewConnectionError):
            self._map().get("1/2/3", headers={})

        assert [pool["address"] for pool in tile_server.pools] == [_PUBLIC_ADDRESS, _OTHER_PUBLIC_ADDRESS]

    def test_a_dropped_connection_is_not_dialled_again_on_another_address(self, tile_server):
        tile_server.error = ReadTimeoutError(None, "/1/2/3.png", "Read timed out.")

        with pytest.raises(ReadTimeoutError):
            self._map().get("1/2/3", headers={})

        assert [pool["address"] for pool in tile_server.pools] == [_PUBLIC_ADDRESS]

    def test_a_tile_that_cannot_be_fetched_is_logged_with_the_error_type_and_host_but_no_url(self, tile_server, caplog):
        tile_server.error = ReadTimeoutError(None, "/1/2/3.png?api_key=secret-key", "Read timed out.")

        with pytest.raises(ReadTimeoutError):
            self._map(f"https://{_TILE_HOST}/{{z}}/{{x}}/{{y}}.png?api_key=secret-key").get("1/2/3", headers={})

        [record] = [r for r in caplog.records if r.getMessage() == "Could not fetch a map tile"]
        assert (record.levelname, record.host, record.error_type) == ("WARNING", _TILE_HOST, "ReadTimeoutError")
        assert "secret-key" not in str(record.__dict__)
