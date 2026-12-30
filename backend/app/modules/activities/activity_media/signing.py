"""Address activity media: signed, ``<img>``-compatible URLs and their tokens.

The counterpart of :mod:`modules.activities.activity_thumbnail.signing`, for the
same reason: a blob addressed by a stored filename would let anyone who learned
or guessed it fetch another athlete's photos.

The blob is reachable only through the token-gated route in
:mod:`modules.activities.activity_media.public_router`, and the capability is the
signed ``t`` token minted here. The list endpoints return nothing for an activity
the caller may not read or that hides its photos from them, so only a viewer who
may see a photo is ever handed a token, and the server ``SECRET_KEY`` is what
stops anyone else forging one. A URL handed out before the photos were hidden
works until its token expires.

The token binds ``media_id`` alone; the route additionally checks the row belongs
to the ``activity_id`` in the path, so a URL cannot be replayed against another
activity. Its lifetime is :data:`core.signing.DEFAULT_TOKEN_MAX_AGE_SECONDS`,
shared with the thumbnail and user-photo signers.
"""

import uuid

import core.signing as core_signing
import modules.activities.activity_media.constants as activity_media_constants

# Namespaces this signer from any other ``SECRET_KEY`` use (e.g. JWT signing, and
# the activity-thumbnail signer): a media token can never be replayed as a
# thumbnail token even though both bind a bare id.
_SIGNER = core_signing.CapabilitySigner(salt="activity-media")


def sign_media_token(media_id: uuid.UUID) -> str:
    """Return a signed token binding a media URL to ``media_id``.

    Args:
        media_id: The media record the URL serves.

    Returns:
        An unforgeable, URL-safe token.
    """
    return _SIGNER.sign(str(media_id))


def verify_media_token(media_id: uuid.UUID, token: str) -> bool:
    """Return whether ``token`` is a valid, unexpired signature for ``media_id``.

    Args:
        media_id: The media id the token must be bound to.
        token: The signed token from the request.

    Returns:
        True if the token is authentic, bound to ``media_id``, and unexpired.
    """
    return _SIGNER.verify(str(media_id), token)


def media_url(key: str, activity_id: uuid.UUID, media_id: uuid.UUID) -> str:
    """Resolve a stored media key to a signed, ``<img>``-compatible URL.

    Args:
        key: The stored storage key.
        activity_id: The owning activity's id, which the route cross-checks.
        media_id: The media record's id, bound into the signed token.

    Returns:
        A servable URL.
    """
    return core_signing.blob_url(
        activity_media_constants.MEDIA_STORAGE_AREA,
        key,
        local_path=f"/activities/{activity_id}/media/{media_id}/file",
        token=sign_media_token(media_id),
    )
