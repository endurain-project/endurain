"""Outbound OpenID Connect calls to an identity provider."""

import hashlib
import json
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import httpx2
from authlib.integrations.httpx_client import OAuth2Client
from jasil.providers import StateBackendUnavailableError, StateProvider

import core.cryptography as core_cryptography
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.network as core_network
import modules.auth.identity_providers.contracts as identity_provider_contracts
import modules.auth.identity_providers.id_token_service as id_token_service

logger = core_logger.get_logger(__name__)


class UpstreamTimeoutError(core_exceptions.DomainError):
    """An identity provider did not answer before the request timed out."""

    status_code = 504
    code = "upstream-timeout"
    title = "Gateway Timeout"
    default_detail = "Identity provider request timed out"


def require_signing_keys(
    idp: identity_provider_contracts.IdentityProviderState, config: dict[str, Any]
) -> tuple[str, str]:
    """Return the JWKS URI and issuer of a provider's discovery document.

    Args:
        idp: The provider.
        config: The provider's discovery document, empty when discovery failed.

    Returns:
        The ``jwks_uri`` and the ``issuer``.

    Raises:
        UpstreamError: If the document publishes no issuer or no signing keys.
    """
    jwks_uri = config.get("jwks_uri")
    issuer = config.get("issuer")
    if not jwks_uri or not issuer:
        logger.warning(
            "IdP <name> publishes no issuer or signing keys; its tokens cannot be verified",
            extra=core_logger.context(name=idp.name),
        )
        raise core_exceptions.UpstreamError(f"Identity provider {idp.name} publishes no issuer or signing keys")
    return jwks_uri, issuer


def require_matching_response_issuer(
    idp: identity_provider_contracts.IdentityProviderState, config: dict[str, Any], iss: str | None
) -> None:
    """Require an authorization response to carry the provider's own issuer when it should (RFC 9207, section 2.4).

    An ``iss`` parameter must equal the discovered ``issuer`` exactly, and a provider whose discovery document sets
    ``authorization_response_iss_parameter_supported`` must send one. Both defend against a response from another
    authorization server (a mix-up attack). A document without an ``issuer`` leaves nothing to compare.

    Args:
        idp: The provider.
        config: The provider's discovery document, empty when there is none.
        iss: The ``iss`` parameter of the callback, if it carried one.

    Raises:
        UnauthenticatedError: If the parameter is required and missing, or differs from the issuer.
    """
    issuer = config.get("issuer")
    if iss is None and config.get("authorization_response_iss_parameter_supported") is True:
        logger.warning(
            "IdP <name> sent no iss parameter though it advertises one", extra=core_logger.context(name=idp.name)
        )
        raise core_exceptions.UnauthenticatedError("Authorization response names no issuer")
    if iss is not None and issuer is not None and iss != issuer:
        logger.warning("IdP <name> callback names another issuer", extra=core_logger.context(name=idp.name))
        raise core_exceptions.UnauthenticatedError("Authorization response names another issuer")


class OidcClientService:
    """Reach an identity provider's OIDC endpoints: discovery, signing keys, token endpoint and userinfo."""

    CACHE_TTL_SECONDS = 3600
    #: How long a provider's signing keys are downloaded afresh at most once: a token naming a key the cached set
    #: lacks forces a download, so without it a forged token, or a logout token posted to the unauthenticated
    #: back-channel route, would make this server fetch the provider's keys on every request.
    JWKS_REFRESH_COOLDOWN_SECONDS = 60

    def __init__(self, state: StateProvider, api_version: str) -> None:
        """Initialize the client with the shared state that caches discovery documents and signing keys."""
        self._state = state
        self._api_version = api_version

    @staticmethod
    def _discovery_key(idp_id: uuid.UUID) -> str:
        return f"endurain:idp:oidc-discovery:{idp_id}"

    @staticmethod
    def _jwks_key(jwks_uri: str) -> str:
        uri_hash = hashlib.sha256(jwks_uri.encode()).hexdigest()
        return f"endurain:idp:jwks:{uri_hash}"

    @staticmethod
    def _jwks_refresh_key(jwks_uri: str) -> str:
        uri_hash = hashlib.sha256(jwks_uri.encode()).hexdigest()
        return f"endurain:idp:jwks-refresh:{uri_hash}"

    def _claim_jwks_refresh(self, jwks_uri: str) -> bool:
        """Claim the right to download a provider's signing keys afresh, once per cooldown across all replicas.

        A state outage refuses the claim, so the cached set stays in use rather than every request downloading.
        """
        try:
            return self._state.set_if_absent(self._jwks_refresh_key(jwks_uri), b"1", self.JWKS_REFRESH_COOLDOWN_SECONDS)
        except StateBackendUnavailableError as err:
            logger.warning("JWKS refresh cooldown unavailable", exc_info=err)
            return False

    def _read_cache(self, key: str) -> dict[str, Any] | None:
        try:
            value = self._state.get(key)
        except StateBackendUnavailableError as err:
            logger.warning("OIDC cache read failed", exc_info=err)
            return None
        if value is None:
            return None
        try:
            return json.loads(value)
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as err:
            logger.warning("OIDC cache contained invalid JSON", exc_info=err)
            return None

    def _write_cache(self, key: str, value: dict[str, Any]) -> None:
        try:
            self._state.set(key, json.dumps(value).encode(), ttl_seconds=self.CACHE_TTL_SECONDS)
        except (StateBackendUnavailableError, TypeError, ValueError) as err:
            logger.warning("OIDC cache write failed", exc_info=err)

    def forget_discovery(self, idp_id: uuid.UUID) -> None:
        """Drop a provider's cached discovery document so the next use fetches it afresh.

        A state outage is logged and ignored: the cached document then expires with its TTL.

        Args:
            idp_id: The provider whose cached discovery document is dropped.
        """
        try:
            self._state.delete(self._discovery_key(idp_id))
        except StateBackendUnavailableError as err:
            logger.warning("OIDC cache delete failed", exc_info=err)

    @contextmanager
    def http_client(self) -> Generator[httpx2.Client]:
        """Open a short-lived HTTP client for one outbound request.

        It never follows a redirect: the SSRF guard checks only the URL the caller names, so a redirect
        would send the request, and any secret it carries, to a host the guard never saw. It dials only an
        address the guard checked (see :class:`core.network.PinnedAddressTransport`).
        """
        with httpx2.Client(
            transport=core_network.PinnedAddressTransport(purpose="oidc_client"),
            timeout=10.0,
            follow_redirects=False,
            headers={"User-Agent": f"Endurain/{self._api_version} (OIDC Client)", "Accept": "application/json"},
        ) as client:
            yield client

    def fetch_jwks(self, jwks_uri: str, *, refresh: bool = False) -> dict[str, Any]:
        """Fetches the JSON Web Key Set (JWKS) from the identity provider.

        This method retrieves the public keys used to verify JWT signatures from the IdP's
        JWKS endpoint. Results are cached for 1 hour to minimize network requests and
        improve performance.

        The JWKS contains one or more public keys in JWK format. Each key has a 'kid'
        (key ID) that matches the 'kid' in JWT headers, allowing us to find the correct
        key for signature verification.

        Args:
            jwks_uri: The JWKS endpoint URL from OIDC discovery (e.g., https://idp.example.com/jwks)
            refresh: Skip the cached key set, fetch a fresh one and cache that instead; used when a token names
                a key the cached set lacks, as after the provider rotated its keys. The set is fetched afresh at
                most once per ``JWKS_REFRESH_COOLDOWN_SECONDS`` for a JWKS URI; a refresh within it returns the
                cached set.

        Returns:
            A dictionary containing the JWKS response with 'keys' array

        Raises:
            domain error: If the JWKS cannot be fetched (network errors, timeouts, invalid JSON)

        Example JWKS response:
        {
            "keys": [
                {
                    "kid": "key-id-1",
                    "kty": "RSA",
                    "use": "sig",
                    "n": "...",  # RSA modulus
                    "e": "..."   # RSA exponent
                }
            ]
        }
        """
        if not refresh or not self._claim_jwks_refresh(jwks_uri):
            cached = self._read_cache(self._jwks_key(jwks_uri))
            if cached is not None:
                logger.debug("Using cached JWKS")
                return cached

        # Fetch JWKS from IdP
        try:
            # SSRF guard: refuse to dial private/internal
            # IPs even though jwks_uri originates from
            # admin configuration. A misconfigured IdP
            # entry pointing at 127.0.0.1 or the cloud
            # metadata service would otherwise let an
            # attacker pivot via signed token replay.
            # Self-hosted IdPs on private networks can
            # be opted in via SSRF_ALLOWED_HOSTS.
            core_network.reject_private_url(jwks_uri, purpose="oidc_jwks", require_tls=True)
            logger.debug("Fetching JWKS from <jwks_uri>", extra=core_logger.context(jwks_uri=jwks_uri))
            with self.http_client() as client:
                response = client.get(jwks_uri)
            response.raise_for_status()

            jwks = response.json()

            # Validate JWKS structure
            if not isinstance(jwks, dict) or "keys" not in jwks:
                logger.debug(
                    "Invalid JWKS format from <jwks_uri>: missing 'keys' array",
                    extra=core_logger.context(jwks_uri=jwks_uri),
                )
                raise core_exceptions.UpstreamError("Identity provider returned invalid JWKS format")

            self._write_cache(self._jwks_key(jwks_uri), jwks)

            logger.debug(
                "Successfully fetched and cached JWKS from <jwks_uri> (<value_2> keys)",
                extra=core_logger.context(jwks_uri=jwks_uri, value_2=len(jwks.get("keys", []))),
            )

            return jwks

        except httpx2.TimeoutException as err:
            logger.debug(
                "Timeout fetching JWKS from <jwks_uri>: <err>",
                exc_info=err,
                extra=core_logger.context(jwks_uri=jwks_uri, err=err),
            )
            raise UpstreamTimeoutError("Timeout retrieving signing keys from identity provider") from err
        except httpx2.HTTPStatusError as err:
            logger.debug(
                "HTTP error fetching JWKS from <jwks_uri>: <status_code>",
                exc_info=err,
                extra=core_logger.context(jwks_uri=jwks_uri, status_code=err.response.status_code),
            )
            raise core_exceptions.UpstreamError(
                f"Identity provider JWKS endpoint returned error: {err.response.status_code}"
            ) from err
        except json.JSONDecodeError as err:
            logger.debug(
                "Invalid JSON in JWKS response from <jwks_uri>: <err>",
                exc_info=err,
                extra=core_logger.context(jwks_uri=jwks_uri, err=err),
            )
            raise core_exceptions.UpstreamError("Identity provider returned invalid JWKS JSON") from err
        except core_exceptions.DomainError:
            raise
        except Exception as err:
            logger.debug(
                "Unexpected error fetching JWKS from <jwks_uri>: <err>",
                exc_info=err,
                extra=core_logger.context(jwks_uri=jwks_uri, err=err),
            )
            raise core_exceptions.ProcessingError("Failed to retrieve signing keys from identity provider") from err

    @staticmethod
    def _issuer_matches(
        idp: identity_provider_contracts.IdentityProviderState, issuer_url: str, config: object
    ) -> bool:
        """Check that a discovery document names the issuer the provider is configured with.

        The comparison is exact, as OIDC Discovery 1.0 section 4.3 requires.

        Args:
            idp: The provider the document was fetched for.
            issuer_url: The issuer URL the provider is configured with.
            config: The discovery document.

        Returns:
            True when the document's ``issuer`` equals the configured issuer URL.
        """
        issuer = config.get("issuer") if isinstance(config, dict) else None
        if isinstance(issuer, str) and issuer == issuer_url:
            return True
        logger.warning(
            "OIDC discovery document for <name> names issuer <issuer>, expected <expected>",
            extra=core_logger.context(name=idp.name, issuer=issuer, expected=issuer_url),
        )
        return False

    def get_oidc_configuration(self, idp: identity_provider_contracts.IdentityProviderState) -> dict[str, Any] | None:
        """Retrieves the OpenID Connect (OIDC) discovery configuration for a given identity provider.

        This method attempts to fetch the OIDC configuration from the provider's well-known discovery endpoint.
        It uses an in-memory cache to avoid redundant network requests and respects a cache TTL (time-to-live).
        If the configuration is cached and not expired, it is returned directly from the cache.
        Otherwise, it fetches the configuration over HTTP, caches it, and returns the result.
        A document whose ``issuer`` is not the configured issuer URL (OIDC Discovery 1.0, section 4.3) is
        never returned or cached, whether it was just fetched or found in the cache.

        Args:
            idp (identity_provider_contracts.IdentityProviderState): The identity provider instance containing the
                issuer URL and unique ID.

        Returns:
            dict[str, Any] | None: The OIDC discovery configuration as a dictionary if successful, or None if
            the issuer URL is not provided, invalid or refused by the SSRF guard, the provider cannot be reached
            or answers with an error or a body that is not JSON, or the document names a different issuer. Each
            of those failures is logged.
        """
        issuer_url = idp.issuer_url
        if not issuer_url:
            return None

        # Check cache
        cached = self._read_cache(self._discovery_key(idp.id))
        if cached is not None:
            return cached if self._issuer_matches(idp, issuer_url, cached) else None

        # Construct the discovery URL
        discovery_url = f"{issuer_url.rstrip('/')}/.well-known/openid-configuration"

        try:
            # SSRF guard for the admin-supplied issuer
            # URL: see jwks_uri rationale above.
            core_network.reject_private_url(discovery_url, purpose="oidc_discovery", require_tls=True)
            # Fetch the configuration
            with self.http_client() as client:
                response = client.get(discovery_url)

            response.raise_for_status()
            config = response.json()

            if not self._issuer_matches(idp, issuer_url, config):
                return None

            self._write_cache(self._discovery_key(idp.id), config)

            return config
        except httpx2.HTTPStatusError as err:
            logger.warning(
                "HTTP error fetching OIDC discovery for <name>: <status_code>",
                extra=core_logger.context(name=idp.name, status_code=err.response.status_code),
            )
            return None
        except httpx2.ConnectError as err:
            logger.warning(
                "Connection error fetching OIDC discovery for <name>. URL: <discovery_url>. Error: <err>. "
                "Check if the service is reachable and not using 'localhost' in Docker.",
                extra=core_logger.context(name=idp.name, discovery_url=discovery_url, err=err),
            )
            return None
        except httpx2.RequestError as err:
            logger.warning(
                "Request error fetching OIDC discovery for <name>. URL: <discovery_url>. Error: <err>",
                extra=core_logger.context(name=idp.name, discovery_url=discovery_url, err=err),
            )
            return None
        except core_exceptions.InvalidInputError as err:
            # The SSRF guard refused the URL. Log with an actionable hint for the operator so they
            # know about the SSRF_ALLOWED_HOSTS escape hatch for self-hosted IdPs.
            logger.warning(
                "OIDC discovery for <name> was rejected: <detail>. URL: <discovery_url>. "
                "If this is a self-hosted IdP on a private network, add its host or CIDR to SSRF_ALLOWED_HOSTS.",
                extra=core_logger.context(name=idp.name, detail=err.detail, discovery_url=discovery_url),
            )
            return None
        except (ValueError, httpx2.InvalidURL) as err:
            # A non-JSON body, or an issuer URL httpx cannot send to
            logger.warning(
                "OIDC discovery document for <name> unreadable or issuer URL invalid",
                exc_info=err,
                extra=core_logger.context(name=idp.name),
            )
            return None

    def decrypt_client_id(self, idp: identity_provider_contracts.IdentityProviderState) -> str:
        """Decrypts the client ID of the given identity provider.

        Attempts to decrypt the `client_id` attribute of the provided `IdentityProvider` instance
        using Fernet symmetric encryption. If decryption fails or returns an empty value, logs the error
        and raises an HTTP 500 exception indicating a configuration error.

        Args:
            idp (identity_provider_contracts.IdentityProviderState): The identity provider instance containing the
                encrypted client ID.

        Returns:
            str: The decrypted client ID.

        Raises:
            domain error: If decryption fails or returns an empty value, an HTTP 500 error is raised.
        """
        try:
            client_id = core_cryptography.decrypt_token_fernet(idp.client_id)
            if not client_id:
                raise ValueError("Decryption returned empty value")
            return client_id
        except Exception as err:
            logger.debug(
                "Failed to decrypt client ID for IdP <name>: <err>",
                exc_info=err,
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise core_exceptions.ProcessingError(
                f"Identity provider {idp.name} configuration error. Please contact administrator."
            ) from err

    def decrypt_client_secret(self, idp: identity_provider_contracts.IdentityProviderState) -> str:
        """Decrypt the IdP client secret using Fernet encryption.

        This helper method centralizes client secret decryption logic to avoid code duplication
        and ensure consistent error handling across all OAuth flows.

        Args:
            idp (identity_provider_contracts.IdentityProviderState): The identity provider with encrypted client secret.

        Returns:
            str: The decrypted client secret.

        Raises:
            domain error: If decryption fails or returns empty value (500 Internal Server Error).

        Security Note:
            - Decrypted secret only exists in function scope (not logged)
            - Raises domain error to prevent OAuth flows with invalid credentials
        """
        try:
            client_secret = core_cryptography.decrypt_token_fernet(idp.client_secret)
            if not client_secret:
                raise ValueError("Decryption returned empty value")
            return client_secret
        except Exception as err:
            logger.debug(
                "Failed to decrypt client secret for IdP <name>: <err>",
                exc_info=err,
                extra=core_logger.context(name=idp.name, err=err),
            )
            raise core_exceptions.ProcessingError(
                f"Identity provider {idp.name} configuration error. Please contact administrator."
            ) from err

    def resolve_token_endpoint(self, idp: identity_provider_contracts.IdentityProviderState) -> str:
        """Resolve the token endpoint URL for an IdP, using OIDC discovery if needed.

        This helper method centralizes token endpoint resolution logic, trying manual
        configuration first and falling back to OIDC discovery if available.

        Args:
            idp (identity_provider_contracts.IdentityProviderState): The identity provider configuration.

        Returns:
            str: The token endpoint URL.

        Raises:
            domain error: If token endpoint cannot be resolved (500 Internal Server Error).

        Note:
            - Manual configuration (idp.token_endpoint) takes precedence
            - Falls back to OIDC discovery (/.well-known/openid-configuration)
            - Discovery failures are logged but don't block if manual endpoint exists
        """
        token_endpoint = idp.token_endpoint

        # Try OIDC discovery if token endpoint not manually configured
        if not token_endpoint and idp.issuer_url:
            # Discovery logs its own failure and returns None; the endpoint is then refused below
            config = self.get_oidc_configuration(idp)
            if config:
                token_endpoint = config.get("token_endpoint")

        if not token_endpoint:
            raise core_exceptions.UpstreamError(
                f"Identity provider {idp.name} token endpoint could "
                "not be resolved. Verify the issuer URL is reachable; "
                "if it is on a private network, add its host or CIDR "
                "to SSRF_ALLOWED_HOSTS."
            )

        # SSRF guard: the token endpoint can come from admin config or from
        # the discovery document (whose contents are not otherwise
        # re-validated), so a trusted issuer could still advertise an
        # internal target. Refuse private/internal addresses unless
        # explicitly opted in via SSRF_ALLOWED_HOSTS.
        core_network.reject_private_url(token_endpoint, purpose="oidc_token", require_tls=True)

        return token_endpoint

    def resolve_revocation_endpoint(self, idp: identity_provider_contracts.IdentityProviderState) -> str | None:
        """Resolve the RFC 7009 revocation endpoint a provider advertises in its discovery document.

        Args:
            idp: The identity provider configuration.

        Returns:
            The revocation endpoint URL, or None when the provider has no issuer URL or its discovery document
            names no revocation endpoint.

        Raises:
            UpstreamError: If the discovery document cannot be retrieved, so the provider may still have one.
            InvalidInputError: If the SSRF guard refuses the advertised endpoint.
        """
        if not idp.issuer_url:
            return None
        config = self.get_oidc_configuration(idp)
        if config is None:
            raise core_exceptions.UpstreamError(f"Identity provider {idp.name} discovery document is unavailable")
        revocation_endpoint = config.get("revocation_endpoint")
        if not isinstance(revocation_endpoint, str) or not revocation_endpoint:
            return None
        core_network.reject_private_url(revocation_endpoint, purpose="oidc_revocation", require_tls=True)
        return revocation_endpoint

    def resolve_end_session_endpoint(self, idp: identity_provider_contracts.IdentityProviderState) -> str | None:
        """Resolve the RP-initiated logout endpoint a provider advertises in its discovery document.

        Args:
            idp: The identity provider configuration.

        Returns:
            The end-session endpoint URL, or None when the provider has no issuer URL or its discovery document
            names no end-session endpoint.

        Raises:
            UpstreamError: If the discovery document cannot be retrieved, so the provider may still have one.
            InvalidInputError: If the SSRF guard refuses the advertised endpoint.
        """
        if not idp.issuer_url:
            return None
        config = self.get_oidc_configuration(idp)
        if config is None:
            raise core_exceptions.UpstreamError(f"Identity provider {idp.name} discovery document is unavailable")
        end_session_endpoint = config.get("end_session_endpoint")
        if not isinstance(end_session_endpoint, str) or not end_session_endpoint:
            return None
        core_network.reject_private_url(end_session_endpoint, purpose="oidc_end_session", require_tls=True)
        return end_session_endpoint

    def create_oauth_client(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str | None = None,
    ) -> OAuth2Client:
        """Create an OAuth2 client for communicating with IdP token endpoints.

        This helper method centralizes OAuth client creation to ensure consistent
        configuration across all OAuth flows.

        Args:
            client_id (str): The OAuth2 client ID.
            client_secret (str): The OAuth2 client secret (decrypted).
            redirect_uri (str | None): The redirect URI (required for authorization code flow).

        Returns:
            OAuth2Client: Configured OAuth2 client instance.

        Note:
            - For authorization code flow: provide redirect_uri
            - For refresh token flow: redirect_uri can be None
        """
        return OAuth2Client(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            transport=core_network.PinnedAddressTransport(purpose="oidc_client"),
            timeout=10.0,
            # Like http_client: the token and userinfo calls carry the client secret and the code.
            follow_redirects=False,
            code_challenge_method="S256",
            headers={"User-Agent": f"Endurain/{self._api_version} (OIDC Client)", "Accept": "application/json"},
        )

    def get_userinfo(
        self,
        token_response: dict[str, Any],
        userinfo_endpoint: str | None,
        client: OAuth2Client,
        jwks_uri: str | None,
        expected_issuer: str | None,
        expected_audience: str,
        expected_nonce: str | None = None,
        *,
        require_id_token: bool,
    ) -> dict[str, Any]:
        """Return the identity claims of a signed-in user.

        With ``require_id_token`` the token response must carry an ID token that verifies against the provider's
        signing keys (issuer, audience, expiry and nonce); its claims are the identity and the userinfo endpoint
        only supplements profile fields. Without it (providers that issue no ID token) the userinfo endpoint claims
        are used, and an ID token is verified and merged only when one is present and verifiable. Whenever an
        ID token and userinfo claims are merged, their ``sub`` must match and the ID token claims take precedence,
        except that ``email_verified`` always comes from the source of the ``email`` it describes. A ``sid`` comes
        only from the verified ID token: the userinfo endpoint's is dropped.

        Args:
            token_response: The OAuth2 token response containing the access token and, for OIDC, the ID token.
            userinfo_endpoint: The endpoint URL to fetch user information, if available.
            client: The OAuth2 client used to call the userinfo endpoint.
            jwks_uri: The JWKS endpoint URL for verifying ID token signatures.
            expected_issuer: Expected ``iss`` claim value from OIDC discovery.
            expected_audience: Expected ``aud`` claim value (the client id).
            expected_nonce: Nonce stored with the authorization request.
            require_id_token: Whether a verified ID token is mandatory.

        Returns:
            The identity claims.

        Raises:
            UpstreamError: If ``require_id_token`` is set and the issuer, the signing keys or the ID token is missing.
            UnauthenticatedError: If the ID token does not verify, or its ``sub`` differs from the userinfo ``sub``.
            ProcessingError: If no user information can be retrieved.
        """
        if require_id_token:
            if not jwks_uri or not expected_issuer:
                logger.warning("ID token cannot be verified: missing JWKS URI or issuer")
                raise core_exceptions.UpstreamError("Identity provider publishes no issuer or signing keys")
            if not isinstance(token_response.get("id_token"), str):
                logger.warning("Identity provider returned no ID token")
                raise core_exceptions.UpstreamError("Identity provider returned no ID token")

        # Try to get from userinfo endpoint first
        userinfo_claims = None
        if userinfo_endpoint:
            # SSRF guard: the userinfo endpoint can come from admin config or
            # from the discovery document (whose contents are not otherwise
            # re-validated). Because this request carries the OAuth access
            # token in an Authorization header, an internal target could also
            # exfiltrate that token. Refuse private/internal addresses unless
            # explicitly opted in via SSRF_ALLOWED_HOSTS. Raised outside the
            # try/except below so the guard's 4xx is not swallowed as a
            # userinfo fetch failure.
            core_network.reject_private_url(userinfo_endpoint, purpose="oidc_userinfo", require_tls=True)
            try:
                # The Bearer header is set here, so authlib's own token handling is withheld: it would refuse
                # an access token expiring within its leeway before sending the request.
                access_token = token_response.get("access_token")
                if access_token:
                    response = client.request(
                        "GET",
                        userinfo_endpoint,
                        headers={"Authorization": f"Bearer {access_token}"},
                        withhold_token=True,
                    )
                    response.raise_for_status()
                    userinfo_claims = response.json()
                    # ``sid`` is an ID token claim (OIDC Back-Channel Logout 1.0, section 2.1), so only a verified
                    # ID token may name the provider session a back-channel logout ends.
                    userinfo_claims.pop("sid", None)
                    logger.debug("Successfully retrieved userinfo from endpoint")
                else:
                    logger.warning("No access token available for userinfo request")
            except httpx2.TimeoutException as err:
                logger.warning(
                    "Timeout fetching userinfo from endpoint: <err>", exc_info=err, extra=core_logger.context(err=err)
                )
            except httpx2.HTTPStatusError as err:
                logger.warning(
                    "HTTP error <status_code> fetching userinfo",
                    exc_info=err,
                    extra=core_logger.context(status_code=err.response.status_code),
                )
            except httpx2.RequestError as err:
                logger.warning(
                    "Network error fetching userinfo: <err>", exc_info=err, extra=core_logger.context(err=err)
                )
            except (ValueError, httpx2.InvalidURL) as err:
                # A non-JSON body, or an endpoint URL httpx cannot send to
                logger.warning(
                    "Userinfo answer unreadable or endpoint URL invalid: <err>",
                    exc_info=err,
                    extra=core_logger.context(err=err),
                )

        # Verify ID token if present (always do this for security, even if userinfo endpoint succeeded)
        id_token = token_response.get("id_token")
        if id_token and jwks_uri and expected_issuer:
            try:
                # SECURITY: Verify ID token signature using JWKS
                # This replaces the insecure manual base64 decode
                id_token_claims = id_token_service.verify_id_token(
                    self.fetch_jwks,
                    id_token=id_token,
                    jwks_uri=jwks_uri,
                    expected_issuer=expected_issuer,
                    expected_audience=expected_audience,
                    expected_nonce=expected_nonce,
                    access_token=token_response.get("access_token"),
                )

                logger.debug(
                    "Successfully verified ID token for sub=<value_1>",
                    extra=core_logger.context(value_1=id_token_claims.get("sub")),
                )

                # If we got userinfo from endpoint, merge with ID token claims
                # ID token claims take precedence for standard claims (sub, iss, aud)
                if userinfo_claims:
                    # OIDC Core 5.3.2: userinfo is only valid for the subject of the ID token.
                    if userinfo_claims.get("sub") != id_token_claims.get("sub"):
                        logger.warning("Userinfo subject does not match the ID token subject")
                        raise core_exceptions.UnauthenticatedError("Userinfo subject does not match the ID token")
                    merged_claims = _merge_claims(userinfo_claims, id_token_claims)
                    logger.debug("Merged userinfo endpoint data with verified ID token claims")
                    return merged_claims
                else:
                    # Only ID token available, return verified claims
                    return id_token_claims

            except core_exceptions.DomainError:
                # Re-raise verification errors (signature failed, expired, etc.)
                # These are security-critical and should not be ignored
                raise
            except Exception as err:
                logger.debug(
                    "Unexpected error verifying ID token: <err>", exc_info=err, extra=core_logger.context(err=err)
                )
                raise core_exceptions.ProcessingError("Failed to verify ID token") from err

        # Providers without an ID token are identified by the userinfo claims alone
        if userinfo_claims:
            return userinfo_claims

        # If ID token exists but we're missing JWKS/issuer info, log warning
        if id_token and (not jwks_uri or not expected_issuer):
            logger.warning(
                "ID token present but cannot verify: missing JWKS URI or issuer. "
                "Configure issuer_url for OIDC discovery."
            )

        # If we get here, we couldn't retrieve or verify any user information
        logger.debug("Failed to retrieve user information from userinfo endpoint or ID token")
        raise core_exceptions.ProcessingError(
            "Unable to retrieve user information from identity provider. Please contact administrator."
        )


def _merge_claims(userinfo_claims: dict[str, Any], id_token_claims: dict[str, Any]) -> dict[str, Any]:
    """Merge userinfo claims under verified ID token claims, keeping the email and its verification together.

    ``email_verified`` describes the ``email`` beside it (OIDC Core section 5.1), so it is taken from the source
    whose ``email`` the merge keeps. An ID token that sends the address but no assertion takes the userinfo assertion
    only when userinfo sends the same address. Otherwise the claim is left out.

    Args:
        userinfo_claims: Claims from the userinfo endpoint, for the ID token's subject.
        id_token_claims: Claims of the verified ID token.

    Returns:
        The merged claims.
    """
    merged = {**userinfo_claims, **id_token_claims}
    email_source = id_token_claims if "email" in id_token_claims else userinfo_claims
    if "email_verified" not in email_source and userinfo_claims.get("email") == id_token_claims.get("email"):
        email_source = userinfo_claims
    merged.pop("email_verified", None)
    if "email_verified" in email_source:
        merged["email_verified"] = email_source["email_verified"]
    return merged
