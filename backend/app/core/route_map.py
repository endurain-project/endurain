# pyright: reportMissingTypeStubs=false
"""Static-map route renderer with SSRF-safe outbound tile requests.

Lives in ``core`` rather than in the activities module because it performs raw
network egress: ``activities-no-raw-egress`` in ``.importlinter`` forbids the
domain from importing ``staticmap`` / ``requests`` directly, so the outbound
call sits behind this host-owned seam next to the ``core.network`` host checks
it enforces.
"""

import re
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urlparse, urlunparse

from staticmap import CircleMarker, Line, StaticMap
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool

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
    tile_url: str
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


def _pinned_get(url: str, address: str, *, timeout: float, headers: dict[str, str]) -> tuple[int, bytes]:
    """Fetch a URL by validated IP while preserving its HTTP and TLS hostname."""
    parsed = urlparse(url)
    hostname = parsed.hostname
    if hostname is None:
        raise UnsafeTileServerError("URL has no hostname")

    request_headers = dict(headers)
    request_headers["Host"] = parsed.netloc.rsplit("@", maxsplit=1)[-1]
    target = urlunparse(("", "", parsed.path or "/", parsed.params, parsed.query, ""))
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    pool: HTTPConnectionPool
    if parsed.scheme.lower() == "https":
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
            headers=request_headers,
            timeout=timeout,
            redirect=False,
            retries=False,
        )
        return response.status, response.data
    finally:
        pool.close()


class _GuardedStaticMap(StaticMap):
    """StaticMap variant that dials one validated address and refuses redirects.

    The tile host is resolved and checked once per render; every tile request reuses that address, so a render
    makes one DNS lookup instead of one per tile and a name that changes its answer mid-render cannot redirect it.
    """

    def __init__(self, *args: Any, pinned_host: str, pinned_address: str, **kwargs: Any) -> None:
        """Build the map for tiles served by one validated host.

        Args:
            *args: Positional ``StaticMap`` arguments.
            pinned_host: The only host tile URLs may name.
            pinned_address: The validated address of ``pinned_host`` every tile request dials.
            **kwargs: Keyword ``StaticMap`` arguments.
        """
        super().__init__(*args, **kwargs)
        self._pinned_host = pinned_host
        self._pinned_address = pinned_address

    def get(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
        **requests_options: object,
    ) -> tuple[int, bytes]:
        """Fetch one validated tile without following redirects.

        Args:
            url: The tile URL.
            timeout: The tile request timeout ``StaticMap`` was built with, when it has one.
            headers: The request headers ``StaticMap`` was built with.
            **requests_options: Other ``requests.get`` options the base fetch takes; the pinned fetch has none.

        Returns:
            The status code and body of the tile response.
        """
        if urlparse(url).hostname != self._pinned_host:
            raise UnsafeTileServerError("URL names a host other than the validated tile host")
        return _pinned_get(
            url, self._pinned_address, timeout=timeout or _DEFAULT_TILE_REQUEST_TIMEOUT_SECONDS, headers=headers or {}
        )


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
    """
    if sum(len(line.coordinates) for line in request.lines) < 2:
        raise ValueError("At least two route coordinates are required")
    if any(not line.coordinates for line in request.lines):
        raise ValueError("A route line has no coordinates")

    sample_url = request.tile_url.format(z=0, x=0, y=0)
    addresses = _ensure_safe_url(sample_url)
    static_map = _GuardedStaticMap(
        request.width,
        request.height,
        url_template=request.tile_url,
        tile_request_timeout=request.request_timeout_seconds,
        background_color=request.background_color,
        headers=request.headers,
        pinned_host=urlparse(sample_url).hostname or "",
        pinned_address=addresses[0],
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
