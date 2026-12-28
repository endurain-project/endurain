"""The end of an SSO login, link or step-up flow: the provider's callback, user matching and session creation."""

import hmac
import uuid
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Literal, NoReturn
from urllib.parse import quote

import httpx2
import jasil.audit as jasil_audit
from authlib.integrations.base_client import OAuthError
from authlib.integrations.httpx_client import OAuth2Client
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.hashing as core_hashing
import core.logger as core_logger
import core.timezone as core_timezone
import modules.auth.client_apps.integration_service as client_apps_integration
import modules.auth.computation as auth_computation
import modules.auth.constants as auth_constants
import modules.auth.contracts as auth_contracts
import modules.auth.identity_provider_links.integration_service as identity_provider_links_integration
import modules.auth.identity_providers.audit_actions as idp_audit_actions
import modules.auth.identity_providers.claim_mapping as claim_mapping
import modules.auth.identity_providers.constants as idp_constants
import modules.auth.identity_providers.contracts as identity_provider_contracts
import modules.auth.identity_providers.crud as idp_crud
import modules.auth.identity_providers.event_publishers as idp_event_publishers
import modules.auth.identity_providers.id_token_service as id_token_service
import modules.auth.identity_providers.link_code_store as link_code_store
import modules.auth.identity_providers.oidc_client_service as oidc_client_service
import modules.auth.identity_providers.staged_sign_in_store as staged_sign_in_store
import modules.auth.identity_providers.step_up_ticket_store as step_up_ticket_store
import modules.auth.identity_providers.token_service as token_service
import modules.auth.identity_providers.user_provisioning_service as user_provisioning_service
import modules.auth.identity_providers.utils as identity_provider_utils
import modules.auth.lockout.integration_service as lockout_integration
import modules.auth.login_audit.audit_actions as login_audit_actions
import modules.auth.login_audit.integration_service as login_audit_integration
import modules.auth.oauth_state.constants as oauth_state_constants
import modules.auth.oauth_state.integration_service as oauth_state_integration
import modules.auth.oauth_state.schema as oauth_state_schema
import modules.auth.security_generation.integration_service as security_generation_integration
import modules.auth.sessions.audit_actions as sessions_audit_actions
import modules.auth.sessions.integration_service as sessions_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)


@dataclass(frozen=True)
class CallbackResult:
    """The outcome of a sign-in or link callback.

    Attributes:
        user: The user who signed in, or whose account the provider was linked to.
        userinfo: The claims the provider returned for the user.
        mode: Whether the callback signed the user in or linked the provider.
        redirect_path: Where the frontend sends the user after a sign-in, when the flow named one.
        token_response: The provider's token response of a sign-in, kept for the session it creates; empty for a
            link, which creates no session. It holds secrets, so it is left out of the representation.
        staged: What the completion of a sign-in to an existing account applies to it, stored with the session the
            sign-in creates; None for a link and for a new account. It holds the provider's claims, so it is left out
            of the representation.
        link_code_url: The native app's redirect carrying the code that completes its link; None unless the callback
            of a native app's link issued one. The code is a secret, so it is left out of the representation.
    """

    user: users_schema.UserRead
    userinfo: dict[str, Any]
    mode: Literal["login", "link"]
    redirect_path: str | None = None
    token_response: dict[str, Any] = field(default_factory=dict, repr=False)
    staged: identity_provider_contracts.StagedSignIn | None = field(default=None, repr=False)
    link_code_url: str | None = field(default=None, repr=False)


class CallbackService:
    """Finish an SSO login, account-link or step-up flow when the identity provider calls back."""

    def __init__(
        self,
        oidc: oidc_client_service.OidcClientService,
        tokens: token_service.IdpTokenService,
        step_up_tickets: step_up_ticket_store.StepUpTicketStore,
        staged_sign_ins: staged_sign_in_store.StagedSignInStore,
        link_codes: link_code_store.LinkCodeStore,
        frontend_host: str,
    ) -> None:
        """Initialize the service with the provider client, its stores and the frontend host.

        The stores hold the provider tokens, the step-up tickets, the staged sign-ins and the codes that complete
        native apps' links.
        """
        self._oidc = oidc
        self._tokens = tokens
        self._step_up_tickets = step_up_tickets
        self._staged_sign_ins = staged_sign_ins
        self._link_codes = link_codes
        self._frontend_host = frontend_host

    def get_unused_oauth_state(self, state_id: str, db: Session) -> oauth_state_schema.OAuthStateRead | None:
        """Return an OAuth state that is unexpired and not yet consumed.

        Args:
            state_id: State returned by the provider.
            db: Database session.

        Returns:
            The state, or ``None`` if it is unknown, expired or used.
        """
        return oauth_state_integration.get_oauth_state_by_id_and_not_used(state_id, db)

    def claim_oauth_state(self, state_id: str, db: Session) -> bool:
        """Consume an OAuth state exactly once and commit the claim.

        The claim is committed at once so a callback that fails later cannot be replayed with the same state.

        Args:
            state_id: State returned by the provider.
            db: Database session.

        Returns:
            True if this call consumed the state, False if another callback already had.
        """
        claimed = oauth_state_integration.mark_oauth_state_used(state_id, db)
        db.commit()
        logger.debug(
            "OAuth state claim committed: <state_id> (claimed=<claimed>)",
            extra=core_logger.context(state_id=core_hashing.log_fingerprint(state_id), claimed=claimed),
        )
        return claimed

    def prepare_callback(
        self, idp_slug: str, state: str, browser_binding: str | None, db: Session
    ) -> tuple[identity_provider_contracts.IdentityProviderState, oauth_state_schema.OAuthStateRead]:
        """Accept a provider callback: find its provider and claim its one-time state.

        The state is looked up by its opaque id and checked against the provider named in the URL, because
        without that a state minted for one provider could be replayed against another's callback. Every flow
        must also finish in the browser that started it: a login's provider URL is otherwise all an attacker
        needs to have the victim sign in to a session the attacker holds, a link's to bind a victim's provider
        account to their own, and a step-up's to have the victim prove a sign-in for the attacker's session. It
        is then claimed atomically, so of two concurrent callbacks with the same state only one continues. A state
        that is unknown, bound elsewhere, finished by another browser or already used gets the same answer, so a
        caller learns nothing about which of those it was.

        Args:
            idp_slug: Slug of the provider from the callback URL.
            state: The ``state`` parameter the provider echoed back.
            browser_binding: The browser's binding cookie, if it sent one.
            db: Database session.

        Returns:
            The provider and the claimed OAuth state.

        Raises:
            NotFoundError: If the provider does not exist or is disabled.
            InvalidInputError: If the state is unknown, expired, bound to another provider or already used.
        """
        idp = idp_crud.get_identity_provider_by_slug(idp_slug, db)
        if not idp or not idp.enabled:
            raise core_exceptions.NotFoundError("Identity provider not found or disabled")

        oauth_state = self.get_unused_oauth_state(state, db)
        if not oauth_state:
            logger.warning(
                "OAuth state not found in database: <value_1>",
                extra=core_logger.context(value_1=core_hashing.log_fingerprint(state)),
            )
            _record_state_refusal(idp.id, None)
            raise core_exceptions.InvalidInputError("Invalid or expired OAuth state")
        if oauth_state.idp_id is not None and oauth_state.idp_id != idp.id:
            logger.warning(
                "OAuth state IdP mismatch for state <value_1>: state.idp_id=<idp_id>, callback idp.id=<id>",
                extra=core_logger.context(
                    value_1=core_hashing.log_fingerprint(state), idp_id=oauth_state.idp_id, id=idp.id
                ),
            )
            _record_state_refusal(idp.id, oauth_state)
            raise core_exceptions.InvalidInputError("Invalid or expired OAuth state")
        if not _is_bound_browser(browser_binding, oauth_state.browser_binding_hash):
            logger.warning(
                "IdP <purpose> callback refused for state <value_1>: not the browser that started it",
                extra=core_logger.context(
                    purpose=oauth_state.purpose,
                    value_1=core_hashing.log_fingerprint(state),
                    user_id=oauth_state.user_id,
                ),
            )
            _record_browser_mismatch(idp.id, oauth_state)
            raise core_exceptions.InvalidInputError("Invalid or expired OAuth state")
        if not self.claim_oauth_state(state, db):
            logger.warning(
                "OAuth state replay/race rejected: <value_1>",
                extra=core_logger.context(value_1=core_hashing.log_fingerprint(state)),
            )
            _record_state_refusal(idp.id, oauth_state)
            raise core_exceptions.InvalidInputError("Invalid or expired OAuth state")

        logger.debug(
            "OAuth callback received for state <value_1> (client_type=<client_type>)",
            extra=core_logger.context(value_1=core_hashing.log_fingerprint(state), client_type=oauth_state.client_type),
        )
        return idp, oauth_state

    def complete_callback(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        code: str | None,
        error: str | None,
        state: str,
        oauth_state: oauth_state_schema.OAuthStateRead,
        ip_address: str,
        user_agent: str,
        db: Session,
        *,
        iss: str | None = None,
    ) -> str:
        """Finish a callback and return where to send the browser, whatever happened.

        This is the browser leg of the flow, so it always ends in a redirect: a failure after the state was
        claimed (the provider refused the code, a user could not be created) must not leave the user on a JSON
        error. A failed link or step-up returns to the page that started it with an error flag, and a failed
        login to the native app that started it, or else to the login page.

        Args:
            idp: The provider the callback came from.
            code: The authorization code, or ``None`` when the provider answered with an error.
            error: The provider's error code, when it sent no code.
            state: The ``state`` parameter, as the provider echoed it.
            oauth_state: The claimed OAuth state.
            ip_address: Client address, recorded on the new session.
            user_agent: Client user agent, recorded on the new session.
            db: Database session.
            iss: The ``iss`` parameter of the callback, if it carried one (RFC 9207).

        Returns:
            The URL to redirect the browser to.
        """
        if code is None:
            logger.warning(
                "IdP <name> answered a <purpose> callback with an error instead of a code: <error>",
                extra=core_logger.context(name=idp.name, purpose=oauth_state.purpose, error=(error or "")[:128]),
            )
            _record_provider_refusal(idp.id, oauth_state, _PROVIDER_ERROR)
            return self._failure_url(oauth_state)
        if oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.STEP_UP:
            step_up_state = oauth_state_schema.StepUpOAuthStateRead.model_validate(oauth_state, from_attributes=True)
            return self.complete_step_up_callback(idp, code, step_up_state, db, iss=iss)
        try:
            result = self.handle_callback(idp, code, state, oauth_state, db, iss=iss)
            user = result.user

            if result.link_code_url is not None:
                logger.info(
                    "IdP link code issued to the native app of user <username_log_id>, IdP <name>",
                    extra=core_logger.context(
                        username_log_id=lockout_integration.username_log_identifier(user.username), name=idp.name
                    ),
                )
                return result.link_code_url
            if result.mode == "link":
                logger.info(
                    "IdP link successful for user <username_log_id>, IdP <name>",
                    extra=core_logger.context(
                        username_log_id=lockout_integration.username_log_identifier(user.username), name=idp.name
                    ),
                )
                return identity_provider_utils.build_link_result_url(
                    self._frontend_host, oauth_state.redirect_path, idp.name, success=True
                )

            # Login: a session without tokens, which the token exchange completes after PKCE.
            session_id = self.create_callback_session(
                user,
                ip_address,
                user_agent,
                oauth_state,
                idp.id,
                result.token_response,
                db,
                idp_sid=_provider_session_id(result.userinfo),
                staged=result.staged,
            )
            redirect_url = f"{self._frontend_host}/login?sso=success&session_id={session_id}"
            redirect_path = result.redirect_path
            if redirect_path:
                # Encoded so a "&" or "#" in the path cannot start another query parameter; "/" and ":" stay
                # readable and the frontend decodes the value back.
                redirect_url += f"&redirect={quote(redirect_path, safe='/:')}"
                # A native-app address tells the frontend to skip its own token exchange and pass the session id
                # on to the native app.
                if identity_provider_utils.is_native_redirect(redirect_path):
                    redirect_url += "&external_redirect=true"

            # The session id is the handle exchanged for tokens, so only a one-way fingerprint is logged.
            logger.info(
                "SSO login successful for user <username_log_id> via <name> (session=<value_3>)",
                extra=core_logger.context(
                    username_log_id=lockout_integration.username_log_identifier(user.username),
                    name=idp.name,
                    value_3=core_hashing.log_fingerprint(str(session_id)),
                ),
            )
            return redirect_url
        except user_provisioning_service.SsoSignInRefusedError as err:
            # A provider's configuration the login page explains, not a failure of this server.
            logger.warning(
                "SSO sign-in refused for IdP <name>: <detail>",
                extra=core_logger.context(name=idp.name, detail=err.detail),
            )
            return self._login_error_url(oauth_state, err.login_error)
        except core_exceptions.ProcessingError as err:
            logger.error("Error in SSO callback: <err>", exc_info=err, extra=core_logger.context(err=err))
            return self._failure_url(oauth_state)
        except core_exceptions.DomainError as err:
            # The provider failed or refused, or the account cannot be linked: an expected outcome, not a bug.
            logger.warning(
                "SSO callback for IdP <name> refused: <err>",
                extra=core_logger.context(name=idp.name, err=err),
            )
            return self._failure_url(oauth_state)
        except Exception as err:
            logger.error("Error in SSO callback: <err>", exc_info=err, extra=core_logger.context(err=err))
            return self._failure_url(oauth_state)

    def _failure_url(self, oauth_state: oauth_state_schema.OAuthStateBase) -> str:
        """Return where a failed callback sends the browser: back to where its flow started.

        Args:
            oauth_state: The claimed OAuth state.

        Returns:
            The URL to redirect the browser to.
        """
        if oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.STEP_UP:
            return identity_provider_utils.build_step_up_result_url(
                self._frontend_host, oauth_state.redirect_path, {"step_up_error": "failed"}
            )
        if oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LINK:
            return identity_provider_utils.build_link_result_url(
                self._frontend_host, oauth_state.redirect_path, None, success=False
            )
        return self._login_error_url(oauth_state, "sso_failed")

    def _login_error_url(self, oauth_state: oauth_state_schema.OAuthStateBase, error: str) -> str:
        """Return where a failed sign-in sends the browser: the native app that started it, else the login page.

        Args:
            oauth_state: The claimed OAuth state.
            error: The ``error`` code the login page shows.

        Returns:
            The URL to redirect the browser to.
        """
        return identity_provider_utils.build_login_error_url(self._frontend_host, oauth_state.redirect_path, error)

    def handle_callback(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        code: str,
        state: str,
        oauth_state: oauth_state_schema.OAuthStateRead,
        db: Session,
        *,
        iss: str | None = None,
    ) -> CallbackResult:
        """Handle the OAuth2/OIDC callback from an identity provider.

        This method processes the authorization code received from an identity provider,
        validates the state parameter, exchanges the code for tokens, retrieves user
        information, and either creates/updates a user session (login mode) or links
        the identity provider to an existing user account (link mode).

        Args:
            idp (identity_provider_contracts.IdentityProviderState): The identity provider configuration object.
            code (str): The authorization code returned by the identity provider.
            state (str): The state parameter for CSRF protection (database state ID).
            request (Request): The FastAPI/Starlette request object.
            db (Session): SQLAlchemy database session.
            oauth_state (oauth_state_schema.OAuthStateRead): OAuth-state data.
            iss (str | None): The ``iss`` parameter of the callback, if it carried one (RFC 9207).

        Returns:
            CallbackResult: The user, the provider's claims, whether the callback signed in or linked, and the
                sign-in's redirect path.

        Raises:
            domain error: With appropriate status codes for various error conditions:
                - 400 BAD_REQUEST: Invalid/expired state, missing parameters, user ID mismatch
                - 404 NOT_FOUND: User not found during link mode
                - 409 CONFLICT: IdP account already linked to a user
                - 500 INTERNAL_SERVER_ERROR: Unexpected errors during authentication
                - 502 BAD_GATEWAY: IdP communication errors, invalid responses
                - 504 GATEWAY_TIMEOUT: IdP not responding

        Notes:
            - State parameter must be valid and not older than 10 minutes (CSRF protection)
            - In link mode, validates that the IdP account is not already linked to any user
            - In login mode, creates new user accounts if they don't exist (SSO provisioning)
            - In login mode, returns the provider's tokens so the session that signs the user in stores them
            - A provider that issues an ID token (OIDC, or OAuth 2.0 with the openid scope) must return one that
              verifies against the discovered issuer and signing keys, with the nonce of the authorization request
            - Cleans up OAuth state from database after successful completion
        """
        oauth_client: OAuth2Client | None = None
        try:
            # Use database-backed OAuth state (mandatory for all clients)
            redirect_path = oauth_state.redirect_path
            client_type = oauth_state.client_type

            logger.debug(
                "Using database OAuth state for IdP <name> (client_type=<client_type>)",
                extra=core_logger.context(name=idp.name, client_type=client_type),
            )

            is_link_mode = oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LINK
            link_user_id = oauth_state.user_id

            if is_link_mode:
                # Link mode: OAuth state was created during authenticated linking request
                # The user_id in oauth_state proves the user initiated this link
                logger.debug(
                    "Link mode detected for IdP <name>, user_id=<link_user_id>",
                    extra=core_logger.context(name=idp.name, link_user_id=link_user_id),
                )

            # Decrypt credentials and resolve endpoints using helper methods
            client_id = self._oidc.decrypt_client_id(idp)
            client_secret = self._oidc.decrypt_client_secret(idp)
            token_endpoint = self._oidc.resolve_token_endpoint(idp)

            # Get OIDC configuration (for userinfo, jwks_uri, issuer)
            userinfo_endpoint = idp.userinfo_endpoint
            jwks_uri = None
            expected_issuer = None
            config: dict[str, Any] = {}
            require_id_token = identity_provider_utils.requires_id_token(idp)

            if require_id_token:
                # A login identified by a verified ID token needs discovery to succeed.
                config = self._oidc.get_oidc_configuration(idp) or {}
                jwks_uri, expected_issuer = oidc_client_service.require_signing_keys(idp, config)
                userinfo_endpoint = userinfo_endpoint or config.get("userinfo_endpoint")
            elif idp.issuer_url:
                # Discovery logs its own failure and returns None; the provider then goes on without it
                discovered = self._oidc.get_oidc_configuration(idp)
                if discovered:
                    config = discovered
                    # Get userinfo endpoint if not manually configured
                    if not userinfo_endpoint:
                        userinfo_endpoint = discovered.get("userinfo_endpoint")

                    # Get JWKS URI for ID token verification
                    jwks_uri = discovered.get("jwks_uri")
                    expected_issuer = discovered.get("issuer")

            logger.debug(
                "OIDC discovery complete for <name>: userinfo=<value_2>, jwks_uri=<value_3>, issuer=<value_4>",
                extra=core_logger.context(
                    name=idp.name,
                    value_2=bool(userinfo_endpoint),
                    value_3=bool(jwks_uri),
                    value_4=bool(expected_issuer),
                ),
            )

            # The response must come from the provider it was requested of, before its code is redeemed.
            oidc_client_service.require_matching_response_issuer(idp, config, iss)

            # Retrieve nonce from database state
            expected_nonce = oauth_state.nonce

            # Exchange code for tokens
            redirect_uri = identity_provider_utils.build_redirect_uri(self._frontend_host, idp.slug)

            oauth_client = self._oidc.create_oauth_client(
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
            )
            try:
                token_response = self._exchange_code(
                    idp, oauth_client, token_endpoint, code, oauth_state.idp_code_verifier
                )
            except core_exceptions.DomainError:
                _record_provider_refusal(idp.id, oauth_state, _TOKEN_EXCHANGE_FAILED)
                raise

            # Get user information with ID token verification
            try:
                userinfo = self._oidc.get_userinfo(
                    token_response=token_response,
                    userinfo_endpoint=userinfo_endpoint,
                    client=oauth_client,
                    jwks_uri=jwks_uri,
                    expected_issuer=expected_issuer,
                    expected_audience=client_id,
                    expected_nonce=expected_nonce,
                    require_id_token=require_id_token,
                )
            except core_exceptions.UnauthenticatedError:
                if not is_link_mode:
                    _record_login_refusal(
                        jasil_audit.Outcome.FAILURE, login_audit_actions.LoginFailureReason.INVALID_ID_TOKEN
                    )
                raise

            # Extract subject (unique user identifier)
            subject = identity_provider_utils.normalise_subject(userinfo.get("sub") or userinfo.get("id"))
            if subject is None:
                _record_provider_refusal(idp.id, oauth_state, _NO_SUBJECT)
                logger.debug(
                    "IdP <name> did not provide 'sub' or 'id' claim in userinfo: <value_2>",
                    extra=core_logger.context(name=idp.name, value_2=list(userinfo.keys())),
                )
                raise core_exceptions.UpstreamError(
                    f"Identity provider {idp.name} did not provide required user identifier. "
                    "Please contact administrator."
                )

            # Handle link mode differently from login mode
            if is_link_mode and link_user_id:
                # LINK MODE: Associate IdP with existing authenticated user

                # Verify user exists
                user = users_integration.get_user(link_user_id, db)
                if not user:
                    user_provisioning_service.record_identity_link_refused(
                        link_user_id,
                        idp.id,
                        idp_audit_actions.IdentityLinkRefusal.USER_NOT_FOUND,
                        jasil_audit.Outcome.FAILURE,
                    )
                    raise core_exceptions.NotFoundError("User not found")

                # A native app's link is finished by whichever browser opened its ticket, so it is not linked here:
                # the app completes it with the code and the verifier of the challenge it started the link with.
                if identity_provider_utils.is_native_redirect(redirect_path):
                    return self._issue_link_code(idp, user, subject, userinfo, oauth_state, redirect_path)

                # Nothing commits between this check and the link below, and the generation row stays locked
                # until that commit, so a security change cannot slip in between.
                stale = _stale_flow(user, oauth_state, db)
                if stale is not None:
                    logger.warning(
                        "Identity provider link refused for user <link_user_id>: <reason>",
                        extra=core_logger.context(link_user_id=link_user_id, reason=stale),
                    )
                    user_provisioning_service.record_identity_link_refused(link_user_id, idp.id, _LINK_REFUSALS[stale])
                    raise core_exceptions.PermissionDeniedError("This link request can no longer be completed")

                # The browser binding proved the user started this link, so the rows below name them as actor.
                with login_audit_integration.acting_as_user(link_user_id):
                    user = _stage_link(
                        user,
                        idp,
                        subject,
                        claim_mapping.synced_claims(idp, userinfo),
                        oauth_state.ends_other_sessions,
                        oauth_state.session_id,
                        db,
                    )
                    logger.info(
                        "User <username_log_id> (id=<link_user_id>) linked IdP <name>",
                        extra=core_logger.context(
                            username_log_id=lockout_integration.username_log_identifier(user.username),
                            link_user_id=link_user_id,
                            name=idp.name,
                        ),
                    )
                    db.commit()

                # Return special structure for link mode (no new session created)
                return CallbackResult(user=user, userinfo=userinfo, mode="link")
            else:
                # LOGIN MODE: Find or create user and establish session
                try:
                    user, staged = user_provisioning_service.find_or_create_user(idp, subject, userinfo, db)
                except user_provisioning_service.SsoAccountInactiveError as err:
                    _record_login_refusal(
                        jasil_audit.Outcome.DENIED,
                        login_audit_actions.LoginFailureReason.INACTIVE,
                        user_id=err.user_id,
                    )
                    raise
                except core_exceptions.PermissionDeniedError:
                    _record_login_refusal(
                        jasil_audit.Outcome.DENIED, login_audit_actions.LoginFailureReason.PROVISIONING_REFUSED
                    )
                    raise

                # A new account awaiting verification or approval is committed so the administrator sees it, and
                # the sign-in is refused when the session is created; the tokens are stored with that session. An
                # existing account has nothing written to it: what its sign-in applies is staged with the session.
                db.commit()
                logger.info(
                    "User <username_log_id> authenticated via IdP <name>",
                    extra=core_logger.context(
                        username_log_id=lockout_integration.username_log_identifier(user.username), name=idp.name
                    ),
                )

                return CallbackResult(
                    user=user,
                    userinfo=userinfo,
                    mode="login",
                    redirect_path=redirect_path,
                    token_response=token_response,
                    staged=staged,
                )

        except core_exceptions.DomainError:
            # Re-raise domain errors as-is (already have proper status codes and messages)
            raise
        except Exception as err:
            # Catch-all for unexpected errors
            logger.debug(
                "Unexpected error handling OAuth callback for IdP <name>: <err>",
                exc_info=err,
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise core_exceptions.ProcessingError(
                f"An unexpected error occurred during authentication with {idp.name}. "
                "Please try again or contact administrator."
            ) from err
        finally:
            if oauth_client is not None:
                oauth_client.close()

    def _issue_link_code(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        user: users_schema.UserRead,
        subject: str,
        userinfo: dict[str, Any],
        oauth_state: oauth_state_schema.OAuthStateRead,
        redirect_path: str,
    ) -> CallbackResult:
        """Hand a native app's link to the app: store what the sign-in proved under a code for its redirect.

        Nothing is written to the account. The code completes the link only for the user and session that started
        it, with the verifier of the challenge the state recorded (:func:`complete_native_link`).

        Args:
            idp: The provider that signed in.
            user: The user who started the link.
            subject: The provider's identifier of the account that signed in.
            userinfo: The claims the provider returned.
            oauth_state: The claimed link state.
            redirect_path: The native app's redirect the link returns to.

        Returns:
            The callback's result, with the app's redirect carrying the code.

        Raises:
            InvalidInputError: If the state records no PKCE challenge, so no app could complete the link.
            StateUnavailableError: If the state store is unavailable.
        """
        if oauth_state.code_challenge is None:
            logger.warning(
                "Identity provider link refused for user <user_id>: the native link's state has no PKCE challenge",
                extra=core_logger.context(user_id=user.id),
            )
            user_provisioning_service.record_identity_link_refused(
                user.id, idp.id, idp_audit_actions.IdentityLinkRefusal.INVALID_STATE, jasil_audit.Outcome.FAILURE
            )
            raise core_exceptions.InvalidInputError("This link request can no longer be completed")
        code = self._link_codes.issue(
            identity_provider_contracts.PendingLink(
                user_id=user.id,
                session_id=oauth_state.session_id,
                idp_id=idp.id,
                subject=subject,
                code_challenge=oauth_state.code_challenge,
                security_generation=oauth_state.security_generation,
                ends_other_sessions=oauth_state.ends_other_sessions,
                claims=claim_mapping.synced_claims(idp, userinfo),
            )
        )
        return CallbackResult(
            user=user,
            userinfo=userinfo,
            mode="link",
            link_code_url=identity_provider_utils.append_query_params(redirect_path, {"idp_link_code": code}),
        )

    def complete_step_up_callback(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        code: str,
        oauth_state: oauth_state_schema.StepUpOAuthStateRead,
        db: Session,
        *,
        iss: str | None = None,
    ) -> str:
        """Finish a step-up: prove a fresh sign-in of the linked provider account and hand back a ticket.

        Only a signed ID token proves who signed in and when, so userinfo is never consulted. The sign-in must
        be of the provider account linked to the user who started the step-up, and recent enough
        (``auth_time``); nothing else changes: no user is created or updated, no link is made and no provider
        token or session is stored.

        Args:
            idp: The provider the callback came from.
            code: The authorization code.
            oauth_state: The claimed step-up state.
            db: Database session.
            iss: The ``iss`` parameter of the callback, if it carried one (RFC 9207).

        Returns:
            The page or native app that started the step-up, with ``step_up_ticket`` or ``step_up_error``.
        """
        try:
            subject = self._verify_step_up_sign_in(idp, code, oauth_state, iss)
            link = identity_provider_links_integration.get_user_identity_provider_by_subject_and_idp_id(
                idp.id, subject, db
            )
            if link is None or link.user_id != oauth_state.user_id:
                logger.warning(
                    "Step-up refused for user <user_id>: IdP <name> signed in an account not linked to them",
                    extra=core_logger.context(user_id=oauth_state.user_id, name=idp.name),
                )
                _record_step_up_refusal(
                    oauth_state, jasil_audit.Outcome.DENIED, login_audit_actions.StepUpFailureReason.NOT_LINKED
                )
                return self._failure_url(oauth_state)
            stale = _stale_flow(users_integration.get_user(link.user_id, db), oauth_state, db)
            if stale is not None:
                logger.warning(
                    "Step-up refused for user <user_id>: the account or session changed since it started",
                    extra=core_logger.context(user_id=oauth_state.user_id),
                )
                _record_step_up_refusal(oauth_state, jasil_audit.Outcome.DENIED, _STEP_UP_REFUSALS[stale])
                return self._failure_url(oauth_state)
            ticket = self._step_up_tickets.issue(
                identity_provider_contracts.StepUpTicket(
                    user_id=link.user_id,
                    session_id=oauth_state.session_id,
                    idp_id=idp.id,
                    code_challenge=oauth_state.code_challenge,
                    action=oauth_state.action,
                    security_generation=oauth_state.security_generation,
                )
            )
        except _StaleSignInError as err:
            logger.warning(
                "Step-up refused for user <user_id>: IdP <name> did not prove a fresh sign-in (<reason>)",
                extra=core_logger.context(user_id=oauth_state.user_id, name=idp.name, reason=str(err)),
            )
            _record_step_up_refusal(
                oauth_state, jasil_audit.Outcome.FAILURE, login_audit_actions.StepUpFailureReason.NOT_FRESH
            )
            return identity_provider_utils.build_step_up_result_url(
                self._frontend_host, oauth_state.redirect_path, {"step_up_error": "not_fresh"}
            )
        except core_exceptions.DomainError as err:
            logger.warning(
                "Step-up re-authentication with IdP <name> failed for user <user_id>",
                exc_info=err,
                extra=core_logger.context(user_id=oauth_state.user_id, name=idp.name),
            )
            _record_step_up_refusal(oauth_state, jasil_audit.Outcome.FAILURE, _PROVIDER_ERROR.step_up)
            return self._failure_url(oauth_state)
        except Exception as err:
            # The browser leg always ends in a redirect, so a bug still lands on the failure page, without a ticket.
            logger.error(
                "Unexpected error in step-up re-authentication with IdP <name> for user <user_id>",
                exc_info=err,
                extra=core_logger.context(user_id=oauth_state.user_id, name=idp.name),
            )
            _record_step_up_refusal(oauth_state, jasil_audit.Outcome.FAILURE, _PROVIDER_ERROR.step_up)
            return self._failure_url(oauth_state)
        logger.info(
            "User <user_id> re-authenticated with IdP <name> for <action>",
            extra=core_logger.context(user_id=oauth_state.user_id, name=idp.name, action=oauth_state.action),
        )
        return identity_provider_utils.build_step_up_result_url(
            self._frontend_host, oauth_state.redirect_path, {"step_up_ticket": ticket}
        )

    def _exchange_code(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        oauth_client: OAuth2Client,
        token_endpoint: str,
        code: str,
        code_verifier: str | None,
    ) -> dict[str, Any]:
        """Redeem an authorization code at the provider's token endpoint.

        Args:
            idp: The provider.
            oauth_client: The client that redeems the code.
            token_endpoint: The provider's token endpoint.
            code: The authorization code.
            code_verifier: The PKCE verifier stored with the authorization request.

        Returns:
            The provider's token response.

        Raises:
            UpstreamTimeoutError: If the provider does not answer in time.
            UpstreamError: If the provider cannot be reached, answers with an HTTP error or refuses the code.
            ProcessingError: If the token response is malformed or the token endpoint URL cannot be sent to.
        """
        try:
            return oauth_client.fetch_token(
                token_endpoint,
                grant_type="authorization_code",
                code=code,
                code_verifier=code_verifier,
            )
        except httpx2.TimeoutException as err:
            logger.warning(
                "Timeout connecting to IdP <name> token endpoint: <err>",
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise oidc_client_service.UpstreamTimeoutError(
                f"Identity provider {idp.name} is not responding. Please try again later."
            ) from err
        except httpx2.HTTPStatusError as err:
            logger.warning(
                "HTTP error from IdP <name> token endpoint: <status_code>",
                extra=core_logger.context(name=idp.name, status_code=err.response.status_code),
            )
            # Check for common OAuth2 error responses
            if err.response.status_code == 400:
                detail = "Authorization code is invalid or expired. Please try logging in again."
            elif err.response.status_code == 401:
                detail = (
                    f"Identity provider {idp.name} rejected the authentication request. Please contact administrator."
                )
            else:
                detail = f"Identity provider {idp.name} returned an error. Please try again later."

            raise core_exceptions.UpstreamError(detail) from err
        except httpx2.RequestError as err:
            logger.warning(
                "Network error connecting to IdP <name>: <err>",
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise core_exceptions.UpstreamError(
                f"Unable to connect to identity provider {idp.name}. Please check your network connection."
            ) from err
        except OAuthError as err:
            # The provider answered with an OAuth error body (invalid_grant, invalid_client, ...).
            logger.warning(
                "IdP <name> refused the token exchange: <error>",
                extra=core_logger.context(name=idp.name, error=err.error),
            )
            raise core_exceptions.UpstreamError(
                f"Identity provider {idp.name} rejected the authentication request. Please try logging in again."
            ) from err
        except (ValueError, TypeError, OverflowError, httpx2.InvalidURL) as err:
            # A body that is not JSON or an expires_in that is not a number (authlib's int()), or a token
            # endpoint URL httpx cannot send to
            logger.debug(
                "Malformed token response or invalid token endpoint for IdP <name>: <err>",
                exc_info=err,
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise core_exceptions.ProcessingError("Failed to complete authentication. Please try again.") from err

    def _verify_step_up_sign_in(
        self,
        idp: identity_provider_contracts.IdentityProviderState,
        code: str,
        oauth_state: oauth_state_schema.OAuthStateBase,
        iss: str | None,
    ) -> str:
        """Redeem the code and return the subject of a verified, fresh ID token.

        Args:
            idp: The provider.
            code: The authorization code.
            oauth_state: The claimed step-up state.
            iss: The ``iss`` parameter of the callback, if it carried one (RFC 9207).

        Returns:
            The ``sub`` claim of the verified ID token.

        Raises:
            UpstreamTimeoutError: If the provider does not answer the code exchange in time.
            UpstreamError: If the provider publishes no issuer or signing keys, cannot be reached, refuses the
                code or returns no ID token.
            ProcessingError: If the token response is malformed or the token endpoint URL cannot be sent to.
            UnauthenticatedError: If the callback's ``iss`` is missing or wrong, or the ID token does not verify or
                names no subject.
            _StaleSignInError: If the ID token does not prove a sign-in within the step-up's limit.
        """
        client_id = self._oidc.decrypt_client_id(idp)
        config = self._oidc.get_oidc_configuration(idp) or {}
        jwks_uri, issuer = oidc_client_service.require_signing_keys(idp, config)
        oidc_client_service.require_matching_response_issuer(idp, config, iss)
        with self._oidc.create_oauth_client(
            client_id=client_id,
            client_secret=self._oidc.decrypt_client_secret(idp),
            redirect_uri=identity_provider_utils.build_redirect_uri(self._frontend_host, idp.slug),
        ) as oauth_client:
            token_response = self._exchange_code(
                idp, oauth_client, self._oidc.resolve_token_endpoint(idp), code, oauth_state.idp_code_verifier
            )
        id_token = token_response.get("id_token")
        if not isinstance(id_token, str):
            logger.warning("Step-up refused: IdP <name> returned no ID token", extra=core_logger.context(name=idp.name))
            raise core_exceptions.UpstreamError(f"Identity provider {idp.name} returned no ID token")
        claims = id_token_service.verify_id_token(
            self._oidc.fetch_jwks,
            id_token,
            jwks_uri,
            issuer,
            client_id,
            expected_nonce=oauth_state.nonce,
            access_token=token_response.get("access_token"),
        )
        _require_fresh_sign_in(claims, oauth_state)
        subject = identity_provider_utils.normalise_subject(claims.get("sub"))
        if subject is None:
            logger.warning(
                "Step-up refused: IdP <name> issued an ID token with no subject",
                extra=core_logger.context(name=idp.name),
            )
            raise core_exceptions.UnauthenticatedError("ID token names no subject")
        return subject

    def create_callback_session(
        self,
        user: users_schema.UserRead,
        ip_address: str,
        user_agent: str,
        oauth_state: oauth_state_schema.OAuthStateRead,
        idp_id: uuid.UUID,
        token_response: dict[str, Any],
        db: Session,
        *,
        idp_sid: str | None,
        staged: identity_provider_contracts.StagedSignIn | None,
    ) -> uuid.UUID:
        """Create the token-exchange session for a successful SSO login, with the provider tokens it signed in with.

        The session is for the client type the OAuth state recorded when the sign-in started, and a native-app
        redirect is recorded on it with the id of the app it belongs to. The session and the
        provider's sign-in are committed together. Until the token exchange claims the session
        it expires with the OAuth state, which is also when the exchange stops being possible; the exchange then
        gives it its real expiry. What the sign-in applies to an existing account is stored under the session for
        that same window, before the commit, and the session's completion applies it.

        Args:
            user: The user who signed in.
            ip_address: Client address, recorded on the session.
            user_agent: Client user agent, recorded on the session.
            oauth_state: The OAuth state the token exchange will validate.
            idp_id: The provider the user signed in through.
            token_response: The provider's token response.
            db: Database session.
            idp_sid: The provider session id of the verified ID token, or None when it named none.
            staged: What the session's completion applies to an existing account, or None for a new account.

        Returns:
            The new session's id.

        Raises:
            SsoSignInRefusedError: If the account is not active, with the login page's code for why.
            NotFoundError: If the provider was disabled or deleted since the callback began.
            StateUnavailableError: If the staged sign-in cannot be stored.
        """
        try:
            user_provisioning_service.require_active_user(user, db)
        except user_provisioning_service.SsoAccountInactiveError:
            _record_login_refusal(
                jasil_audit.Outcome.DENIED, login_audit_actions.LoginFailureReason.INACTIVE, user_id=user.id
            )
            raise
        # Disabling a provider ends its sessions in one transaction; the lock makes this one either see the
        # provider disabled or commit before that edit looks for sessions to end.
        if not idp_crud.lock_provider_enabled(idp_id, db):
            raise core_exceptions.NotFoundError("Identity provider not found or disabled")
        user_read = users_schema.UserRead.model_validate(user)
        session_id = uuid.uuid4()
        exchange_window_ends = core_timezone.to_utc_aware(oauth_state.expires_at)
        # The exchange redeems the session only while the account's security generation is still this one.
        oauth_state_integration.stamp_security_generation(
            oauth_state.id, security_generation_integration.current_generation(user_read.id, db), db
        )
        app_redirect_uri = (
            oauth_state.redirect_path if identity_provider_utils.is_native_redirect(oauth_state.redirect_path) else None
        )
        # The address was allowed when the sign-in started, so an app cannot name an id its address does not hold.
        client_app = (
            client_apps_integration.web_client_app(auth_contracts.ClientApp(oauth_state.app_id, oauth_state.app_name))
            if app_redirect_uri is None
            else auth_contracts.ClientApp(client_apps_integration.app_id_for_redirect(app_redirect_uri))
        )
        sessions_integration.create_session(
            session_id,
            user_read,
            auth_constants.ClientType(oauth_state.client_type),
            ip_address,
            user_agent,
            None,
            exchange_window_ends,
            db,
            oauth_state_id=oauth_state.id,
            amr=[auth_constants.AuthMethod.FEDERATED],
            device_hash=None,
            client_app=client_app,
            app_redirect_uri=app_redirect_uri,
        )
        self._tokens.store_session_tokens(session_id, user_read.id, idp_id, token_response, db, idp_sid=idp_sid)
        if staged is not None:
            # Rounded down, so the record does not outlive the session's exchange window; a window that has just
            # ended gets the shortest record the store keeps, and its session can no longer be exchanged.
            remaining = int((exchange_window_ends - datetime.now(UTC)).total_seconds())
            self._staged_sign_ins.stage(session_id, staged, ttl_seconds=max(remaining, 1))
        db.commit()
        logger.debug("SSO callback session created", extra=core_logger.context(user_id=user_read.id))
        return session_id


def _provider_session_id(claims: dict[str, Any]) -> str | None:
    """Return the provider session id (``sid``) a sign-in's verified ID token named, when it is usable.

    ``OidcClientService.get_userinfo`` takes ``sid`` only from the verified ID token. A value that is not a
    non-empty string of at most ``MAX_SESSION_ID_LENGTH`` characters is not stored, so a back-channel logout can
    name that sign-in only by its subject.

    Args:
        claims: The sign-in's identity claims.

    Returns:
        The ``sid``, or None when the ID token named none or named an unusable one.
    """
    sid = claims.get("sid")
    if isinstance(sid, str) and 0 < len(sid) <= id_token_service.MAX_SESSION_ID_LENGTH:
        return sid
    if sid is not None:
        logger.warning("ID token sid is not a usable string; the sign-in is stored without it")
    return None


class _StaleFlow(StrEnum):
    """Why a link or step-up that a user started can no longer be completed."""

    USER_INACTIVE = "user_inactive"
    SESSION_ENDED = "session_ended"
    SECURITY_CHANGED = "security_changed"


_LINK_REFUSALS = {
    _StaleFlow.USER_INACTIVE: idp_audit_actions.IdentityLinkRefusal.USER_INACTIVE,
    _StaleFlow.SESSION_ENDED: idp_audit_actions.IdentityLinkRefusal.SESSION_ENDED,
    _StaleFlow.SECURITY_CHANGED: idp_audit_actions.IdentityLinkRefusal.SECURITY_CHANGED,
}

_STEP_UP_REFUSALS = {
    _StaleFlow.USER_INACTIVE: login_audit_actions.StepUpFailureReason.USER_INACTIVE,
    _StaleFlow.SESSION_ENDED: login_audit_actions.StepUpFailureReason.SESSION_ENDED,
    _StaleFlow.SECURITY_CHANGED: login_audit_actions.StepUpFailureReason.SECURITY_CHANGED,
}


def _stale_flow(
    user: users_schema.UserRead | None,
    flow: oauth_state_schema.OAuthStateRead
    | oauth_state_schema.StepUpOAuthStateRead
    | identity_provider_contracts.PendingLink,
    db: Session,
) -> _StaleFlow | None:
    """Tell why a link or step-up can no longer be completed, taking the security generation's lock.

    The user proved they started the flow, but the account may have changed since: it can be deactivated, the
    session that started the flow can have ended, and a security change (a password or MFA change, a sign-out
    everywhere) moves the generation the flow recorded. The generation row is locked first and the starting
    session's row second, and both locks last until the caller's transaction ends, so neither a security change nor
    the revocation of that session can commit between this check and the completion.

    Args:
        user: The user the flow was started for, or None when they no longer exist.
        flow: The claimed state or the pending native link, with the session and security generation the flow was
            started under.
        db: Database session.

    Returns:
        The reason the flow is stale, or None when the user is active, the session alive and the generation
        current.
    """
    if user is None or not user.active:
        return _StaleFlow.USER_INACTIVE
    if not security_generation_integration.matches_locked(user.id, flow.security_generation, db):
        return _StaleFlow.SECURITY_CHANGED
    session = sessions_integration.lock_live_session(flow.session_id, db) if flow.session_id is not None else None
    if session is None or session.user_id != user.id:
        return _StaleFlow.SESSION_ENDED
    return None


def _stage_other_sessions_ended(user_id: uuid.UUID, keep_session_id: uuid.UUID, db: Session) -> None:
    """Stage the end of the user's sessions except the one that started a link, with its audit row.

    Args:
        user_id: ID of the user who linked the provider.
        keep_session_id: The session that started the link, kept.
        db: Database session.
    """
    ended = sessions_integration.delete_sessions_by_user(user_id, db, exclude_session_id=keep_session_id)
    if ended:
        jasil_audit.stage(
            db,
            sessions_audit_actions.SESSION_REVOKE,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
            details=sessions_audit_actions.SessionsRevokedDetails(sessions_revoked=ended),
        )


def _stage_link(
    user: users_schema.UserRead,
    idp: identity_provider_contracts.IdentityProviderState,
    subject: str,
    claims: identity_provider_contracts.SyncedClaims,
    ends_other_sessions: bool,
    keep_session_id: uuid.UUID | None,
    db: Session,
) -> users_schema.UserRead:
    """Stage the link of a provider account to a user, with its audit row and event; the caller commits.

    Args:
        user: The user the provider account is linked to.
        idp: The provider.
        subject: The provider's identifier of the account that signed in.
        claims: The claims the profile sync applies.
        ends_other_sessions: Whether the link ends the user's other sessions.
        keep_session_id: The session that started the link, kept when the others end.
        db: Database session.

    Returns:
        The user after the profile sync.

    Raises:
        ConflictError: If the provider account is already linked, to this user or another one.
    """
    existing_link = identity_provider_links_integration.get_user_identity_provider_by_subject_and_idp_id(
        idp.id, subject, db
    )
    if existing_link:
        if existing_link.user_id == user.id:
            user_provisioning_service.record_identity_link_refused(
                user.id, idp.id, idp_audit_actions.IdentityLinkRefusal.ALREADY_LINKED_TO_THIS_ACCOUNT
            )
            raise core_exceptions.ConflictError(f"This {idp.name} account is already linked to your account")
        user_provisioning_service.record_identity_link_refused(
            user.id, idp.id, idp_audit_actions.IdentityLinkRefusal.LINKED_TO_ANOTHER_ACCOUNT
        )
        raise core_exceptions.ConflictError(f"This {idp.name} account is already linked to another user")

    identity_provider_links_integration.create_user_identity_provider(
        user_id=user.id, idp_id=idp.id, idp_subject=subject, db=db
    )
    user_provisioning_service.stage_identity_link(user.id, idp.id, db)
    idp_event_publishers.publish_idp_linked(user.id, idp.id, db)
    if ends_other_sessions and keep_session_id is not None:
        _stage_other_sessions_ended(user.id, keep_session_id, db)
    return user_provisioning_service.update_user_from_idp(user, idp, claims, db)


def complete_native_link(
    link_codes: link_code_store.LinkCodeStore,
    idp_id: uuid.UUID,
    code: str,
    code_verifier: str,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    db: Session,
) -> None:
    """Stage the link a native app's provider sign-in proved, for the app that started it; the caller commits.

    The code is redeemed before it is checked, so it is presented once whatever the outcome and a wrong verifier
    cannot be retried. It completes the link only for the provider, user and session it was issued for, with the
    verifier of the challenge the link was started with, and only while the account, the session and the security
    generation are those the link started under.

    Args:
        link_codes: The store of link codes.
        idp_id: The provider the request names.
        code: The link code the provider's callback handed to the app.
        code_verifier: The PKCE verifier of the challenge the app started the link with.
        user_id: The authenticated user.
        session_id: The caller's session.
        db: Database session holding the caller's transaction.

    Raises:
        NotFoundError: If the provider does not exist or is disabled.
        InvalidInputError: If the code is unknown, expired or already presented, was issued for another provider,
            user or session, or the verifier does not match its challenge.
        PermissionDeniedError: If the account was deactivated, the session ended or a security change came since
            the link started.
        ConflictError: If the provider account is already linked.
        StateUnavailableError: If the state store is unavailable.
    """
    idp = idp_crud.get_identity_provider(idp_id, db)
    if idp is None or not idp.enabled:
        raise core_exceptions.NotFoundError("Identity provider not found or disabled")
    pending = link_codes.redeem(code)
    if pending is None:
        _refuse_link_code(user_id, idp_id, "the code is unknown, expired or already presented")
    mismatch = _link_code_mismatch(pending, idp_id, code_verifier, user_id, session_id)
    if mismatch is not None:
        _refuse_link_code(user_id, idp_id, mismatch)

    user = users_integration.require_user(user_id, db)
    stale = _stale_flow(user, pending, db)
    if stale is not None:
        logger.warning(
            "Identity provider link refused for user <user_id>: <reason>",
            extra=core_logger.context(user_id=user_id, reason=stale),
        )
        user_provisioning_service.record_identity_link_refused(user_id, idp_id, _LINK_REFUSALS[stale])
        raise core_exceptions.PermissionDeniedError("This link request can no longer be completed")
    _stage_link(user, idp, pending.subject, pending.claims, pending.ends_other_sessions, pending.session_id, db)


def _link_code_mismatch(
    pending: identity_provider_contracts.PendingLink,
    idp_id: uuid.UUID,
    code_verifier: str,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
) -> str | None:
    """Tell why a redeemed link code does not complete the caller's link, for the log.

    Args:
        pending: What the code carries.
        idp_id: The provider the request names.
        code_verifier: The PKCE verifier the request sent.
        user_id: The authenticated user.
        session_id: The caller's session.

    Returns:
        The reason, or None when the code was issued for this provider, user and session and the verifier hashes to
        its challenge.
    """
    if pending.idp_id != idp_id:
        return "the code was issued for another provider"
    if pending.user_id != user_id or pending.session_id != session_id:
        return "the code was issued for another user or session"
    try:
        auth_computation.validate_pkce_verifier(code_verifier, pending.code_challenge, "S256")
    except core_exceptions.InvalidInputError:
        return "the verifier does not match the challenge"
    return None


def _refuse_link_code(user_id: uuid.UUID, idp_id: uuid.UUID, reason: str) -> NoReturn:
    """Log and audit a link code that does not complete the caller's link, and refuse it with one answer.

    Every mismatch gets the same answer, so a caller learns nothing about whose code it presented.

    Args:
        user_id: The authenticated user, the target of the audit row.
        idp_id: The provider the request names.
        reason: Why the code was refused, for the log only.

    Raises:
        InvalidInputError: Always raised.
    """
    logger.warning(
        "Identity provider link code refused for user <user_id>: <reason>",
        extra=core_logger.context(user_id=user_id, reason=reason),
    )
    user_provisioning_service.record_identity_link_refused(
        user_id, idp_id, idp_audit_actions.IdentityLinkRefusal.INVALID_LINK_CODE, jasil_audit.Outcome.FAILURE
    )
    raise core_exceptions.InvalidInputError("Invalid or expired link code")


def _record_login_refusal(
    outcome: jasil_audit.Outcome, reason: login_audit_actions.LoginFailureReason, *, user_id: uuid.UUID | None = None
) -> None:
    """Audit a refused SSO sign-in, on its own transaction because the callback answers with a redirect.

    Args:
        outcome: ``FAILURE`` for a bad token or state, ``DENIED`` for a refusal by policy.
        reason: Why the sign-in was refused.
        user_id: The account the sign-in named, or None when none was matched.
    """
    login_audit_integration.record_login_refusal(
        login_audit_actions.LoginMethod.IDENTITY_PROVIDER, outcome, reason, user_id=user_id
    )


@dataclass(frozen=True)
class _ProviderFailure:
    """A refusal caused by the provider, in the reason each flow's audit action names it.

    Attributes:
        login: The reason of an ``auth.session.login`` row.
        link: The reason of an ``auth.identity_link.link`` row.
        step_up: The reason of an ``auth.step_up.verify`` row.
    """

    login: login_audit_actions.LoginFailureReason
    link: idp_audit_actions.IdentityLinkRefusal
    step_up: login_audit_actions.StepUpFailureReason


_PROVIDER_ERROR = _ProviderFailure(
    login_audit_actions.LoginFailureReason.PROVIDER_ERROR,
    idp_audit_actions.IdentityLinkRefusal.PROVIDER_ERROR,
    login_audit_actions.StepUpFailureReason.PROVIDER_FAILURE,
)
_TOKEN_EXCHANGE_FAILED = _ProviderFailure(
    login_audit_actions.LoginFailureReason.TOKEN_EXCHANGE_FAILED,
    idp_audit_actions.IdentityLinkRefusal.TOKEN_EXCHANGE_FAILED,
    login_audit_actions.StepUpFailureReason.PROVIDER_FAILURE,
)
_NO_SUBJECT = _ProviderFailure(
    login_audit_actions.LoginFailureReason.NO_SUBJECT,
    idp_audit_actions.IdentityLinkRefusal.NO_SUBJECT,
    login_audit_actions.StepUpFailureReason.PROVIDER_FAILURE,
)


def _proven_actor(oauth_state: oauth_state_schema.OAuthStateBase) -> AbstractContextManager[None]:
    """Return the audit context for rows about a link or step-up whose browser the callback has proven.

    Args:
        oauth_state: The claimed state, whose user started the flow.

    Returns:
        A context that names the state's user as the actor, or one that changes nothing when it names none.
    """
    if oauth_state.user_id is None:
        return nullcontext()
    return login_audit_integration.acting_as_user(oauth_state.user_id)


def _record_step_up_refusal(
    oauth_state: oauth_state_schema.OAuthStateBase,
    outcome: jasil_audit.Outcome,
    reason: login_audit_actions.StepUpFailureReason,
    *,
    browser_proven: bool = True,
) -> None:
    """Audit a refused identity-provider step-up, on its own transaction because the callback redirects.

    Args:
        oauth_state: The step-up state, whose user is the target.
        outcome: ``FAILURE`` for a provider, freshness or state failure, ``DENIED`` for a refusal by policy.
        reason: Why the step-up was refused.
        browser_proven: Whether the callback came from the browser that started the step-up. When it did not,
            the user is only the target: they are the victim, not the actor.
    """
    with _proven_actor(oauth_state) if browser_proven else nullcontext():
        jasil_audit.record_detached(
            login_audit_actions.STEP_UP_VERIFY,
            outcome=outcome,
            **login_audit_integration.user_target(oauth_state.user_id),
            details=login_audit_actions.StepUpDetails(
                method=login_audit_actions.StepUpMethod.IDENTITY_PROVIDER, reason=reason
            ),
        )


def _is_account_flow(oauth_state: oauth_state_schema.OAuthStateRead) -> bool:
    """Tell whether a state belongs to a link or step-up of a known user; one that names no user is a sign-in."""
    return oauth_state.purpose != oauth_state_constants.OAuthStatePurpose.LOGIN and oauth_state.user_id is not None


def _record_state_refusal(idp_id: uuid.UUID, oauth_state: oauth_state_schema.OAuthStateRead | None) -> None:
    """Audit a callback whose OAuth state was refused, as the flow the state belongs to.

    A state nobody can find could have started a sign-in, so it is recorded as one. The row is anonymous: the
    refusal does not prove the callback comes from the browser that started the flow.

    Args:
        idp_id: The provider the callback came to.
        oauth_state: The state the callback named, or None when none was found.
    """
    if oauth_state is None or not _is_account_flow(oauth_state):
        _record_login_refusal(jasil_audit.Outcome.FAILURE, login_audit_actions.LoginFailureReason.INVALID_STATE)
    elif oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LINK and oauth_state.user_id is not None:
        user_provisioning_service.record_identity_link_refused(
            oauth_state.user_id,
            idp_id,
            idp_audit_actions.IdentityLinkRefusal.INVALID_STATE,
            jasil_audit.Outcome.FAILURE,
        )
    else:
        _record_step_up_refusal(
            oauth_state,
            jasil_audit.Outcome.FAILURE,
            login_audit_actions.StepUpFailureReason.INVALID_STATE,
            browser_proven=False,
        )


def _record_browser_mismatch(idp_id: uuid.UUID, oauth_state: oauth_state_schema.OAuthStateRead) -> None:
    """Audit a callback that came from a browser other than the one that started the flow.

    A login row is anonymous. A link or step-up row names the user only as the target: that browser is not
    theirs, so they are not named as the actor.

    Args:
        idp_id: The provider the callback came to.
        oauth_state: The login, link or step-up state.
    """
    if oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LOGIN:
        _record_login_refusal(jasil_audit.Outcome.DENIED, login_audit_actions.LoginFailureReason.BROWSER_MISMATCH)
        return
    if oauth_state.user_id is None:
        return
    if oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LINK:
        user_provisioning_service.record_identity_link_refused(
            oauth_state.user_id, idp_id, idp_audit_actions.IdentityLinkRefusal.BROWSER_MISMATCH
        )
    else:
        _record_step_up_refusal(
            oauth_state,
            jasil_audit.Outcome.DENIED,
            login_audit_actions.StepUpFailureReason.BROWSER_MISMATCH,
            browser_proven=False,
        )


def _record_provider_refusal(
    idp_id: uuid.UUID, oauth_state: oauth_state_schema.OAuthStateRead, failure: _ProviderFailure
) -> None:
    """Audit a callback the provider's answer made fail, as the flow the state belongs to.

    The state was claimed in the browser that started the flow, so a link or step-up row names its user as the
    actor.

    Args:
        idp_id: The provider that failed.
        oauth_state: The claimed state.
        failure: The provider failure.
    """
    if not _is_account_flow(oauth_state):
        _record_login_refusal(jasil_audit.Outcome.FAILURE, failure.login)
    elif oauth_state.purpose == oauth_state_constants.OAuthStatePurpose.LINK and oauth_state.user_id is not None:
        with _proven_actor(oauth_state):
            user_provisioning_service.record_identity_link_refused(
                oauth_state.user_id, idp_id, failure.link, jasil_audit.Outcome.FAILURE
            )
    else:
        _record_step_up_refusal(oauth_state, jasil_audit.Outcome.FAILURE, failure.step_up)


class _StaleSignInError(Exception):
    """The provider's ID token does not prove a sign-in recent enough for a step-up."""


def _require_fresh_sign_in(claims: dict[str, Any], oauth_state: oauth_state_schema.OAuthStateBase) -> None:
    """Require the ID token's ``auth_time`` to fall after the step-up started.

    A provider that reused its own session instead of signing the user in again reports the earlier sign-in, so
    this check, not the ``prompt=login`` the request asked for, is what makes the step-up fresh. The start is
    derived from the state's expiry, which this server set, so the database clock plays no part.

    Args:
        claims: The verified ID-token claims.
        oauth_state: The claimed step-up state.

    Raises:
        _StaleSignInError: If ``auth_time`` is missing, malformed, before the step-up started or in the future,
            each beyond the step-up's tolerance.
    """
    auth_time = claims.get("auth_time")
    if isinstance(auth_time, bool) or not isinstance(auth_time, int | float):
        raise _StaleSignInError("no auth_time claim")
    expires_at = core_timezone.to_utc_aware(oauth_state.expires_at)
    started = expires_at - timedelta(seconds=oauth_state_constants.STATE_TTL_SECONDS)
    tolerance = idp_constants.STEP_UP_MAX_AGE_SECONDS
    if auth_time < started.timestamp() - tolerance:
        raise _StaleSignInError("sign-in predates the step-up")
    if auth_time > datetime.now(UTC).timestamp() + tolerance:
        raise _StaleSignInError("sign-in is in the future")


def _is_bound_browser(browser_binding: str | None, binding_hash: str | None) -> bool:
    """Tell whether a callback comes from the browser that started the login, link or step-up.

    Args:
        browser_binding: The browser's binding cookie, if it sent one.
        binding_hash: The digest the flow's OAuth state stored, if any.

    Returns:
        True when both are present and the cookie hashes to the stored digest.
    """
    if not browser_binding or not binding_hash:
        return False
    return hmac.compare_digest(core_hashing.sha256_hex(browser_binding), binding_hash)
