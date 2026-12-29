"""CRUD operations for a user's Garmin Connect link."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.cryptography as core_cryptography
import core.exceptions as core_exceptions
import core.key_rotation as core_key_rotation
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.contracts as garmin_contracts
import modules.integrations.garmin.models as garmin_models
import modules.integrations.garmin.serializers as garmin_serializers

#: The encrypted values inside the stored token; the rest of its keys are kept as Garmin Connect issued them.
_GARMIN_TOKEN_SECRET_KEYS = ("di_token", "di_refresh_token", "api_key")


def _lock_link(user_id: uuid.UUID, db: Session) -> garmin_models.GarminLinks | None:
    """Lock and return a user's Garmin Connect link row for a write.

    Args:
        user_id: The user whose link is written.
        db: SQLAlchemy database session.

    Returns:
        The row as committed, re-read even when the session holds it, locked until the transaction ends, or ``None``
        when the user has none.
    """
    stmt = (
        select(garmin_models.GarminLinks)
        .where(garmin_models.GarminLinks.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.execute(stmt).scalar_one_or_none()


def _lock_link_or_404(user_id: uuid.UUID, db: Session) -> garmin_models.GarminLinks:
    """Lock and return a user's Garmin Connect link row for a write.

    Args:
        user_id: The user whose link is written.
        db: SQLAlchemy database session.

    Returns:
        The row as committed, re-read even when the session holds it, locked until the transaction ends.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    link = _lock_link(user_id, db)
    if link is None:
        raise core_exceptions.NotFoundError("Garmin Connect link not found")
    return link


def create_garmin_link(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's empty Garmin Connect link row (flushed, not committed).

    Args:
        user_id: The new user.
        db: SQLAlchemy database session.

    Raises:
        ConflictError: If the user already has a Garmin Connect link row.
    """
    db.add(garmin_models.GarminLinks(user_id=user_id))
    try:
        db.flush()
    except IntegrityError as err:
        raise core_exceptions.ConflictError("Garmin Connect link already exists for this user") from err


def get_garmin_link(user_id: uuid.UUID, db: Session) -> garmin_contracts.GarminLink | None:
    """Read a user's Garmin Connect link.

    Args:
        user_id: The user to look up.
        db: SQLAlchemy database session.

    Returns:
        The link, or ``None`` when the user has no Garmin Connect link row.
    """
    stmt = select(garmin_models.GarminLinks).where(garmin_models.GarminLinks.user_id == user_id)
    link = db.execute(stmt).scalar_one_or_none()
    return garmin_serializers.to_link(link) if link is not None else None


def list_user_ids_with_garminconnect_linked(after_id: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the users who have linked Garmin Connect, ascending, a page at a time.

    Args:
        after_id: Return only users with an id greater than this; None starts from the first user.
        limit: Maximum number of user ids to return.
        db: SQLAlchemy database session.

    Returns:
        User ids with a stored Garmin Connect token, ascending.
    """
    stmt = (
        select(garmin_models.GarminLinks.user_id)
        .where(garmin_models.GarminLinks.token.is_not(None))
        .order_by(garmin_models.GarminLinks.user_id)
        .limit(limit)
    )
    if after_id is not None:
        stmt = stmt.where(garmin_models.GarminLinks.user_id > after_id)
    return list(db.scalars(stmt).all())


def _same_garmin_token(stored: dict[str, Any] | None, expected: dict[str, Any]) -> bool:
    """Report whether a stored Garmin token is the one the caller read, comparing its secrets by what they decrypt to.

    Args:
        stored: The token on the row, or None when none is linked.
        expected: The token the caller read.

    Returns:
        True when every value matches, a secret matching when it decrypts to the same value.
    """
    if not stored or stored.keys() != expected.keys():
        return False
    return all(
        core_cryptography.same_secret(value, expected[key])
        if key in _GARMIN_TOKEN_SECRET_KEYS
        else value == expected[key]
        for key, value in stored.items()
    )


def link_garminconnect_account(
    user_id: uuid.UUID, token: dict[str, Any], db: Session, *, sync_gear: bool | None = None
) -> None:
    """Link a Garmin Connect account by storing its token (flushed, not committed).

    Args:
        user_id: The user.
        token: Garmin Connect token data.
        db: SQLAlchemy database session.
        sync_gear: Whether Garmin Connect gear is synchronised from now on; ``None`` leaves the setting as it is.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    link = _lock_link_or_404(user_id, db)
    link.token = token
    if sync_gear is not None:
        link.sync_gear = sync_gear
    db.flush()


def set_garminconnect_sync_gear_if_linked(user_id: uuid.UUID, sync_gear: bool, db: Session) -> bool:
    """Set whether a user's Garmin Connect gear is synchronised, only while it is linked (flushed, not committed).

    The setting lives with the link: an unlink clears it. An account linked with a personal API key has no gear, so its
    setting stays off. The row is locked while the token is checked, so an unlink or a link committed after the caller
    last read the link is never overwritten.

    Args:
        user_id: The user.
        sync_gear: Whether to sync gear from Garmin Connect.
        db: SQLAlchemy database session.

    Returns:
        True when the setting was stored (off for a personal API key link), False when Garmin Connect is not linked.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    link = _lock_link_or_404(user_id, db)
    if link.token is None:
        return False
    link.sync_gear = sync_gear and link.token.get("method") != garmin_constants.GarminLinkMethod.PERSONAL_API_KEY
    db.flush()
    return True


def unlink_garminconnect_account(user_id: uuid.UUID, db: Session) -> None:
    """Unlink a Garmin Connect account by clearing its token and gear sync setting (flushed, not committed).

    Args:
        user_id: The user to unlink.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    link = _lock_link_or_404(user_id, db)
    link.token = None
    link.sync_gear = False
    db.flush()


def unlink_garminconnect_account_if_token(user_id: uuid.UUID, token: dict[str, Any], db: Session) -> bool:
    """Unlink a Garmin Connect account only while it still holds the given token.

    The row is locked while the token is compared, so a link made in the meantime is never cleared by a caller
    that holds the previous token. The write is flushed; the caller commits.

    Args:
        user_id: The user to unlink.
        token: The stored token the caller found to be rejected.
        db: SQLAlchemy database session.

    Returns:
        True when the account was unlinked, False when the stored token has changed or is already cleared.
    """
    link = _lock_link(user_id, db)
    if link is None or not _same_garmin_token(link.token, token):
        return False

    link.token = None
    link.sync_gear = False
    db.flush()
    return True


def replace_garminconnect_token_if_token(
    user_id: uuid.UUID, old_token: dict[str, Any], new_token: dict[str, Any], db: Session
) -> bool:
    """Replace a Garmin Connect token only while it is still the given one.

    The row is locked while the token is compared, so a token refreshed by a finished sync never overwrites one
    linked in the meantime. The write is flushed; the caller commits.

    Args:
        user_id: The user.
        old_token: The stored token the new one was refreshed from.
        new_token: The refreshed token to store.
        db: SQLAlchemy database session.

    Returns:
        True when the token was replaced, False when the stored token has changed or is cleared.
    """
    link = _lock_link(user_id, db)
    if link is None or not _same_garmin_token(link.token, old_token):
        return False

    link.token = new_token
    db.flush()
    return True


def stage_reencrypt_batch_garmin(
    after_id: uuid.UUID | None, limit: int, db: Session
) -> core_key_rotation.BatchResult[uuid.UUID]:
    """Stage the re-encryption of the secrets in up to ``limit`` Garmin tokens after ``after_id``.

    The rows are locked while they are read, so a concurrent token write waits for the batch and is never
    overwritten. A secret no configured key decrypts is left as it is.

    Args:
        after_id: Keyset cursor; only rows with a greater id are read, and None reads from the first row.
        limit: Maximum number of rows to read.
        db: SQLAlchemy database session.

    Returns:
        The last id read and the secrets rewritten or left undecryptable.
    """
    model = garmin_models.GarminLinks
    query = select(model)
    if after_id is not None:
        query = query.where(model.id > after_id)
    rows = db.execute(query.order_by(model.id).limit(limit).with_for_update().execution_options(populate_existing=True))
    rotated = undecryptable = 0
    last_id = None
    for row in rows.scalars():
        last_id = row.id
        if not row.token:
            continue
        token = dict(row.token)
        for key in _GARMIN_TOKEN_SECRET_KEYS:
            if not token.get(key):
                continue
            try:
                new = core_cryptography.reencrypt_to_primary_key(token[key])
            except core_exceptions.UndecryptableError:
                undecryptable += 1
                continue
            if new is not None:
                token[key] = new
                rotated += 1
        if token != row.token:
            row.token = token
    db.flush()
    return core_key_rotation.BatchResult(last_id, core_key_rotation.RotationCounts(rotated, undecryptable))
