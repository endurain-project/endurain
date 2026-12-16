"""Address the owner's photo on a shared activity: a signed URL bound to the activity, never to the owner.

The owner's own photo route (``/users/{user_id}/photo``) and its storage key (``{user_id}.{ext}``) both carry the
account id, which an anonymous viewer of a shared link must not learn. The photo is therefore served through the
shared activity, by a token bound to the activity id, and always by this server: a presigned object-storage URL
would carry the key. The route checks that the activity is still shared, with user info, every time it serves.
"""

import uuid

import core.signing as core_signing

# The salt carries a version: bumping it invalidates every previously minted token.
_SIGNER = core_signing.CapabilitySigner(salt="shared-activity-owner-photo-v1")


def owner_photo_url(activity_id: uuid.UUID) -> str:
    """Return the signed URL serving the owner's photo through a shared activity.

    Args:
        activity_id: The shared activity.

    Returns:
        The URL, relative to the server origin.
    """
    return core_signing.served_url(f"/public/activities/{activity_id}/owner-photo", _SIGNER.sign(str(activity_id)))


def verify_owner_photo_token(activity_id: uuid.UUID, token: str) -> bool:
    """Return whether ``token`` was minted for this activity's owner photo and has not expired.

    Args:
        activity_id: The shared activity the request names.
        token: The signed token from the request.

    Returns:
        True when the token is authentic, bound to ``activity_id`` and unexpired.
    """
    return _SIGNER.verify(str(activity_id), token)
