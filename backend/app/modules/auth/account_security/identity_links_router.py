"""The signed-in user's own identity provider links, mounted under ``/profile/identity-providers``."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, Security, status

import core.dependencies as core_dependencies
import core.network as core_network
import core.pagination as core_pagination
import core.rate_limit as core_rate_limit
import modules.auth.account_security.identity_link_service as identity_link_service
import modules.auth.dependencies as auth_dependencies
import modules.auth.identity_provider_links.schema as auth_identity_links_schema
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.identity_providers.schema as identity_providers_schema
import modules.auth.schema as auth_schema
import modules.users.users.schema as users_schema

router = APIRouter()


@router.post(
    "/{idp_id}/link",
    response_model=identity_providers_schema.BrowserFlowStartRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:security"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def start_idp_link(
    idp_id: core_dependencies.UuidId,
    link: users_schema.IdentityProviderLinkStart,
    request: Request,
    response: Response,
    token_user_id: auth_dependencies.CurrentUserId,
    token_session_id: auth_dependencies.CurrentSessionId,
    step_up_store: Annotated[
        auth_dependencies.StepUpStore,
        Depends(auth_dependencies.get_step_up_attempts),
    ],
    state: core_dependencies.PlatformState,
    db: core_dependencies.DbSession,
) -> identity_providers_schema.BrowserFlowStartRead:
    """Start linking an identity provider to the authenticated user's account.

    Linking enables persistent sign-in, so it needs step-up verification in ``step_up``: ``current_password`` (or, for
    an
    account without one, ``idp_reauth``), and an MFA code when MFA is enabled. The browser then follows
    ``authorization_url``, signs in at the provider, and the callback returns to ``redirect``. For a web client the
    response sets a cookie that binds the link to this browser. For a native-app ``redirect`` the app opens
    ``authorization_url`` in the system browser, which is not the app's HTTP client: the URL is an Endurain address
    with a single-use ticket that lives two minutes, and the browser that opens it receives the binding cookie and is
    redirected to the provider. A native-app link also sends ``code_challenge``, the S256 challenge of a PKCE verifier
    the app keeps; a web link must not send one. A web link is created at the callback, which returns to ``redirect``
    with ``idp_link=success`` or ``idp_link=error``. A native-app link is not: the callback returns to ``redirect``
    with a single-use ``idp_link_code`` (or ``idp_link=error``), and the app creates the link by sending that code and
    its verifier to ``POST /profile/identity-providers/{idp_id}/link/complete`` from the session that started it.
    """
    flow = identity_link_service.start_idp_link(
        idp_id,
        link,
        core_network.get_ip_address(request),
        token_user_id,
        token_session_id,
        step_up_store,
        state,
        db,
    )
    if isinstance(flow, identity_providers_contracts.BrowserFlowStart):
        auth_dependencies.set_idp_browser_binding_cookie(response, flow.browser_binding)
    return identity_providers_schema.BrowserFlowStartRead(authorization_url=flow.authorization_url)


@router.post(
    "/{idp_id}/link/complete",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:security"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def complete_idp_link(
    idp_id: core_dependencies.UuidId,
    completion: identity_providers_schema.IdentityProviderLinkComplete,
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    token_session_id: auth_dependencies.CurrentSessionId,
    state: core_dependencies.PlatformState,
    db: core_dependencies.DbSession,
) -> None:
    """Complete a native app's identity-provider link with the code the provider's callback returned.

    The app sends the ``idp_link_code`` from its redirect and the PKCE verifier of the ``code_challenge`` it started
    the link with, from the session that started it. The code lives two minutes and is spent by the first request
    that presents it, whatever the outcome. A code that is unknown, expired, spent, issued for another provider, user
    or session, or sent with the wrong verifier is a 400; a password, MFA or session change since the link started is
    a 403; a provider account already linked is a 409.
    """
    identity_link_service.complete_idp_link(idp_id, completion, token_user_id, token_session_id, state, db)
    return None


@router.post(
    "/{idp_id}/step-up",
    response_model=identity_providers_schema.BrowserFlowStartRead,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:security"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def start_idp_step_up(
    idp_id: core_dependencies.UuidId,
    start: identity_providers_schema.StepUpStartRequest,
    request: Request,
    response: Response,
    token_user_id: auth_dependencies.CurrentUserId,
    token_session_id: auth_dependencies.CurrentSessionId,
    step_up_store: Annotated[
        auth_dependencies.StepUpStore,
        Depends(auth_dependencies.get_step_up_attempts),
    ],
    state: core_dependencies.PlatformState,
    db: core_dependencies.DbSession,
) -> identity_providers_schema.BrowserFlowStartRead:
    """Start a fresh sign-in with a linked identity provider, for an account without a local password.

    Such an account has no password to prove, so a sensitive operation asks for this instead: the browser
    follows ``authorization_url``, the provider signs the user in again, and the callback returns to
    ``redirect`` with a single-use ``step_up_ticket`` in the URL fragment. The sensitive request then sends the
    ticket and the PKCE verifier of ``code_challenge`` as ``idp_reauth``. For a web client the response sets a cookie
    that binds the sign-in to this browser. For a native-app ``redirect`` the app opens ``authorization_url`` in the
    system browser instead: the URL is an Endurain address with a single-use ticket that lives two minutes, the browser
    that opens it receives the binding cookie, and the callback returns to the app with ``step_up_ticket`` in the query.
    """
    flow = identity_link_service.start_idp_step_up(
        idp_id,
        start,
        core_network.get_ip_address(request),
        token_user_id,
        token_session_id,
        step_up_store,
        state,
        db,
    )
    if isinstance(flow, identity_providers_contracts.BrowserFlowStart):
        auth_dependencies.set_idp_browser_binding_cookie(response, flow.browser_binding)
    return identity_providers_schema.BrowserFlowStartRead(authorization_url=flow.authorization_url)


# Identity Provider Management Endpoints
@router.get(
    "",
    response_model=auth_identity_links_schema.IdentityProviderLinkPage,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:security"])],
)
def get_my_identity_providers(
    token_user_id: auth_dependencies.CurrentUserId,
    page: core_pagination.ListPage,
    db: core_dependencies.DbSession,
) -> auth_identity_links_schema.IdentityProviderLinkPage:
    """Retrieve one page of the authenticated user's identity provider links.

    Each link carries its connection metadata and the provider's name, slug, icon and type.
    """
    return identity_link_service.get_user_identity_provider_links(token_user_id, page, db)


@router.post(
    "/{idp_id}/unlink",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Security(auth_dependencies.check_scopes, scopes=["account:security"])],
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE)
def delete_my_identity_provider(
    idp_id: core_dependencies.UuidId,
    body: auth_schema.StepUpRequest,
    request: Request,
    token_user_id: auth_dependencies.CurrentUserId,
    token_session_id: auth_dependencies.CurrentSessionId,
    step_up_store: Annotated[
        auth_dependencies.StepUpStore,
        Depends(auth_dependencies.get_step_up_attempts),
    ],
    db: core_dependencies.DbSession,
) -> None:
    """Delete (unlink) an identity provider from the authenticated user's account.

    This endpoint allows users to remove the association between their
    account and a specific identity provider. It requires step-up
    verification (current password or a fresh identity-provider
    sign-in, and MFA when enabled) and includes
    safety checks to prevent account lockout by ensuring users maintain
    at least one authentication method (either a password or another
    IdP link).
    """
    identity_link_service.delete_identity_provider_link(
        idp_id, body.step_up, token_user_id, token_session_id, step_up_store, db
    )
    return None
