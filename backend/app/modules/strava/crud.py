"""CRUD operations for a user's Strava application and link."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.cryptography as core_cryptography
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.key_rotation as core_key_rotation
import modules.strava.contracts as strava_contracts
import modules.strava.models as strava_models
import modules.strava.serializers as strava_serializers

_NOT_FOUND = "Strava integration not found"


def _lock_client_or_404(user_id: uuid.UUID, db: Session) -> strava_models.StravaClients:
    """Lock and return a user's Strava application row for a write.

    The row is versioned, so a write on a copy read before another transaction committed would fail with
    ``StaleDataError``. Locking it makes the write wait for that transaction and then apply to the row as committed;
    an ``If-Match`` check compares against that same version.

    Args:
        user_id: The user whose application is written.
        db: SQLAlchemy database session.

    Returns:
        The row as committed, re-read even when the session holds it, locked until the transaction ends.

    Raises:
        NotFoundError: If the user has no Strava application row.
    """
    stmt = (
        select(strava_models.StravaClients)
        .where(strava_models.StravaClients.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    client = db.execute(stmt).scalar_one_or_none()
    if client is None:
        raise core_exceptions.NotFoundError(_NOT_FOUND)
    return client


def _lock_link(user_id: uuid.UUID, db: Session) -> strava_models.StravaLinks | None:
    """Lock and return a user's Strava link row for a write.

    Args:
        user_id: The user whose link is written.
        db: SQLAlchemy database session.

    Returns:
        The row as committed, re-read even when the session holds it, locked until the transaction ends, or ``None``
        when the user has none.
    """
    stmt = (
        select(strava_models.StravaLinks)
        .where(strava_models.StravaLinks.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.execute(stmt).scalar_one_or_none()


def _lock_link_or_404(user_id: uuid.UUID, db: Session) -> strava_models.StravaLinks:
    """Lock and return a user's Strava link row for a write.

    Args:
        user_id: The user whose link is written.
        db: SQLAlchemy database session.

    Returns:
        The row as committed, re-read even when the session holds it, locked until the transaction ends.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    link = _lock_link(user_id, db)
    if link is None:
        raise core_exceptions.NotFoundError(_NOT_FOUND)
    return link


def create_strava_rows(user_id: uuid.UUID, db: Session) -> None:
    """Stage a new user's empty Strava application and link rows (flushed, not committed).

    Args:
        user_id: The new user.
        db: SQLAlchemy database session.

    Raises:
        ConflictError: If the user already has Strava rows.
    """
    db.add(strava_models.StravaClients(user_id=user_id))
    db.add(strava_models.StravaLinks(user_id=user_id))
    try:
        db.flush()
    except IntegrityError as err:
        raise core_exceptions.ConflictError("Strava integration already exists for this user") from err


def get_strava_integration(user_id: uuid.UUID, db: Session) -> strava_contracts.StravaIntegration | None:
    """Read a user's Strava application and link.

    Args:
        user_id: The user to look up.
        db: SQLAlchemy database session.

    Returns:
        The application and link, or ``None`` when the user lacks either Strava row.
    """
    stmt = (
        select(strava_models.StravaClients, strava_models.StravaLinks)
        .join(strava_models.StravaLinks, strava_models.StravaLinks.user_id == strava_models.StravaClients.user_id)
        .where(strava_models.StravaClients.user_id == user_id)
    )
    row = db.execute(stmt).one_or_none()
    return strava_serializers.to_integration(row[0], row[1]) if row is not None else None


def require_strava_integration(user_id: uuid.UUID, db: Session) -> strava_contracts.StravaIntegration:
    """Read a user's Strava application and link.

    Args:
        user_id: The user to look up.
        db: SQLAlchemy database session.

    Returns:
        The application and link.

    Raises:
        NotFoundError: If the user has no Strava rows.
    """
    integration = get_strava_integration(user_id, db)
    if integration is None:
        raise core_exceptions.NotFoundError(_NOT_FOUND)
    return integration


def list_user_ids_with_strava_linked(after_id: uuid.UUID | None, limit: int, db: Session) -> list[uuid.UUID]:
    """List the users who have linked Strava, ascending, a page at a time.

    Args:
        after_id: Return only users with an id greater than this; None starts from the first user.
        limit: Maximum number of user ids to return.
        db: SQLAlchemy database session.

    Returns:
        User ids with a stored Strava token, ascending.
    """
    stmt = (
        select(strava_models.StravaLinks.user_id)
        .where(strava_models.StravaLinks.access_token.is_not(None))
        .order_by(strava_models.StravaLinks.user_id)
        .limit(limit)
    )
    if after_id is not None:
        stmt = stmt.where(strava_models.StravaLinks.user_id > after_id)
    return list(db.scalars(stmt).all())


def link_strava_account(user_id: uuid.UUID, tokens: strava_contracts.StravaTokens, db: Session) -> None:
    """Link a Strava account by storing OAuth tokens (flushed, not committed).

    Args:
        user_id: The user to update.
        tokens: The tokens Strava returned.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    link = _lock_link_or_404(user_id, db)
    link.access_token = core_cryptography.encrypt_token_fernet(tokens["access_token"])
    link.refresh_token = core_cryptography.encrypt_token_fernet(tokens["refresh_token"])
    link.token_expires_at = datetime.fromtimestamp(tokens["expires_at"], tz=UTC)
    link.revoked_at = None
    db.flush()


def replace_strava_tokens_if_refresh_token(
    user_id: uuid.UUID, old_refresh_token: str, tokens: strava_contracts.StravaTokens, db: Session
) -> bool:
    """Store refreshed Strava tokens only while the stored refresh token is still the one they came from.

    Strava rotates the refresh token on every refresh. The row is locked while the token is compared (by what it
    decrypts to, so a re-encryption under a new key is not a change), so a refresh that raced another, or a relink
    made in the meantime, is never overwritten. The write is flushed; the caller commits.

    Args:
        user_id: The user.
        old_refresh_token: The stored (encrypted) refresh token the new tokens were refreshed from.
        tokens: The tokens Strava returned.
        db: SQLAlchemy database session.

    Returns:
        True when the tokens were replaced, False when the stored refresh token has changed or is cleared.
    """
    link = _lock_link(user_id, db)
    if link is None or not core_cryptography.same_secret(link.refresh_token, old_refresh_token):
        return False

    link.access_token = core_cryptography.encrypt_token_fernet(tokens["access_token"])
    link.refresh_token = core_cryptography.encrypt_token_fernet(tokens["refresh_token"])
    link.token_expires_at = datetime.fromtimestamp(tokens["expires_at"], tz=UTC)
    db.flush()
    return True


def lock_strava_rows(user_id: uuid.UUID, db: Session) -> None:
    """Lock a user's Strava application and link until the transaction ends, the application first.

    A gear sync stores the gear under the link's lock, so a deletion of the Strava data that takes this lock first
    waits for it and then deletes the gear it stored.

    Args:
        user_id: The user whose rows to lock.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Strava rows.
    """
    _lock_client_or_404(user_id, db)
    _lock_link_or_404(user_id, db)


def unlink_strava_account(user_id: uuid.UUID, db: Session) -> None:
    """Unlink a Strava account by clearing its tokens, its gear sync setting and its application (flushed).

    The application is locked before the link, the order every write that takes both follows.

    Args:
        user_id: The user to unlink.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Strava rows.
    """
    client = _lock_client_or_404(user_id, db)
    link = _lock_link_or_404(user_id, db)

    link.access_token = None
    link.refresh_token = None
    link.token_expires_at = None
    link.sync_gear = False
    link.revoked_at = None
    client.client_id = None
    client.client_secret = None
    db.flush()


def unlink_strava_tokens_if_refresh_token(
    user_id: uuid.UUID, refresh_token: str, db: Session, *, revoked_at: datetime | None = None
) -> bool:
    """Clear a user's Strava tokens only while they still hold the given refresh token.

    The application is kept, so the user relinks without entering it again. When ``revoked_at`` is given it is
    stored in the same update, marking the tokens as revoked on Strava. The row is locked while the token is compared
    (by what it decrypts to, so a re-encryption under a new key is not a change), so a link or refresh made in the
    meantime is never cleared by a caller that holds the previous token. The write is flushed; the caller commits.

    Args:
        user_id: The user to unlink.
        refresh_token: The stored (encrypted) refresh token the caller found to be rejected.
        db: SQLAlchemy database session.
        revoked_at: When Strava refused the refresh token, or ``None`` when the token was only rejected.

    Returns:
        True when the tokens were cleared, False when the stored refresh token has changed or is already cleared.
    """
    link = _lock_link(user_id, db)
    if link is None or not core_cryptography.same_secret(link.refresh_token, refresh_token):
        return False

    link.access_token = None
    link.refresh_token = None
    link.token_expires_at = None
    link.sync_gear = False
    if revoked_at is not None:
        link.revoked_at = revoked_at
    db.flush()
    return True


def list_user_ids_with_strava_revoked_before(
    cutoff: datetime, after_id: uuid.UUID | None, limit: int, db: Session
) -> list[uuid.UUID]:
    """List the users whose Strava access was revoked before a moment and who have not relinked.

    Args:
        cutoff: Return only users revoked before this moment.
        after_id: Return only users with an id greater than this; None starts from the first user.
        limit: Maximum number of user ids to return.
        db: SQLAlchemy database session.

    Returns:
        The user ids, ascending.
    """
    stmt = (
        select(strava_models.StravaLinks.user_id)
        .where(strava_models.StravaLinks.revoked_at < cutoff, strava_models.StravaLinks.access_token.is_(None))
        .order_by(strava_models.StravaLinks.user_id)
        .limit(limit)
    )
    if after_id is not None:
        stmt = stmt.where(strava_models.StravaLinks.user_id > after_id)
    return list(db.scalars(stmt).all())


def lock_strava_link_if_revoked_before(user_id: uuid.UUID, cutoff: datetime, db: Session) -> bool:
    """Lock a user's Strava link and tell whether its access was revoked before ``cutoff`` and not relinked since.

    A relink stores its tokens and clears the revocation under this lock, so the answer holds until the transaction
    ends.

    Args:
        user_id: The user.
        cutoff: The revocation must be older than this.
        db: SQLAlchemy database session.

    Returns:
        True when the link is still revoked, since before ``cutoff``; False otherwise, or when the user has no link.
    """
    link = _lock_link(user_id, db)
    return link is not None and link.access_token is None and link.revoked_at is not None and link.revoked_at < cutoff


def clear_strava_revoked_at(user_id: uuid.UUID, db: Session) -> None:
    """Clear the Strava revocation mark once the user's Strava data was deleted (flushed, not committed).

    Args:
        user_id: The user.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    link = _lock_link_or_404(user_id, db)
    link.revoked_at = None
    db.flush()


def set_user_strava_client(
    user_id: uuid.UUID, client_id: str, client_secret: str, db: Session, *, if_match: str
) -> None:
    """Set a user's Strava application (flushed, not committed).

    Args:
        user_id: The user.
        client_id: Strava client ID to encrypt and store.
        client_secret: Strava client secret to encrypt and store.
        db: SQLAlchemy database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no Strava application row.
        PreconditionFailedError: When ``if_match`` does not name the application's version.
    """
    client = _lock_client_or_404(user_id, db)
    core_etag.require_if_match(if_match, client.version, "Strava client")

    client.client_id = core_cryptography.encrypt_token_fernet(client_id)
    client.client_secret = core_cryptography.encrypt_token_fernet(client_secret)
    db.flush()


def set_user_strava_sync_gear(user_id: uuid.UUID, sync_gear: bool, db: Session) -> None:
    """Set whether a user's Strava gear is synchronised (flushed, not committed).

    Args:
        user_id: The user.
        sync_gear: Whether to sync gear from Strava.
        db: SQLAlchemy database session.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    link = _lock_link_or_404(user_id, db)
    link.sync_gear = sync_gear
    db.flush()


def turn_on_strava_sync_gear_if_linked(user_id: uuid.UUID, db: Session) -> bool:
    """Turn on Strava gear sync only while Strava is linked (flushed, not committed).

    The link stays locked until the transaction ends, so the gear the caller stores in it cannot outlive an unlink
    that commits meanwhile: the unlink waits for the lock and then deletes it.

    Args:
        user_id: The user.
        db: SQLAlchemy database session.

    Returns:
        True when gear sync was turned on, False when Strava is not linked.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    link = _lock_link_or_404(user_id, db)
    if link.access_token is None:
        return False
    link.sync_gear = True
    db.flush()
    return True


def stage_reencrypt_batch_strava_clients(
    after_id: uuid.UUID | None, limit: int, db: Session
) -> core_key_rotation.BatchResult[uuid.UUID]:
    """Stage the re-encryption of up to ``limit`` Strava application rows after ``after_id`` (flushed, not committed).

    Args:
        after_id: Keyset cursor; only rows with a greater id are read, and None reads from the first row.
        limit: Maximum number of rows to read.
        db: SQLAlchemy database session.

    Returns:
        The last id read and the secrets rewritten or left undecryptable.
    """
    model = strava_models.StravaClients
    return core_key_rotation.stage_reencrypt_batch(
        model, model.id, (model.client_id, model.client_secret), after_id, limit, db
    )


def stage_reencrypt_batch_strava_links(
    after_id: uuid.UUID | None, limit: int, db: Session
) -> core_key_rotation.BatchResult[uuid.UUID]:
    """Stage the re-encryption of up to ``limit`` Strava link rows after ``after_id`` (flushed, not committed).

    Args:
        after_id: Keyset cursor; only rows with a greater id are read, and None reads from the first row.
        limit: Maximum number of rows to read.
        db: SQLAlchemy database session.

    Returns:
        The last id read and the secrets rewritten or left undecryptable.
    """
    model = strava_models.StravaLinks
    return core_key_rotation.stage_reencrypt_batch(
        model, model.id, (model.access_token, model.refresh_token), after_id, limit, db
    )
