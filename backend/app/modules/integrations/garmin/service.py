"""Unlinking a Garmin Connect account and the authenticated sessions its syncs use.

Linking lives in :mod:`modules.integrations.garmin.link_service`. The activity, gear and health syncs live in
:mod:`modules.integrations.garmin.activity_service`, :mod:`modules.integrations.garmin.gear_service` and
:mod:`modules.integrations.garmin.health_service`.
"""

import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import jasil.audit as jasil_audit
import jasil.providers as platform_providers
import sqlalchemy.exc
from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.cryptography as core_cryptography
import core.database as core_database
import core.exceptions as core_exceptions
import core.key_rotation as core_key_rotation
import core.logger as core_logger
import core.refresh_claim as core_refresh_claim
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.connect_client_service as garmin_connect_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.contracts as garmin_contracts
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.personal_api_client_service as garmin_personal_api_client_service
import modules.integrations.garmin.rate_limit_store as garmin_rate_limit_store
import modules.integrations.garmin.schema as garmin_schema
import modules.integrations.garmin.token_utils as garmin_token_utils
import modules.notifications.integration_service as notifications_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def unlink_account(
    user_id: uuid.UUID,
    step_up: auth_schema.StepUpVerification,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    db: Session,
) -> None:
    """Unlink a user's Garmin Connect account after the user's step-up.

    The step-up is verified before anything is changed, and committed with the unlink.

    Args:
        user_id: The user unlinking Garmin Connect.
        step_up: The user's step-up verification.
        verify_step_up: Verifies the step-up for the calling user.
        db: Database session.

    Raises:
        StepUpFailedError: If the step-up does not verify.
    """
    verify_step_up(step_up, identity_providers_constants.StepUpAction.GARMIN_UNLINK)
    garmin_crud.unlink_garminconnect_account(user_id, db)
    jasil_audit.stage(
        db,
        garmin_audit_actions.ACCOUNT_UNLINK,
        target_type="user",
        target_id=str(user_id),
        target_owner_id=str(user_id),
    )
    db.commit()
    logger.info(
        "Garmin Connect unlinked",
        extra=core_logger.context(user_id=user_id),
    )


def get_linked_garmin_link(user_id: uuid.UUID, db: Session) -> garmin_contracts.GarminLink | None:
    """Return a user's Garmin Connect link when Garmin Connect is linked.

    Args:
        user_id: The user to look up.
        db: Database session.

    Returns:
        The link, or ``None`` when Garmin Connect is not linked.

    Raises:
        NotFoundError: When the user has no Garmin Connect link row.
    """
    link = garmin_crud.get_garmin_link(user_id, db)
    if link is None:
        raise core_exceptions.NotFoundError("Garmin Connect link not found")
    return link if link.token is not None else None


def garmin_link_method(token: dict[str, Any] | None) -> garmin_constants.GarminLinkMethod | None:
    """Tell how a Garmin Connect account is linked from its stored token.

    Args:
        token: The stored token, or ``None`` when Garmin Connect is not linked.

    Returns:
        The link method; a token without one is a username and password link. ``None`` when Garmin Connect is not
        linked.
    """
    if token is None:
        return None
    return garmin_constants.GarminLinkMethod(token.get("method", garmin_constants.GarminLinkMethod.PASSWORD))


class GarminSession(NamedTuple):
    """A linked user's authenticated client and the stored token it was restored from.

    Attributes:
        client: The authenticated Garmin Connect client: a ``ConnectClient`` for a username and password link, a
            ``PersonalApiClient`` for a personal API key link. Whoever restores the session closes a
            ``PersonalApiClient``, as :func:`linked_session` does.
        token: The token as stored when the client was restored, so a rejection can be
            told apart from a later re-link.
    """

    client: garmin_client_service.GarminClient
    token: dict[str, Any]


def get_user_garminconnect_session(user_id: uuid.UUID, db: Session) -> GarminSession | None:
    """Restore the session of a linked user from the token stored for them; nothing is sent to Garmin Connect.

    Args:
        user_id: The user whose Garmin Connect account to use.
        db: Database session.

    Returns:
        The session, or ``None`` when Garmin Connect is not linked or the stored session is rejected.

    Raises:
        UndecryptableError: When the stored token cannot be decrypted with the configured key. The
            account stays linked: the fault is the key, not the token.
    """
    try:
        link = get_linked_garmin_link(user_id, db)
    except core_exceptions.NotFoundError:
        logger.debug("Garmin Connect user has no link row", extra=core_logger.context(user_id=user_id))
        return None

    token = link.token if link is not None else None
    if token is None:
        logger.debug(
            "Garmin Connect not linked",
            extra=core_logger.context(user_id=user_id),
        )
        return None

    if garmin_link_method(token) is garmin_constants.GarminLinkMethod.PERSONAL_API_KEY:
        api_key = core_cryptography.decrypt_token_fernet(token["api_key"])
        return GarminSession(
            garmin_personal_api_client_service.PersonalApiClient(api_key, token.get("is_cn", False)), token
        )

    client = garmin_token_utils.login_garminconnect_using_tokens(token)
    if client is None:
        return None
    return GarminSession(garmin_connect_client_service.ConnectClient(client), token)


@contextmanager
def linked_session(
    user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore
) -> Generator[GarminSession | None]:
    """Yield a linked user's session with no database session open, then store its refreshed token or close it.

    A username and password session's token is stored whether the body succeeds or raises, so the next sync restores a
    live one; a personal API key session's client is closed either way, as it holds open connections.
    Rejection by Garmin Connect is the body's to handle, as what follows it differs per sync.

    Args:
        user_id: The user whose Garmin Connect account to use.
        rate_limits: The shared Garmin Connect rate-limit state, checked before the session is restored.

    Yields:
        The session, or ``None`` when Garmin Connect is not linked or the stored session is rejected.

    Raises:
        TooManyRequestsError: When the account or the token refresh is rate limited, or another process keeps
            refreshing the token.
        GarminConnectConnectionError: When the token has to be refreshed and Garmin Connect could not answer.
    """
    raise_if_rate_limited(user_id, rate_limits)
    with core_database.SessionLocal() as db:
        session = get_user_garminconnect_session(user_id, db)
    if session is not None:
        session = fresh_session(user_id, session, rate_limits)
    if session is None:
        yield None
        return
    try:
        yield session
    finally:
        if isinstance(session.client, garmin_connect_client_service.ConnectClient):
            save_refreshed_token(user_id, session.client, session.token)
        elif isinstance(session.client, garmin_personal_api_client_service.PersonalApiClient):
            session.client.close()


def _needs_refresh(session: GarminSession) -> bool:
    """Whether a session is a username and password one whose token is expired or about to."""
    return (
        isinstance(session.client, garmin_connect_client_service.ConnectClient) and session.client.token_expires_soon()
    )


def fresh_session(
    user_id: uuid.UUID, session: GarminSession, claims: garmin_rate_limit_store.GarminRateLimitStore
) -> GarminSession | None:
    """Return a session whose token is not about to expire, refreshing it under the user's shared claim.

    The client would otherwise refresh the token itself in the middle of a call, and two syncs of one
    user doing so at once can invalidate each other's refresh token. Only the holder of the claim
    refreshes; a caller that finds it held waits for the holder, then restores the token it stored.
    Only a username and password session refreshes: a personal API key session, including one the account was
    re-linked to while this waited, is returned as it is.

    Args:
        user_id: The user the session belongs to.
        session: The session as restored from the stored token.
        claims: The shared Garmin Connect state holding the refresh claim.

    Returns:
        A session that needs no refresh, the stored one as it is when Garmin Connect refused its refresh token, or
        ``None`` when the account was unlinked meanwhile.

    Raises:
        TooManyRequestsError: When Garmin Connect rate limits the refresh, or another process still holds the
            refresh claim after the wait.
        GarminConnectConnectionError: When Garmin Connect could not answer the refresh.
    """
    deadline = time.monotonic() + garmin_constants.TOKEN_REFRESH_WAIT_SECONDS
    current: GarminSession | None = session
    while current is not None and _needs_refresh(current):
        owner = _claim_refresh(user_id, claims)
        if owner is not None:
            try:
                return _refresh_under_claim(user_id)
            except garmin_client_service.GarminRateLimitedError as err:
                raise rate_limit_error(err, user_id, claims) from err
            finally:
                _release_refresh(user_id, owner, claims)
        if time.monotonic() >= deadline:
            logger.warning(
                "Another process is refreshing the Garmin Connect token", extra=core_logger.context(user_id=user_id)
            )
            raise core_exceptions.TooManyRequestsError(
                "Another process is refreshing the Garmin Connect token",
                scope=core_exceptions.TooManyRequestsScope.PROVIDER,
                retry_at=datetime.now(UTC) + timedelta(seconds=garmin_constants.TOKEN_REFRESH_CLAIM_TTL_SECONDS),
            )
        time.sleep(garmin_constants.TOKEN_REFRESH_POLL_SECONDS)
        with core_database.SessionLocal() as db:
            current = get_user_garminconnect_session(user_id, db)
    return current


def _claim_refresh(user_id: uuid.UUID, claims: garmin_rate_limit_store.GarminRateLimitStore) -> bytes | None:
    """Claim the user's token refresh, failing open when the shared state is unreachable.

    A refresh that races is recoverable by relinking, whereas failing closed would stop every sync for as
    long as the state is down.

    Args:
        user_id: The user whose token is about to be refreshed.
        claims: The shared Garmin Connect state holding the refresh claim.

    Returns:
        The owner token to release the claim with, :data:`core.refresh_claim.UNRECORDED_OWNER` when the state is
        unreachable, or ``None`` when another caller holds the claim.
    """
    try:
        return claims.claim_token_refresh(user_id)
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not claim the Garmin Connect token refresh; refreshing anyway",
            exc_info=err,
            extra=core_logger.context(user_id=user_id),
        )
        return core_refresh_claim.UNRECORDED_OWNER


def _release_refresh(user_id: uuid.UUID, owner: bytes, claims: garmin_rate_limit_store.GarminRateLimitStore) -> None:
    """Release the user's token refresh claim; when the shared state is unreachable it expires on its own.

    Args:
        user_id: The user whose token was refreshed.
        owner: The owner token _claim_refresh returned.
        claims: The shared Garmin Connect state holding the refresh claim.
    """
    try:
        claims.release_token_refresh(user_id, owner)
    except platform_providers.StateBackendUnavailableError as err:
        logger.warning(
            "Could not release the Garmin Connect token refresh claim; it expires",
            exc_info=err,
            extra=core_logger.context(user_id=user_id),
        )


def _refresh_under_claim(user_id: uuid.UUID) -> GarminSession | None:
    """Refresh the stored token of a user while this process holds the refresh claim.

    The token is read again first, as the process that held the claim before may have refreshed it, or the account
    may have been re-linked with a personal API key, which has no token to refresh. When
    Garmin Connect refuses the refresh token the session is returned as it is: its token may still work for a few
    minutes, and the rejection of a call is handled by :func:`handle_rejected_token`.

    Args:
        user_id: The user whose token to refresh.

    Returns:
        The session holding the refreshed token, or ``None`` when the account was unlinked meanwhile.

    Raises:
        GarminRateLimitedError: When Garmin Connect rate limits the refresh.
        GarminConnectConnectionError: When Garmin Connect could not answer the refresh.
    """
    with core_database.SessionLocal() as db:
        stored = get_user_garminconnect_session(user_id, db)
    if stored is None:
        return None
    client = stored.client
    if not isinstance(client, garmin_connect_client_service.ConnectClient) or not client.token_expires_soon():
        return stored
    try:
        client.refresh_token()
    except garmin_client_service.GarminAuthRejectedError as err:
        logger.warning(
            "Garmin Connect refused the token refresh", exc_info=err, extra=core_logger.context(user_id=user_id)
        )
        return stored
    save_refreshed_token(user_id, client, stored.token)
    return stored


def save_refreshed_token(
    user_id: uuid.UUID, client: garmin_connect_client_service.ConnectClient, stored_token: dict[str, Any]
) -> None:
    """Store the token a sync's username and password client refreshed, so the next sync restores a live one.

    Garmin Connect may rotate the refresh token, in which case the stored one stops working.
    A failure is logged, not raised: the sync itself has already finished.

    Args:
        user_id: The user the session belongs to.
        client: The client the sync used.
        stored_token: The token as stored when the client was restored.
    """
    try:
        token = client.storable_token_if_refreshed(stored_token)
        if token is None:
            return
        with core_database.SessionLocal() as db:
            if garmin_crud.replace_garminconnect_token_if_token(user_id, stored_token, token, db):
                db.commit()
                logger.debug("Garmin Connect token refreshed", extra=core_logger.context(user_id=user_id))
    except (sqlalchemy.exc.SQLAlchemyError, core_exceptions.CryptographyError) as err:
        logger.error(
            "Failed to store the refreshed Garmin Connect token",
            exc_info=err,
            extra=core_logger.context(user_id=user_id),
        )


def linked_user_ids(after_id: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """Page through the users who have linked Garmin Connect, in a short session of its own.

    Args:
        after_id: Return only users with an id greater than this.
        limit: Maximum number of user ids to return.

    Returns:
        The linked user ids, ascending.
    """
    with core_database.SessionLocal() as db:
        return garmin_crud.list_user_ids_with_garminconnect_linked(after_id, limit, db)


def rate_limit_error(
    err: Exception, user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore
) -> core_exceptions.TooManyRequestsError:
    """Record that Garmin Connect refused a call as rate limited, and build the error for it.

    Garmin Connect reports no reset time, so the account is left alone for one cooldown, in every
    process, and the refresh waits that long before it tries again.

    Args:
        err: The rate-limit error Garmin Connect raised.
        user_id: The user whose account was limited.
        rate_limits: The shared Garmin Connect rate-limit state.

    Returns:
        The error to raise, carrying when the refresh may run again.
    """
    logger.warning("Garmin Connect rate limit hit", exc_info=err, extra=core_logger.context(user_id=user_id))
    return core_exceptions.TooManyRequestsError(
        "Garmin Connect rate limit exceeded. Please try again later.",
        scope=core_exceptions.TooManyRequestsScope.PROVIDER,
        retry_at=rate_limits.mark_rate_limited(user_id),
    )


def raise_if_rate_limited(user_id: uuid.UUID, rate_limits: garmin_rate_limit_store.GarminRateLimitStore) -> None:
    """Refuse a Garmin Connect call while the user's account is rate limited.

    Args:
        user_id: The user about to be synced.
        rate_limits: The shared Garmin Connect rate-limit state.

    Raises:
        TooManyRequestsError: When the account is rate limited, carrying when the limit clears.
    """
    retry_at = rate_limits.rate_limited_until(user_id)
    if retry_at is not None:
        logger.debug("Garmin Connect rate limit active, skipping the call", extra=core_logger.context(user_id=user_id))
        raise core_exceptions.TooManyRequestsError(
            "Garmin Connect rate limit exceeded. Please try again later.",
            scope=core_exceptions.TooManyRequestsScope.PROVIDER,
            retry_at=retry_at,
        )


def handle_rejected_token(
    user_id: uuid.UUID,
    session: GarminSession,
    err: Exception,
    rate_limits: garmin_rate_limit_store.GarminRateLimitStore,
) -> None:
    """Unlink an account whose token Garmin Connect rejected during a sync, and tell the user.

    A client refreshes its token itself and drops the reason when it cannot, so a call made with an expired token is
    refused whether Garmin Connect refuses the refresh token or could not answer. The refresh is therefore made again
    first, and only its refusal unlinks the account; anything else fails the sync, which runs again.

    Args:
        user_id: The user whose sync was rejected.
        session: The session the sync used.
        err: The authentication error Garmin Connect raised.
        rate_limits: The shared Garmin Connect rate-limit state, which also holds the refresh claim.

    Raises:
        TooManyRequestsError: When the refresh is rate limited or another process keeps refreshing the token.
        GarminConnectConnectionError: When Garmin Connect could not answer the refresh.
        UpstreamError: When the token could be refreshed after all, so the sync has a live one when it runs again.
    """
    if _needs_refresh(session):
        with linked_session(user_id, rate_limits) as renewed:
            if renewed is not None and not _needs_refresh(renewed):
                raise core_exceptions.UpstreamError("Garmin Connect did not renew the token during the sync") from err
    logger.warning(
        "Garmin Connect token expired. Unlinking account. User must re-link",
        exc_info=err,
        extra=core_logger.context(user_id=user_id),
    )
    with core_database.SessionLocal() as db:
        unlink_expired_account(user_id, session.token, db)


def unlink_expired_account(user_id: uuid.UUID, token: dict[str, Any], db: Session) -> None:
    """Unlink an account whose Garmin Connect token expired and tell the user.

    The unlink and the notification row commit together; the live push is published after.
    Nothing happens when the stored token is no longer ``token``: the user re-linked, or
    another job already unlinked it and told them.

    Args:
        user_id: The user whose account to unlink.
        token: The stored token that Garmin Connect rejected.
        db: The caller's session, which this commits.
    """
    if not garmin_crud.unlink_garminconnect_account_if_token(user_id, token, db):
        db.rollback()
        logger.info(
            "Garmin Connect token changed since it expired; account left linked",
            extra=core_logger.context(user_id=user_id),
        )
        return
    method = garmin_link_method(token)
    notification, ws_message = notifications_integration.create_garmin_token_expired_notification(
        user_id, db, method=method.value if method is not None else None
    )
    jasil_audit.stage(
        db,
        garmin_audit_actions.ACCOUNT_REVOKE,
        target_type="user",
        target_id=str(user_id),
        target_owner_id=str(user_id),
    )
    db.commit()
    notifications_integration.push_notification(user_id, notification, ws_message)
    logger.info(
        "Expired Garmin Connect account unlinked",
        extra=core_logger.context(user_id=user_id),
    )


def reencrypt_stored_secrets(db: Session) -> None:
    """Re-encrypt the secrets in the stored Garmin Connect tokens under the first FERNET_KEY.

    Does nothing while one key is configured.

    Args:
        db: SQLAlchemy database session.
    """
    core_key_rotation.reencrypt_in_batches(
        "garmin_links",
        lambda after_id, limit: garmin_crud.stage_reencrypt_batch_garmin(after_id, limit, db),
        db,
    )


def export_profile_records(user_id: uuid.UUID, db: Session) -> list[garmin_schema.GarminProfileSettings]:
    """List the user's Garmin Connect settings for a profile export: the gear sync setting, never the token.

    Args:
        user_id: The exporting user.
        db: Database session.

    Returns:
        The one settings record, or none when the user has no Garmin Connect rows.
    """
    link = garmin_crud.get_garmin_link(user_id, db)
    return [garmin_schema.GarminProfileSettings(sync_gear=link.sync_gear)] if link is not None else []


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the Garmin Connect gear sync setting a profile archive carries for the importing user.

    Only the setting is read: the token belongs to the account that linked it, so a crafted archive cannot plant it
    on the importing account.
    The setting lives with the link, which an unlink clears with it, so an account that is not linked takes none.

    Args:
        records: The archived settings records.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        1 when the setting was staged, 0 when the archive holds none or an invalid one, or Garmin Connect is not linked.

    Raises:
        NotFoundError: If the user has no Garmin Connect link row.
    """
    value = records[0].get("sync_gear") if records else None
    if value is None:
        return 0
    try:
        settings = garmin_schema.GarminProfileSettings(sync_gear=value)
    except ValidationError:
        logger.warning("Skipped invalid Garmin Connect settings in a profile import")
        return 0
    if not garmin_crud.set_garminconnect_sync_gear_if_linked(user_id, settings.sync_gear, db):
        logger.info("Skipped the Garmin Connect gear sync setting of a profile import: Garmin Connect is not linked")
        return 0
    return 1
