"""Principal resolution and authentication operations."""

import uuid
from datetime import UTC, datetime

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.auth.access_tokens.integration_service as access_tokens_integration
import modules.auth.api_keys.integration_service as api_keys_integration
import modules.auth.authentication.audit_actions as authentication_audit_actions
import modules.auth.authentication.constants as authentication_constants
import modules.auth.authentication.event_publishers as authentication_event_publishers
import modules.auth.mfa.integration_service as mfa_integration
import modules.auth.sessions.integration_service as sessions_integration
import modules.server_settings.contracts as server_settings_contracts
import modules.server_settings.integration_service as server_settings_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
from modules.auth.contracts import (
    AccessTokenCred,
    ApiKeyCred,
    ClientApp,
    OAuthCred,
    PasswordCred,
    Principal,
    SessionCookieCred,
)

logger = core_logger.get_logger(__name__)


def _must_enrol_mfa(
    user: users_schema.UserRead, require_mfa: server_settings_contracts.RequireMfa, db: Session
) -> bool:
    """Tell whether the server requires MFA of an account that has none.

    Read at every resolution, from the user and settings rows it already reads, so enrolling MFA or changing the
    setting takes effect on the next request and no token carries a stale answer. An account the setting does not
    cover costs no query; a covered one costs one indexed lookup.

    Args:
        user: The user read model.
        require_mfa: Which accounts must have MFA.
        db: Database session.

    Returns:
        True when the setting covers the account and it has not enrolled a second factor.
    """
    if not require_mfa.covers(is_admin=user.access_type == "admin"):
        return False
    return not mfa_integration.get_mfa_enabled_for_users([user.id], db).get(user.id, False)


def _build_principal(
    user: users_schema.UserRead,
    scopes: list[str],
    credential: (PasswordCred | AccessTokenCred | ApiKeyCred | SessionCookieCred | OAuthCred),
    *,
    mfa_enrolment_required: bool,
) -> Principal:
    """Build a ``Principal`` from a user read model.

    Args:
        user: The user read model.
        scopes: List of granted OAuth2 scope strings.
        credential: Typed credential variant.
        mfa_enrolment_required: Whether the server requires MFA of the account and it has none.

    Returns:
        Principal: Frozen principal ready to cache on
            ``request.state``.
    """
    return Principal(
        user_id=user.id,
        username=user.username,
        email=user.email,
        is_active=bool(user.active),
        is_superuser=user.access_type == "admin",
        scopes=frozenset(scopes),
        credential=credential,
        mfa_enrolment_required=mfa_enrolment_required,
    )


def read_session_id_claim(
    token_manager: access_tokens_integration.TokenManager,
    token: str,
    token_type: access_tokens_integration.TokenType,
) -> uuid.UUID:
    """Read the ``sid`` claim of a token as a session id.

    Args:
        token_manager: The token manager that checks the token's signature.
        token: The encoded token.
        token_type: The kind of token, which decides the keys its signature is checked with.

    Returns:
        The session id the claim names.

    Raises:
        InvalidTokenError: If the claim is missing or is not the text of a UUID.
    """
    sid = token_manager.get_token_claim(token, "sid", token_type)
    try:
        if not isinstance(sid, str):
            raise ValueError("the 'sid' claim is not text")
        return uuid.UUID(sid)
    except ValueError as err:
        logger.warning("Token refused: malformed 'sid' claim")
        raise core_exceptions.InvalidTokenError("Invalid token: 'sid' claim must be a session id") from err


def resolve_from_access_token(
    access_token: str,
    token_manager: access_tokens_integration.TokenManager,
    db: Session,
) -> Principal:
    """Validate a JWT access token and return a Principal.

    Args:
        access_token: The raw JWT string from the
            Authorization header.
        db: Database session.
        token_manager: Token manager that signs and validates the tokens.

    Returns:
        Principal: Resolved principal with an
            :class:`~auth.contracts.AccessTokenCred`.

    Raises:
        InvalidTokenError: If the token is expired, invalid, or its session
            or user no longer exists or is active, or the session passed its idle or absolute timeout.
    """
    token_manager.validate_access_expiration_logged(access_token)

    sub = token_manager.get_token_claim(access_token, "sub", access_tokens_integration.TokenType.ACCESS)
    try:
        user_id = uuid.UUID(sub) if isinstance(sub, str) else None
    except ValueError:
        user_id = None
    if user_id is None:
        logger.warning("Access token refused: malformed 'sub' claim")
        raise core_exceptions.InvalidTokenError("Invalid token: 'sub' claim must be a user id")

    session_id = read_session_id_claim(token_manager, access_token, access_tokens_integration.TokenType.ACCESS)

    # A token of a deleted or deactivated user is a dead credential, not a refusal the caller may learn about.
    user = users_integration.get_user(user_id, db)
    if user is None or not user.active:
        logger.warning("Access token refused: its user is missing or inactive")
        raise core_exceptions.InvalidTokenError("User is no longer valid")

    # The token outlives its session unless it is checked: logging out, revoking sessions or a detected
    # refresh-token theft delete the session, and that must end the access token as well.
    session = sessions_integration.get_session_by_id_not_expired(session_id, db)
    if session is None or session.user_id != user.id:
        logger.warning(
            "Access token refused: its session is no longer valid for user <user_id>",
            extra=core_logger.context(user_id=user.id),
        )
        raise core_exceptions.InvalidTokenError("Session is no longer valid")

    # The access token can outlive the idle window, and a policy change reaches sessions that already exist, so the
    # timeouts are checked against the current policy on every request, as a refresh does.
    policy = server_settings_integration.get_access_policy(db)
    try:
        sessions_integration.validate_session_timeout(session, policy.session)
    except core_exceptions.UnauthenticatedError as err:
        logger.warning(
            "Access token refused: its session timed out for user <user_id>",
            extra=core_logger.context(user_id=user.id),
        )
        raise core_exceptions.InvalidTokenError(err.detail) from err

    # A token holds the scopes it was issued with, and no more than the user's role holds now: a demotion takes
    # effect on the next request, and a token cannot name a scope its role lacks.
    return _build_principal(
        user,
        sorted(
            _token_scopes(token_manager, access_token)
            & set(access_tokens_integration.scopes_for_access_type(user.access_type))
        ),
        AccessTokenCred(session_id=session_id, client_app=ClientApp(session.app_id, session.app_name)),
        mfa_enrolment_required=_must_enrol_mfa(user, policy.require_mfa, db),
    )


def _token_scopes(token_manager: access_tokens_integration.TokenManager, access_token: str) -> set[str]:
    """Return the scopes an access token carries.

    Args:
        access_token: The raw access token, already validated.
        token_manager: Token manager that reads the claims.

    Returns:
        The scopes of the space-separated ``scope`` claim.

    Raises:
        InvalidTokenError: If the claim is not a string.
    """
    scope = token_manager.get_token_claim(access_token, "scope", access_tokens_integration.TokenType.ACCESS)
    if not isinstance(scope, str):
        logger.warning("Access token refused: malformed 'scope' claim")
        raise core_exceptions.InvalidTokenError("Invalid token: 'scope' claim must be a string")
    return set(scope.split())


def _refuse_api_key(
    reason: authentication_audit_actions.ApiKeyRefusalReason,
    outcome: jasil_audit.Outcome,
    *,
    api_key_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
) -> None:
    """Record a refused API key on a transaction of its own, since the request answers with an error.

    The key, its prefix and its hash are never recorded.

    Args:
        reason: Why the key was refused.
        outcome: ``FAILURE`` for a key that is not valid, ``DENIED`` for a valid key that policy refuses.
        api_key_id: The id of the key, when it was found.
        owner_id: The owner of the key, when it was found.
    """
    target = (
        {}
        if api_key_id is None
        else {"target_type": "api_key", "target_id": str(api_key_id), "target_owner_id": str(owner_id)}
    )
    jasil_audit.record_detached(
        authentication_audit_actions.API_KEY_AUTHENTICATE,
        outcome=outcome,
        **target,
        details=authentication_audit_actions.ApiKeyRefusalDetails(reason=reason),
    )


def resolve_from_api_key(
    raw_key: str,
    endpoint: str,
    ip_address: str,
    db: Session,
) -> Principal:
    """Validate a raw API key and return a Principal.

    Args:
        raw_key: The plain-text API key from the
            ``X-API-Key`` header or ``?api_key=``
            query parameter.
        endpoint: Path of the request, recorded in the audit log.
        ip_address: Client address of the request, recorded in the audit log.
        db: Database session.

    Returns:
        Principal: Resolved principal with an
            :class:`~auth.contracts.ApiKeyCred`.

    Raises:
        UnauthenticatedError: If the key is not found, its owner
            is inactive, or it is revoked or expired.

    Notes:
        Every refusal is audited as ``auth.api_key.authenticate``.
    """
    # The key is looked up by its SHA-256 digest, so a found row is the key and a missing one is refused.
    db_key = api_keys_integration.get_api_key_by_hash(api_keys_integration.hash_api_key(raw_key), db)
    if db_key is None:
        _refuse_api_key(authentication_audit_actions.ApiKeyRefusalReason.UNKNOWN_KEY, jasil_audit.Outcome.FAILURE)
        logger.warning(
            "API key refused: unknown key",
            extra=core_logger.context(endpoint=endpoint, ip=ip_address),
        )
        raise core_exceptions.UnauthenticatedError("Invalid API key", scheme="ApiKey")

    user = users_integration.require_user(db_key.user_id, db)
    if not user.active:
        # The key no longer authenticates anyone, as an inactive user's access token does not: 401, not 403.
        _refuse_api_key(
            authentication_audit_actions.ApiKeyRefusalReason.OWNER_INACTIVE,
            jasil_audit.Outcome.DENIED,
            api_key_id=db_key.id,
            owner_id=db_key.user_id,
        )
        logger.warning(
            "API key refused: its owner is inactive",
            extra=core_logger.context(
                key_prefix=db_key.key_prefix, user_id=db_key.user_id, endpoint=endpoint, ip=ip_address
            ),
        )
        raise core_exceptions.UnauthenticatedError("The API key's owner is inactive", scheme="ApiKey")

    if not db_key.is_active:
        _refuse_api_key(
            authentication_audit_actions.ApiKeyRefusalReason.REVOKED,
            jasil_audit.Outcome.FAILURE,
            api_key_id=db_key.id,
            owner_id=db_key.user_id,
        )
        logger.warning(
            "API key refused: key was revoked",
            extra=core_logger.context(
                key_prefix=db_key.key_prefix, user_id=db_key.user_id, endpoint=endpoint, ip=ip_address
            ),
        )
        raise core_exceptions.UnauthenticatedError("API key has been revoked", scheme="ApiKey")

    now = datetime.now(UTC)
    if now > db_key.expires_at:
        _refuse_api_key(
            authentication_audit_actions.ApiKeyRefusalReason.EXPIRED,
            jasil_audit.Outcome.FAILURE,
            api_key_id=db_key.id,
            owner_id=db_key.user_id,
        )
        logger.warning(
            "API key refused: key has expired",
            extra=core_logger.context(
                key_prefix=db_key.key_prefix, user_id=db_key.user_id, endpoint=endpoint, ip=ip_address
            ),
        )
        raise core_exceptions.UnauthenticatedError("API key has expired", scheme="ApiKey")

    # Stamped at most once per interval: a key reading data would otherwise write a row on every request.
    if db_key.last_used_at is None or now - db_key.last_used_at >= authentication_constants.API_KEY_LAST_USED_INTERVAL:
        authentication_event_publishers.publish_api_key_used(db_key.id, db)

    logger.debug(
        "API key authenticated",
        extra=core_logger.context(
            key_prefix=db_key.key_prefix,
            user_id=db_key.user_id,
            endpoint=endpoint,
            ip=ip_address,
        ),
    )

    # A key holds the scopes it was created with, and no more than its owner's role holds now.
    return _build_principal(
        user,
        sorted(set(db_key.scopes) & set(access_tokens_integration.scopes_for_access_type(user.access_type))),
        ApiKeyCred(
            api_key_id=db_key.id,
            key_prefix=db_key.key_prefix,
            name=db_key.name,
        ),
        mfa_enrolment_required=_must_enrol_mfa(user, server_settings_integration.get_access_policy(db).require_mfa, db),
    )
