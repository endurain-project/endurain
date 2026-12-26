"""Identity-provider operations exposed to auth peers."""

import uuid

import jasil.runtime as platform_runtime
from jasil.providers import StateProvider
from sqlalchemy.orm import Session

import core.config as core_config
import modules.auth.identity_provider_links.contracts as identity_links_contracts
import modules.auth.identity_provider_links.integration_service as identity_provider_links_integration
import modules.auth.identity_provider_links.schema as identity_links_schema
import modules.auth.identity_providers.authorization_service as identity_providers_authorization
import modules.auth.identity_providers.browser_ticket_store as identity_providers_browser_tickets
import modules.auth.identity_providers.callback_service as identity_providers_callbacks
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.identity_providers.crud as identity_providers_crud
import modules.auth.identity_providers.end_session_service as identity_providers_end_session
import modules.auth.identity_providers.link_code_store as identity_providers_link_codes
import modules.auth.identity_providers.oidc_client_service as identity_providers_oidc_client
import modules.auth.identity_providers.staged_sign_in_store as identity_providers_staged_sign_ins
import modules.auth.identity_providers.step_up_ticket_store as identity_providers_step_up_tickets
import modules.auth.identity_providers.token_service as identity_providers_tokens
import modules.auth.identity_providers.user_provisioning_service as identity_providers_user_provisioning
import modules.auth.identity_providers.utils as identity_providers_utils
import modules.users.users.schema as users_schema


def _oidc_client() -> identity_providers_oidc_client.OidcClientService:
    """Resolve runtime state and build the provider client at this entrypoint."""
    return identity_providers_oidc_client.OidcClientService(platform_runtime.get_state(), core_config.API_VERSION)


def _authorization_service() -> identity_providers_authorization.AuthorizationService:
    """Build the service that starts provider flows at this entrypoint."""
    return identity_providers_authorization.AuthorizationService(_oidc_client(), core_config.settings.ENDURAIN_HOST)


def get_identity_provider(idp_id: uuid.UUID, db: Session) -> identity_providers_contracts.IdentityProviderState | None:
    """Return a provider's stored state."""
    return identity_providers_crud.get_identity_provider(idp_id, db)


def enrich_user_identity_providers(
    idp_links: list[identity_links_contracts.IdentityLinkRead],
    user_id: uuid.UUID,
    db: Session,
) -> list[identity_links_schema.IdentityProviderLinkRead]:
    """Add identity-provider display fields to a user's links."""
    if not idp_links:
        return []
    idps = identity_providers_crud.get_identity_providers_by_ids([link.idp_id for link in idp_links], db)
    return identity_provider_links_integration.enrich_user_identity_providers(idp_links, idps, user_id)


def validate_link_start(redirect: str | None, code_challenge: str | None) -> None:
    """Refuse a link's return path that is not allowed, and a PKCE challenge that does not fit it.

    The return path must be a relative path or a configured native-app address. A native-app link needs an S256
    challenge, and any other link must not send one.
    """
    identity_providers_utils.validate_redirect_url(redirect, core_config.settings.ALLOWED_REDIRECT_URIS)
    identity_providers_utils.validate_link_challenge(redirect, code_challenge)


def is_native_redirect(redirect: str | None) -> bool:
    """Tell whether a validated redirect is an address a native app receives."""
    return identity_providers_utils.is_native_redirect(redirect)


def issue_browser_ticket(state: StateProvider, authorization_url: str, browser_binding: str) -> str:
    """Issue the single-use ticket that hands a native app's link or step-up to the system browser, and return its URL.

    Args:
        state: The platform state provider.
        authorization_url: The provider's authorization URL the redeeming browser is sent to.
        browser_binding: The secret the redeeming browser keeps in a cookie.

    Returns:
        The Endurain URL the app opens in the system browser.
    """
    ticket = identity_providers_browser_tickets.BrowserTicketStore(state).issue(
        identity_providers_contracts.BrowserTicket(authorization_url=authorization_url, browser_binding=browser_binding)
    )
    return identity_providers_utils.append_query_params(
        f"{core_config.settings.ENDURAIN_HOST}{core_config.ROOT_PATH}/public/idp/link", {"ticket": ticket}
    )


def stage_browser_link(
    user_id: uuid.UUID,
    idp_id: uuid.UUID,
    redirect: str | None,
    client_ip: str | None,
    session_id: uuid.UUID,
    ends_other_sessions: bool,
    db: Session,
    *,
    security_generation: int,
    code_challenge: str | None,
) -> identity_providers_contracts.StagedBrowserFlow:
    """Stage the OAuth state of a user linking a provider from the browser; the caller commits, then builds the URL.

    ``session_id`` is the session that started the link; ``ends_other_sessions`` says whether the link ends the
    user's other sessions, all but that one. ``security_generation`` is what the caller read before it verified the
    step-up. ``code_challenge`` is the S256 challenge of a native app's link, which the app completes with
    :func:`complete_native_link`; it is None for a browser's link, which the callback completes.
    """
    return _authorization_service().stage_browser_link(
        user_id,
        idp_id,
        redirect,
        client_ip,
        core_config.settings.ALLOWED_REDIRECT_URIS,
        session_id,
        ends_other_sessions,
        db,
        security_generation=security_generation,
        code_challenge=code_challenge,
    )


def complete_native_link(
    state: StateProvider,
    idp_id: uuid.UUID,
    code: str,
    code_verifier: str,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    db: Session,
) -> None:
    """Stage, in the caller's transaction, the link a native app's provider sign-in proved; the caller commits.

    The code is spent by the first request that presents it, whatever the outcome. The link, its audit row, its event
    and, when the start asked for it, the end of the user's other sessions are staged.

    Args:
        state: The platform state provider, which holds the link code.
        idp_id: The provider the request names.
        code: The link code the provider's callback handed to the app.
        code_verifier: The PKCE verifier of the challenge the app started the link with.
        user_id: The authenticated user.
        session_id: The caller's session.
        db: Database session holding the caller's transaction.

    Raises:
        NotFoundError: If the provider does not exist or is disabled.
        InvalidInputError: If the code is unknown, expired or already presented, or was not issued for this provider,
            user and session, or the verifier does not match its challenge.
        PermissionDeniedError: If the account or the session changed since the link started.
        ConflictError: If the provider account is already linked.
        StateUnavailableError: If the state store is unavailable.
    """
    identity_providers_callbacks.complete_native_link(
        identity_providers_link_codes.LinkCodeStore(state), idp_id, code, code_verifier, user_id, session_id, db
    )


def stage_step_up(
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    idp_id: uuid.UUID,
    action: identity_providers_constants.StepUpAction,
    code_challenge: str,
    redirect: str,
    client_ip: str | None,
    db: Session,
    *,
    security_generation: int,
) -> identity_providers_contracts.StagedBrowserFlow:
    """Stage a step-up re-authentication's OAuth state; the caller commits, then builds the URL.

    ``security_generation`` is what the caller read before it started the step-up.
    """
    return _authorization_service().stage_step_up(
        user_id,
        session_id,
        idp_id,
        action,
        code_challenge,
        redirect,
        client_ip,
        core_config.settings.ALLOWED_REDIRECT_URIS,
        db,
        security_generation=security_generation,
    )


def authorization_url(staged: identity_providers_contracts.StagedBrowserFlow) -> str:
    """Build the provider URL of a committed link or step-up; it touches no database."""
    return _authorization_service().authorization_url(staged)


def read_step_up_ticket(state: StateProvider, ticket: str) -> identity_providers_contracts.StepUpTicket | None:
    """Return a step-up ticket without redeeming it."""
    return identity_providers_step_up_tickets.StepUpTicketStore(state).read(ticket)


def redeem_step_up_ticket(state: StateProvider, ticket: str) -> identity_providers_contracts.StepUpTicket | None:
    """Redeem a step-up ticket atomically, so it pays for exactly one request."""
    return identity_providers_step_up_tickets.StepUpTicketStore(state).redeem(ticket)


def apply_staged_sign_in(
    state: StateProvider, session_id: uuid.UUID, user: users_schema.UserRead, idp_id: uuid.UUID, db: Session
) -> users_schema.UserRead:
    """Stage, in the caller's transaction, what the callback of an identity-provider session left for the account.

    The caller has claimed the session and commits; it then calls :func:`discard_staged_sign_in`. The link of an
    account matched by email, the profile sync and the link's last-login stamp are applied, with their audit rows and
    events. A session whose staged record is missing completes with nothing applied when the account is already
    linked to the provider.

    Args:
        state: The platform state provider.
        session_id: The session being completed.
        user: The account the session belongs to.
        idp_id: The provider the session signed in through.
        db: Database session holding the completion's transaction.

    Returns:
        The account after the sync.

    Raises:
        SessionEndedError: If what was staged cannot be applied, or the record is missing for an account that
            needed its link; the caller rolls back and does not sign the user in.
        StateUnavailableError: If the state store is unavailable.
    """
    staged = identity_providers_staged_sign_ins.StagedSignInStore(state).read(session_id)
    return identity_providers_user_provisioning.apply_staged_sign_in(user, idp_id, staged, db)


def discard_staged_sign_in(state: StateProvider, session_id: uuid.UUID) -> None:
    """Remove what the callback of a session staged, once the session's completion committed."""
    identity_providers_staged_sign_ins.StagedSignInStore(state).discard(session_id)


def request_idp_token_refresh(user_id: uuid.UUID, session_id: uuid.UUID, db: Session) -> None:
    """Clear the session's retired IdP token now and queue its refresh if it is expiring, with the caller's commit."""
    identity_providers_tokens.IdpTokenService(_oidc_client()).request_idp_token_refresh(user_id, session_id, db)


def read_end_session(session_id: uuid.UUID, db: Session) -> identity_providers_contracts.EndSessionRequest | None:
    """Read the provider and ID token a session signed in with, before the session ends; None if it used none."""
    return identity_providers_end_session.EndSessionService.read_end_session(session_id, db)


def end_session_url(
    request: identity_providers_contracts.EndSessionRequest, post_logout_redirect_uri: str | None
) -> str | None:
    """Build the provider URL that ends the session at the provider, after the caller committed; None on failure.

    It may reach the network for discovery, so no database session may be open. A failure is logged and answers
    None, because the Endurain session has already ended.
    """
    return identity_providers_end_session.EndSessionService(_oidc_client()).end_session_url(
        request, post_logout_redirect_uri
    )
