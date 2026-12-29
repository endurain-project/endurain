"""Utility helpers for identity providers."""

from typing import TypeGuard
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import core.exceptions as core_exceptions
import core.redirect_schemes as core_redirect_schemes
import modules.auth.computation as auth_computation
import modules.auth.identity_providers.constants as idp_constants
import modules.auth.identity_providers.contracts as identity_provider_contracts


def normalize_issuer_url(issuer_url: str) -> str:
    """Return an issuer URL without its trailing slashes, the form in which two issuers are compared.

    Equals the SQL ``rtrim(issuer_url, '/')`` behind the unique index on the issuer.

    Args:
        issuer_url: An issuer URL.

    Returns:
        The URL with every trailing slash removed.
    """
    return issuer_url.rstrip("/")


def oidc_requirements_problem(provider_type: str, issuer_url: str | None, scopes: str | None) -> str | None:
    """Return what keeps a provider from signing users in as OpenID Connect, or ``None`` when nothing does.

    An ``oidc`` provider verifies the ID token against its issuer, so it needs the issuer URL and the ``openid``
    scope. Any other provider type has no such requirement.

    Args:
        provider_type: The provider's protocol.
        issuer_url: The issuer URL; blank counts as missing.
        scopes: The space-separated scopes.

    Returns:
        A message naming the field that is wrong, or ``None``.
    """
    if provider_type != idp_constants.ProviderType.OIDC:
        return None
    if not issuer_url or not issuer_url.strip():
        return "issuer_url: an OIDC provider needs an issuer URL"
    if "openid" not in (scopes or "").split():
        return "scopes: an OIDC provider needs the openid scope"
    return None


def requires_id_token(idp: identity_provider_contracts.IdentityProviderState) -> bool:
    """Return whether a sign-in through a provider must carry a verified ID token, and so its nonce.

    An OpenID Connect provider always issues one, and so does an OAuth 2.0 provider asked for the ``openid`` scope.
    A provider with no scopes configured is asked for the default ones, which include ``openid``.

    Args:
        idp: The provider.

    Returns:
        Whether the ID token is mandatory.
    """
    if idp.provider_type == idp_constants.ProviderType.OIDC:
        return True
    return "openid" in (idp.scopes or idp_constants.DEFAULT_SCOPES).split()


def normalise_subject(value: object) -> str | None:
    """Return a provider's subject as the string the links store, or None when it names no usable subject.

    A provider such as GitHub identifies an account by an integer ``id``; its decimal string is the subject. A
    string that is empty or only whitespace, a boolean and any other type name no subject.

    Args:
        value: The ``sub`` or ``id`` value the provider sent.

    Returns:
        The subject string, or None.
    """
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def validate_redirect_url(redirect: str | None, allowed_uris: set[str]) -> str | None:
    """Validate the redirect URL to prevent open redirect vulnerabilities.

    Allows only relative paths (starting with '/') and addresses that equal one of ALLOWED_REDIRECT_URIS (the scheme
    in any letter case, the rest exactly, query and fragment included): custom-scheme deep links and claimed-https
    addresses (Android App Links, iOS Universal Links). An empty set allows none, so an unlisted ``https`` URL is
    rejected like any other external address. HTTP is always rejected, in any letter case, and so are the unsafe
    schemes in ``UNSAFE_REDIRECT_SCHEMES``, even when they are listed in ``allowed_uris``.

    Args:
        redirect: The redirect URL string to validate, or None.
        allowed_uris: Exact addresses a native app may use as a redirect.

    Returns:
        The redirect to use and store, without the spaces around it; ``None`` for a blank one.

    Raises:
        InvalidInputError: If the redirect URL is invalid, carries a scheme but is not an allowed address, is an
            HTTP URL, or contains control characters or path traversal sequences.
    """
    if not redirect or not redirect.strip():
        return None

    # Checked before stripping, which would drop some of them: a browser's URL parser drops tab, CR and LF anywhere in
    # a URL, so "/<tab>/host" would be read as the protocol-relative "//host".
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in redirect):
        raise core_exceptions.InvalidInputError("Redirect contains control characters.")

    value = redirect.strip()

    # The scheme runs up to the first ":" (RFC 3986), so "app:/callback" has a scheme like "app://callback".
    scheme = core_redirect_schemes.uri_scheme(value)

    if scheme == "http":
        raise core_exceptions.InvalidInputError(
            "External HTTP redirects are not allowed. Use a relative path or a configured redirect address."
        )

    # A scheme-bearing redirect is a native-app address (e.g., gadgetbridge://callback or an https App Link)
    if scheme is not None:
        if scheme in core_redirect_schemes.UNSAFE_REDIRECT_SCHEMES:
            raise core_exceptions.InvalidInputError(f"Redirect scheme '{scheme}' is not allowed.")
        if core_redirect_schemes.normalise_redirect_uri(value) not in allowed_uris:
            raise core_exceptions.InvalidInputError(
                "Redirect address is not allowed. Configure ALLOWED_REDIRECT_URIS to permit it."
            )
        # The address is listed — no further checks needed
        return value

    # Relative paths must start with '/'
    if not value.startswith("/"):
        raise core_exceptions.InvalidInputError(
            "Redirect must be a relative path starting with '/' or a configured redirect address."
        )

    # Reject path traversal sequences
    if ".." in value or "\\" in value or value.startswith("//"):
        raise core_exceptions.InvalidInputError("Redirect path contains disallowed sequences.")
    return value


def is_native_redirect(redirect: str | None) -> TypeGuard[str]:
    """Return ``True`` when a validated redirect is an address a native app receives.

    This preserves mobile intent across the browser-based OAuth round trip. The browser leg cannot carry
    ``X-Client-Type``, so the validated redirect target is the only signal. It reads a redirect that
    ``validate_redirect_url`` already accepted, where any redirect with a scheme is a listed custom-scheme or
    claimed-https address; a relative path is not native.

    Args:
        redirect: The validated redirect, or None.

    Returns:
        Whether the redirect carries a scheme that is not an unsafe one.
    """
    if not redirect or not redirect.strip():
        return False

    scheme = core_redirect_schemes.uri_scheme(redirect.strip())
    return scheme is not None and scheme not in core_redirect_schemes.UNSAFE_REDIRECT_SCHEMES


def client_type_for_redirect(redirect: str | None) -> str:
    """Return the client type a flow's redirect stands for.

    Args:
        redirect: The validated redirect the flow returns to.

    Returns:
        ``"mobile"`` for a native-app redirect, ``"web"`` otherwise.
    """
    return "mobile" if is_native_redirect(redirect) else "web"


def validate_link_challenge(redirect: str | None, code_challenge: str | None) -> None:
    """Require a PKCE challenge of a link that returns to a native app, and refuse one on any other link.

    A native app's link completes in the app, which proves with the verifier that it started the link; a browser's
    link completes at the callback, in the browser the binding cookie names, and has no use for a challenge.

    Args:
        redirect: The validated redirect the link returns to.
        code_challenge: The S256 challenge the start request sent, if any.

    Raises:
        InvalidInputError: If a native-app link sent no challenge or a malformed one, or another link sent one.
    """
    if not is_native_redirect(redirect):
        if code_challenge is not None:
            raise core_exceptions.InvalidInputError("code_challenge is only accepted with a native-app redirect")
        return
    if code_challenge is None:
        raise core_exceptions.InvalidInputError("code_challenge is required to link from a native app")
    auth_computation.validate_pkce_challenge(code_challenge, "S256")


def append_query_params(url: str, params: dict[str, str]) -> str:
    """Append query parameters to a URL or relative path, preserving any existing query.

    Args:
        url: An absolute URL or a relative path.
        params: The parameters to add; an existing parameter of the same name is replaced.

    Returns:
        The URL with the parameters in its query.
    """
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def build_link_result_url(host: str, redirect_path: str | None, idp_name: str | None, *, success: bool) -> str:
    """Build the post-link redirect that carries the result to the originating client.

    Honors a caller-supplied return path captured at link initiation (validated there against open
    redirects): a relative path is resolved against the frontend host, while a native-app address
    (custom scheme or claimed https) is handed off directly to the native client. Falls back to the security
    settings path when no return path was provided.

    Args:
        host: The configured frontend host.
        redirect_path: The validated return path or native-app address, or None.
        idp_name: Provider display name (included on success).
        success: Whether the link succeeded.

    Returns:
        The absolute URL (or native-app address) to redirect the browser to.
    """
    params = {"idp_link": "success" if success else "error"}
    if success and idp_name is not None:
        params["idp_name"] = idp_name
    if redirect_path and is_native_redirect(redirect_path):
        return append_query_params(redirect_path, params)
    base = redirect_path or "/settings/security"
    return f"{host}{append_query_params(base, params)}"


def build_login_error_url(host: str, redirect_path: str | None, error: str) -> str:
    """Build the redirect that hands a failed sign-in back to the client that started it.

    A sign-in that started with a native-app address (validated when the sign-in started) returns to that address
    with the error in its query, as a failed link does; any other sign-in returns to the web login page.

    Args:
        host: The configured frontend host.
        redirect_path: The validated return path or native-app address the sign-in started with, or None.
        error: The ``error`` code the login page shows.

    Returns:
        The native-app address, or the absolute URL of the web login page, to redirect the browser to.
    """
    params = {"error": error}
    if redirect_path and is_native_redirect(redirect_path):
        return append_query_params(redirect_path, params)
    return f"{host}{append_query_params('/login', params)}"


def build_step_up_result_url(host: str, redirect_path: str | None, result: dict[str, str]) -> str:
    """Build the redirect that hands a step-up's outcome back to the page or native app that started it.

    A page gets the outcome in the fragment: a browser never sends it to a server, so a ticket stays out of access
    logs, proxies and ``Referer`` headers. A native app gets it in the query of its address, as it does the result
    of a sign-in or a link.

    Args:
        host: The configured frontend host.
        redirect_path: The validated return path or native-app address, or None.
        result: The outcome, ``step_up_ticket`` on success or ``step_up_error`` on failure.

    Returns:
        The absolute URL (or native-app address) to redirect the browser to.
    """
    if redirect_path and is_native_redirect(redirect_path):
        return append_query_params(redirect_path, result)
    parts = urlsplit(redirect_path or "/settings/security")
    return f"{host}{urlunsplit(('', '', parts.path, parts.query, urlencode(result)))}"


def build_redirect_uri(frontend_host: str, idp_slug: str) -> str:
    """Return the callback URL an identity provider redirects the browser to.

    Args:
        frontend_host: Public host the application is served from.
        idp_slug: Slug of the identity provider.

    Returns:
        The complete redirect URI for the provider.
    """
    return f"{frontend_host}/api/v1/public/idp/callback/{idp_slug}"
