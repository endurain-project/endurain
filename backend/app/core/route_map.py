# pyright: reportMissingTypeStubs=false
"""Static-map route renderer with SSRF-safe outbound tile requests.

Lives in ``core`` rather than in the activities module because it performs raw
network egress: ``activities-no-raw-egress`` in ``.importlinter`` forbids the
domain from importing ``staticmap`` / ``requests`` directly, so the outbound
call sits behind this host-owned seam next to the ``core.network`` host checks
it enforces.
"""

import math
import re
import threading
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urlparse, urlunparse

from staticmap import CircleMarker, Line, StaticMap
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, HTTPError

import core.logger as core_logger
import core.network as core_network

logger = core_logger.get_logger(__name__)

_DEFAULT_TILE_REQUEST_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class RouteMapLine:
    """One line of a route map, in its own colour."""

    coordinates: tuple[tuple[float, float], ...]
    color: str


@dataclass(frozen=True)
class RouteMapRenderRequest:
    """Renderer-neutral request to render a route, made of one or more lines, over map tiles."""

    lines: tuple[RouteMapLine, ...]
    #: None draws the route on the background colour alone.
    tile_url: str | None
    background_color: str
    headers: dict[str, str]
    width: int
    height: int
    line_width: int
    marker_outer_color: str
    marker_outer_radius: int
    start_color: str
    end_color: str
    marker_inner_radius: int
    quality: int
    encoder_method: int
    request_timeout_seconds: float = _DEFAULT_TILE_REQUEST_TIMEOUT_SECONDS


class UnsafeTileServerError(ValueError):
    """Raised when a tile URL violates the shared outbound-network policy."""


class TileFetchError(RuntimeError):
    """Raised when the tile server did not serve every tile of a map; the message counts the failures by reason."""


def is_map_style_url(url: str) -> bool:
    """Return whether a map URL names a MapLibre style, which only the browser can draw.

    Args:
        url: The configured map URL.

    Returns:
        True for an ``http(s)`` URL without placeholders whose path ends in ``.json``.
    """
    if "{" in url:
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() in {"http", "https"} and parsed.path.lower().endswith(".json")


def normalise_tile_url(url: str) -> str:
    """Convert a Leaflet tile URL template to staticmap format.

    staticmap uses Python's str.format() with only {z}, {x}, {y}
    substitutions. Any other placeholders (e.g. {s} for subdomains,
    {r} for retina tiles) cause a KeyError at render time.

    This function:
    - Replaces {s} with the literal subdomain 'a'
    - Removes {r} (retina suffix — not needed for thumbnails)
    - Escapes any remaining unknown placeholders so they are
      passed through as literal strings.

    Args:
        url: Leaflet-style tile URL template.

    Returns:
        Tile URL safe for use with staticmap.
    """
    # The OSM default no longer uses {s}, but custom providers and older
    # stored URLs may; staticmap can't rotate subdomains, so pin it to 'a'.
    url = re.sub(r"\{s\}", "a", url, flags=re.IGNORECASE)
    # Remove {r} retina placeholder (e.g. Stadia Maps)
    url = re.sub(r"\{r\}", "", url, flags=re.IGNORECASE)
    # Escape any remaining unknown {placeholders} that are not
    # the three staticmap knows about ({z}, {x}, {y})
    url = re.sub(
        r"\{(?!z\}|x\}|y\})([^{}]+)\}",
        lambda m: "{{" + m.group(1) + "}}",
        url,
    )
    return url


def _ensure_safe_url(url: str) -> tuple[str, ...]:
    """Resolve a tile URL or reject one that could target an internal service."""
    addresses, reason = core_network.resolve_url_addresses(url, purpose="activity_thumbnail_tile")
    if reason is not None:
        # The host is public configuration, unlike the query string, which can carry the API key.
        logger.warning(
            "Rejected an unsafe activity thumbnail tile URL",
            extra=core_logger.context(reason=reason, host=urlparse(url).hostname),
        )
        raise UnsafeTileServerError(reason)
    return addresses


def _pinned_get(url: str, addresses: tuple[str, ...], *, timeout: float, headers: dict[str, str]) -> tuple[int, bytes]:
    """Fetch a URL from its validated addresses while preserving its HTTP and TLS hostname.

    The addresses are dialled in turn until one accepts the connection, as a client resolving the name itself would. A
    connection that was accepted and then failed is not sent again to another address.

    Args:
        url: The URL to fetch.
        addresses: The validated addresses of the URL's host, at least one.
        timeout: Seconds to wait to connect and for each read.
        headers: The request headers.

    Returns:
        The status code and body of the response.

    Raises:
        UnsafeTileServerError: When the URL has no hostname.
        ConnectTimeoutError: When no address accepts the connection; the last address's refusal.
    """
    parsed = urlparse(url)
    hostname = parsed.hostname
    if hostname is None:
        raise UnsafeTileServerError("URL has no hostname")

    request_headers = dict(headers)
    request_headers["Host"] = parsed.netloc.rsplit("@", maxsplit=1)[-1]
    target = urlunparse(("", "", parsed.path or "/", parsed.params, parsed.query, ""))
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    *others, last = addresses
    for address in others:
        try:
            return _get_from_address(parsed.scheme, hostname, address, port, target, timeout, request_headers)
        except ConnectTimeoutError:
            # NewConnectionError (refused, unreachable) is a ConnectTimeoutError too.
            continue
    return _get_from_address(parsed.scheme, hostname, last, port, target, timeout, request_headers)


def _get_from_address(
    scheme: str, hostname: str, address: str, port: int, target: str, timeout: float, headers: dict[str, str]
) -> tuple[int, bytes]:
    """Send one GET to one address, without redirects or retries, presenting ``hostname`` for TLS."""
    pool: HTTPConnectionPool
    if scheme.lower() == "https":
        pool = HTTPSConnectionPool(
            address,
            port=port,
            assert_hostname=hostname,
            server_hostname=hostname,
        )
    else:
        pool = HTTPConnectionPool(address, port=port)

    try:
        response = pool.request(
            "GET",
            target,
            headers=headers,
            timeout=timeout,
            redirect=False,
            retries=False,
        )
        return response.status, response.data
    finally:
        pool.close()


class _GuardedStaticMap(StaticMap):
    """StaticMap variant that dials only the validated addresses of one host and refuses redirects.

    The tile host is resolved and checked once per render; every tile request reuses those addresses, so a render
    makes one DNS lookup instead of one per tile and a name that changes its answer mid-render cannot redirect it.

    StaticMap prints the URL of every tile that fails and puts it in its error, and the real one can carry the API key.
    It is therefore given only the tile's coordinates, which ``get`` turns into the real URL.
    """

    def __init__(
        self, *args: Any, tile_url: str, pinned_host: str, pinned_addresses: tuple[str, ...], **kwargs: Any
    ) -> None:
        """Build the map for tiles served by one validated host.

        Args:
            *args: Positional ``StaticMap`` arguments.
            tile_url: The tile URL template, with ``{z}``, ``{x}`` and ``{y}``.
            pinned_host: The only host tile URLs may name.
            pinned_addresses: The validated addresses of ``pinned_host``, which every tile request dials in turn.
            **kwargs: Keyword ``StaticMap`` arguments.
        """
        super().__init__(*args, url_template="{z}/{x}/{y}", **kwargs)
        self._tile_url = tile_url
        self._pinned_host = pinned_host
        self._pinned_addresses = pinned_addresses
        self._failures: Counter[str] = Counter()
        # StaticMap fetches tiles from several threads.
        self._failures_lock = threading.Lock()

    def _count_failure(self, reason: str) -> None:
        with self._failures_lock:
            self._failures[reason] += 1

    def get(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
        **requests_options: object,
    ) -> tuple[int, bytes]:
        """Fetch one validated tile without following redirects, counting a failure by its reason.

        Args:
            url: What StaticMap takes for the tile's URL: its coordinates, as ``z/x/y``.
            timeout: The tile request timeout ``StaticMap`` was built with, when it has one.
            headers: The request headers ``StaticMap`` was built with.
            **requests_options: Other ``requests.get`` options the base fetch takes; the pinned fetch has none.

        Returns:
            The status code and body of the tile response.

        Raises:
            UnsafeTileServerError: When the tile URL names another host.
            HTTPError: When the tile server could not be reached or dropped the connection.
            OSError: When the connection failed below urllib3.
        """
        z, x, y = url.split("/")
        tile_url = self._tile_url.format(z=z, x=x, y=y)
        try:
            if urlparse(tile_url).hostname != self._pinned_host:
                raise UnsafeTileServerError("URL names a host other than the validated tile host")
            status, content = _pinned_get(
                tile_url,
                self._pinned_addresses,
                timeout=timeout or _DEFAULT_TILE_REQUEST_TIMEOUT_SECONDS,
                headers=headers or {},
            )
        except (HTTPError, OSError) as err:
            # StaticMap swallows the error and retries the tile, so it is recorded here. Only its type is: the message
            # can carry the tile URL, whose query can carry the API key.
            self._count_failure(type(err).__name__)
            logger.warning(
                "Could not fetch a map tile",
                extra=core_logger.context(host=self._pinned_host, error_type=type(err).__name__),
            )
            raise
        except Exception as err:
            self._count_failure(type(err).__name__)
            raise
        if status != 200:
            self._count_failure(f"HTTP {status}")
        return status, content

    def _draw_base_layer(self, image: Any) -> None:
        """Draw the tiles under the map, refusing a map the tile server did not serve every tile of.

        Args:
            image: The Pillow map image StaticMap pastes the tiles into.

        Raises:
            TileFetchError: When a tile was still not served after StaticMap's retries.
            RuntimeError: When drawing failed without a failed tile.
        """
        try:
            super()._draw_base_layer(image)
        except RuntimeError:
            if not self._failures:
                raise
            reasons = ", ".join(f"{reason} ({count} attempts)" for reason, count in self._failures.most_common())
            raise TileFetchError(reasons) from None


def _tile_position(longitude: float, latitude: float, zoom: int) -> tuple[float, float]:
    """Project a coordinate the way map tiles are numbered (Web Mercator).

    Args:
        longitude: The longitude in degrees.
        latitude: The latitude in degrees.
        zoom: The zoom level.

    Returns:
        The tile column and row it lies in, with the fraction of the tile before it.
    """
    tiles = 2**zoom
    radians = math.radians(latitude)
    return (longitude + 180) / 360 * tiles, (1 - math.asinh(math.tan(radians)) / math.pi) / 2 * tiles


def locate(
    lines: Sequence[RouteMapLine],
    coordinate: tuple[float, float],
    *,
    width: int,
    height: int,
    marker_radius: int,
) -> tuple[float, float]:
    """Return where a coordinate lies on the map :func:`render` draws of a route, without drawing it.

    The view of a map depends only on the ends of the route and on how far each line reaches, so a line may be given as
    its ends and two corners of the box around it.

    Args:
        lines: The lines of the route, in order.
        coordinate: The ``(longitude, latitude)`` to find.
        width: The width of the map in pixels.
        height: The height of the map in pixels.
        marker_radius: The outer radius of the start and end markers, which the map leaves room for.

    Returns:
        The share of the width from the left and of the height from the top.

    Raises:
        ValueError: When there is no line, or a line has no coordinates.
    """
    if not lines or any(not line.coordinates for line in lines):
        raise ValueError("A route line has no coordinates")
    view = StaticMap(width, height)
    for line in lines:
        if len(line.coordinates) >= 2:
            view.add_line(Line(line.coordinates, line.color, 1))
    for end in (lines[0].coordinates[0], lines[-1].coordinates[-1]):
        view.add_marker(CircleMarker(end, lines[0].color, marker_radius))

    # What ``StaticMap.render`` shows when it is given neither a zoom nor a centre.
    zoom = view._calculate_zoom()
    west, south, east, north = view.determine_extent(zoom=zoom)
    centre_x, centre_y = _tile_position((west + east) / 2, (south + north) / 2, zoom)
    x, y = _tile_position(*coordinate, zoom)
    return (x - centre_x) * view.tile_size / width + 0.5, (y - centre_y) * view.tile_size / height + 0.5


class _PlainStaticMap(StaticMap):
    """StaticMap variant that draws the route on the background colour alone."""

    def _draw_base_layer(self, image: Any) -> None:
        """Fetch no tiles.

        Args:
            image: The Pillow map image, left as it is.
        """


def render(request: RouteMapRenderRequest) -> bytes:
    """Render one route as WebP bytes, each line in its colour, marked at the route's start and end.

    A line with fewer than two coordinates is not drawn. The start markers sit on the first coordinate of the first
    line, the end markers on the last coordinate of the last line.

    Args:
        request: The route geometry, tile source, and encoding options.

    Returns:
        The rendered map as WebP-encoded bytes.

    Raises:
        ValueError: When fewer than two coordinates are supplied across the lines, or a line has none.
        UnsafeTileServerError: When the tile URL targets a non-public address.
        TileFetchError: When the tile server did not serve every tile.
    """
    if sum(len(line.coordinates) for line in request.lines) < 2:
        raise ValueError("At least two route coordinates are required")
    if any(not line.coordinates for line in request.lines):
        raise ValueError("A route line has no coordinates")

    static_map: StaticMap
    if request.tile_url is None:
        static_map = _PlainStaticMap(request.width, request.height, background_color=request.background_color)
    else:
        sample_url = request.tile_url.format(z=0, x=0, y=0)
        addresses = _ensure_safe_url(sample_url)
        static_map = _GuardedStaticMap(
            request.width,
            request.height,
            tile_url=request.tile_url,
            tile_request_timeout=request.request_timeout_seconds,
            background_color=request.background_color,
            headers=request.headers,
            pinned_host=urlparse(sample_url).hostname or "",
            pinned_addresses=addresses,
        )
    for line in request.lines:
        if len(line.coordinates) >= 2:
            static_map.add_line(Line(list(line.coordinates), line.color, request.line_width))
    start = request.lines[0].coordinates[0]
    end = request.lines[-1].coordinates[-1]
    static_map.add_marker(CircleMarker(start, request.marker_outer_color, request.marker_outer_radius))
    static_map.add_marker(CircleMarker(start, request.start_color, request.marker_inner_radius))
    static_map.add_marker(CircleMarker(end, request.marker_outer_color, request.marker_outer_radius))
    static_map.add_marker(CircleMarker(end, request.end_color, request.marker_inner_radius))

    image = static_map.render()
    buffer = BytesIO()
    image.save(buffer, "WEBP", quality=request.quality, method=request.encoder_method)
    return buffer.getvalue()
