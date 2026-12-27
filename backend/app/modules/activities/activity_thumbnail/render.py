"""Render activity map thumbnails.

Renders a static WebP map image (OpenStreetMap tiles + one polyline per line of the
activity route, each in its sport's colour) as raw bytes, and nothing else: persisting the bytes goes through
the platform ``StorageProvider`` in ``service.py``, and addressing them (storage
key, signed URL) lives in ``signing.py``. Keeping this module purely
bytes-in/bytes-out means the read path never has to import the rendering stack.
"""

import uuid
from collections.abc import Sequence
from urllib.parse import urlparse

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.route_map as core_route_map
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.server_settings.constants as server_settings_constants
from core.route_map import RouteMapLine, RouteMapRenderRequest, normalise_tile_url

logger = core_logger.get_logger(__name__)

# Thumbnail geometry and encoding. 1200x400 keeps the map crisp in the large
# desktop feed/detail cards; WebP at quality 75 keeps the file small.
THUMBNAIL_WIDTH = 1200
THUMBNAIL_HEIGHT = 400
THUMBNAIL_CONTENT_TYPE = "image/webp"
_THUMBNAIL_QUALITY = 75
# WebP encoder effort (0-6). 6 searches hardest for the smallest file at a given
# quality — identical visual result, fewer bytes; the extra CPU is negligible for
# a one-time background render.
_THUMBNAIL_METHOD = 6

DEFAULT_BG_COLOR = "#dddddd"

# Visual constants mirroring the frontend map (design tokens):
# track = the sport's colour (see ``track_color``), start marker = --color-goal, finish marker = --color-hr.
# staticmap's CircleMarker has no stroke, so the white "border" the frontend gets
# from the frontend map is drawn as a larger white circle behind the coloured dot.
_LINE_WIDTH = 4
_MARKER_OUTER_COLOR = "#ffffff"
_MARKER_OUTER_RADIUS = 20
_START_COLOR = "#639922"  # --color-goal (green)
_END_COLOR = "#e24b4a"  # --color-hr (red)
_MARKER_INNER_RADIUS = 13

# Track colours mirroring the frontend's activity tokens (``--color-activity-<category>-text`` in
# ``frontend/src/assets/main.css``) and its category grouping (``activityBadgeCategory`` in ``activityType.ts``).
_RUNNING_COLOR = "#b42318"
_CYCLING_COLOR = "#466e15"
_SWIMMING_COLOR = "#185fa5"
_HIKING_COLOR = "#854f0b"
_MULTISPORT_COLOR = "#0f6e56"
_OTHER_COLOR = "#5f5e5a"

_SPORT_COLORS: dict[str, str] = {
    "run": _RUNNING_COLOR,
    "bike": _CYCLING_COLOR,
    "swim": _SWIMMING_COLOR,
    "walk": _HIKING_COLOR,
    "hike": _HIKING_COLOR,
    "snow_shoeing": _HIKING_COLOR,
}


def track_color(activity_type: activity_constants.ActivityType) -> str:
    """Return the colour a route of a sport is drawn in, as the frontend draws it.

    Args:
        activity_type: The sport of the line.

    Returns:
        The hex colour.
    """
    if activity_type is activity_constants.ActivityType.MULTISPORT:
        return _MULTISPORT_COLOR
    return _SPORT_COLORS.get(activity_constants.SPORT_BY_ACTIVITY_TYPE.get(activity_type.stored, ""), _OTHER_COLOR)


def _is_stadia_url(url: str) -> bool:
    """Return whether a tile URL points at Stadia Maps.

    Compared on the parsed host, not as a substring: a URL that merely contains
    ``stadiamaps.com`` in its path or query, or on a look-alike host such as
    ``notstadiamaps.com``, must not get the Stadia authorization scheme.

    Args:
        url: The tile URL template.

    Returns:
        ``True`` when the host is ``stadiamaps.com`` or one of its subdomains.
    """
    host = (urlparse(url).hostname or "").lower()
    return host == "stadiamaps.com" or host.endswith(".stadiamaps.com")


def _map_lines(lines: Sequence[activity_streams_contracts.RouteLine]) -> tuple[RouteMapLine, ...]:
    """Return the lines of a route as the map renderer takes them.

    Args:
        lines: The route's lines, in order.

    Returns:
        The lines in ``(longitude, latitude)`` order, each in its sport's colour.
    """
    return tuple(
        RouteMapLine(
            coordinates=tuple((float(lon), float(lat)) for lat, lon in line.points),
            color=track_color(line.activity_type),
        )
        for line in lines
    )


def locate_on_thumbnail(outline: activity_streams_contracts.RouteOutline) -> tuple[float, float]:
    """Return where a point of a route lies on its thumbnail.

    A thumbnail is drawn from the route alone, so this holds for every stored one, whenever it was drawn. Changing the
    size of the thumbnail or of its markers moves the points, and every stored thumbnail must then be drawn again.

    Args:
        outline: The outline of the route, and the point.

    Returns:
        The share of the width from the left and of the height from the top.
    """
    latitude, longitude = outline.point
    return core_route_map.locate(
        _map_lines(outline.lines),
        (longitude, latitude),
        width=THUMBNAIL_WIDTH,
        height=THUMBNAIL_HEIGHT,
        marker_radius=_MARKER_OUTER_RADIUS,
    )


DEFAULT_USER_AGENT = "Endurain - StaticMap backend thumbnail generator"


def render_activity_thumbnail(
    activity_id: uuid.UUID,
    lines: Sequence[activity_streams_contracts.RouteLine],
    *,
    tile_url: str = server_settings_constants.DEFAULT_TILE_URL,
    background_color: str = DEFAULT_BG_COLOR,
    api_key: str | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
    width: int = THUMBNAIL_WIDTH,
    height: int = THUMBNAIL_HEIGHT,
) -> bytes | None:
    """Render an activity map thumbnail as WebP bytes.

    Renders map tiles with one polyline per route line, each in its sport's
    colour, and start/end markers overlaid, matching the frontend map appearance
    used on the activity detail page.

    Args:
        activity_id: The activity ID (used only for logging).
        lines: The route's lines, in order: one for most activities, one per leg for a multisport activity.
        tile_url: Leaflet-style tile URL template. {s} subdomains
            are normalised to 'a' automatically.
        background_color: Hex background color for the map canvas.
        api_key: Optional tile provider API key. Stadia receives it through its
            authorization header; other providers receive it as an HTTPS query
            parameter.
        user_agent: ``User-Agent`` sent with tile requests; the caller supplies the
            app version.
        width: Thumbnail width in pixels.
        height: Thumbnail height in pixels.

    Returns:
        WebP-encoded bytes, or None when generation was deliberately skipped
        (fewer than two route points across the lines, a tile provider that needs a key).

    Raises:
        ServiceUnavailableError: When the tile server did not serve every tile, which a later attempt may get past.
        ProcessingError: When rendering was attempted and failed otherwise (malformed route points, a tile that is
            not an image). Distinct from a skip so a durable job is retried instead of recorded as done.
    """
    waypoint_count = sum(len(line.points) for line in lines)
    if waypoint_count < 2:
        logger.debug(
            "Skipping thumbnail render: fewer than 2 waypoints",
            extra=core_logger.context(activity_id=activity_id, waypoint_count=waypoint_count),
        )
        return None

    try:
        map_lines = _map_lines(lines)

        # The server cannot draw a MapLibre style: the route goes on the plain background, and no key is sent.
        normalised_url = None if core_route_map.is_map_style_url(tile_url) else normalise_tile_url(tile_url)

        # Build request headers; inject Authorization when an API
        # key is present (e.g. Stadia Maps requires backend auth).
        headers: dict[str, str] = {"User-Agent": user_agent}
        if normalised_url is None:
            pass
        elif not api_key and _is_stadia_url(normalised_url):
            logger.warning(
                "Skipping thumbnail render: Stadia Maps tile URL requires an API key",
                extra=core_logger.context(activity_id=activity_id),
            )
            return None
        elif api_key and _is_stadia_url(normalised_url):
            headers["Authorization"] = f"Stadia-Auth {api_key}"
        elif api_key:
            if urlparse(normalised_url).scheme.lower() != "https":
                logger.warning(
                    "Skipping thumbnail render: a tile API key requires HTTPS",
                    extra=core_logger.context(activity_id=activity_id),
                )
                return None
            separator = "&" if "?" in normalised_url else "?"
            normalised_url += f"{separator}api_key={api_key}"

        data = core_route_map.render(
            RouteMapRenderRequest(
                lines=map_lines,
                tile_url=normalised_url,
                background_color=background_color,
                headers=headers,
                width=width,
                height=height,
                line_width=_LINE_WIDTH,
                marker_outer_color=_MARKER_OUTER_COLOR,
                marker_outer_radius=_MARKER_OUTER_RADIUS,
                start_color=_START_COLOR,
                end_color=_END_COLOR,
                marker_inner_radius=_MARKER_INNER_RADIUS,
                quality=_THUMBNAIL_QUALITY,
                encoder_method=_THUMBNAIL_METHOD,
            )
        )

        return data

    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        # The exception text can carry the tile URL, which includes the API key,
        # so only its type is logged and it is not chained onto the error that
        # callers log with a traceback. A TileFetchError's text is logged too: it
        # holds only HTTP statuses and error types, with their counts.
        tiles_failed = isinstance(exc, core_route_map.TileFetchError)
        logger.warning(
            "Thumbnail generation failed",
            extra=core_logger.context(
                activity_id=activity_id,
                error_type=type(exc).__name__,
                reason=str(exc) if tiles_failed else None,
            ),
        )
        if tiles_failed:
            raise core_exceptions.ServiceUnavailableError("The map tile server did not serve every tile") from None
        raise core_exceptions.ProcessingError() from None
