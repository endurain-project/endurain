"""Address activity thumbnails: signed, ``<img>``-compatible URLs and their tokens.

Local activity thumbnails are not served from a public static mount at a
guessable path (``/activity_thumbnails/42.webp``). Instead the serialized
thumbnail URL carries a signature — keyed by the server ``SECRET_KEY`` and bound
to the activity id — that the public thumbnail route verifies before streaming
the blob. The signing primitive itself lives in :mod:`core.signing`; this module
owns the thumbnail-specific salt, the URL shape, and the storage backend choice.

Why this shape:

* **The owner keeps their map.** The blob is never deleted on ``hide_map``; access
  is gated at serve time, not by removing data.
* **Non-owners cannot see a hidden map.** Visibility masking already strips the
  thumbnail URL from a non-owner's serialized activity, so they never *receive* a
  token; and because the token is signed with the server secret, they cannot
  *forge* one either.
* **Works in an ``<img src>`` tag.** The signature travels in the URL (a query
  param), so no ``Authorization`` header is required — the same capability-URL
  model object storage already uses for presigned URLs.

The token is bounded by :data:`core.signing.DEFAULT_TOKEN_MAX_AGE_SECONDS` rather
than living forever: an activity that was public (or ``hide_map``-off) when a
viewer's page loaded can later be hidden, and a token already handed out would
otherwise still open the blob until ``SECRET_KEY`` rotates. The window self-heals
on every fresh view — serializing the activity again mints a new token with a new
timestamp — so this only bounds how long a *previously issued* token survives a
later visibility change, without needing a revocation list.

The token is bucketed (see :class:`core.signing.CapabilitySigner`), so it is the
same for every read inside one bucket and the URL is stable enough for the browser
to cache. A thumbnail is one blob that can be *replaced* under that stable URL —
a trim, a reprocess or a tile-setting change renders the route again — and a
browser told ``max-age`` may keep the old bytes for the whole window. The URL
therefore also carries ``v``, the render's own stamp: when the render is replaced
the stamp moves, the URL changes and the browser fetches the new bytes, while
ordinary re-reads keep the URL and the cache. ``v`` busts a cache only; the token
stays the security boundary the serve route verifies.

Addressing lives here rather than in ``render.py`` so serializing an activity does
not drag the rendering stack (staticmap, PIL) into the request path: the read path
only ever needs the URL, never the renderer.
"""

import uuid
from datetime import datetime

import core.signing as core_signing
import modules.activities.activity_thumbnail.constants as activity_thumbnail_constants

# The salt carries a version: bumping it invalidates every previously minted token.
_SIGNER = core_signing.CapabilitySigner(salt="activity-thumbnail-v2")


def thumbnail_key(activity_id: uuid.UUID) -> str:
    """Return the storage key for an activity's thumbnail (``{activity_id}.webp``).

    Args:
        activity_id: ID of the activity.

    Returns:
        The storage key.
    """
    return f"{activity_id}.webp"


def sign_thumbnail_token(activity_id: uuid.UUID) -> str:
    """Return a signed token binding a thumbnail URL to ``activity_id``.

    Args:
        activity_id: The activity whose thumbnail the URL serves.

    Returns:
        An unforgeable, URL-safe token.
    """
    return _SIGNER.sign(str(activity_id))


def verify_thumbnail_token(activity_id: uuid.UUID, token: str) -> bool:
    """Return whether ``token`` is a valid, unexpired signature for ``activity_id``.

    Args:
        activity_id: The activity id the token must be bound to.
        token: The signed token from the request.

    Returns:
        True if the token is authentic, bound to ``activity_id``, and unexpired.
    """
    return _SIGNER.verify(str(activity_id), token)


def thumbnail_url(key: str | None, activity_id: uuid.UUID, *, rendered_at: datetime | None = None) -> str | None:
    """Resolve a stored thumbnail to a signed, ``<img>``-compatible URL.

    Local disk is served by the token-gated thumbnail route instead of a public
    static path, so the blob is only reachable with a valid signed token — minted
    here and handed only to permitted viewers via visibility masking, so a
    non-owner of a ``hide_map`` activity can neither receive nor forge one. The
    activity owner keeps their map.

    Args:
        key: The stored storage key, or ``None``.
        activity_id: The owning activity's id, bound into the signed token.
        rendered_at: When the current render was stored, carried as the ``v``
            cache-buster so a replaced render changes the URL. ``None`` omits it,
            leaving the URL stable for an unchanged render.

    Returns:
        A servable URL, or ``None`` when ``key`` is falsy.
    """
    if not key:
        return None
    return core_signing.blob_url(
        activity_thumbnail_constants.THUMBNAIL_STORAGE_AREA,
        key,
        local_path=f"/activities/{activity_id}/thumbnail",
        token=sign_thumbnail_token(activity_id),
        cache_buster=None if rendered_at is None else str(int(rendered_at.timestamp() * 1_000_000)),
    )
