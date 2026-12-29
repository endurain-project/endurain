"""The app ids other auth packages record. An id is what a client claims, never a proof of which app it is."""

import re
from urllib.parse import urlsplit

import core.exceptions as core_exceptions
import core.redirect_schemes as core_redirect_schemes
import modules.auth.client_apps.constants as client_apps_constants
import modules.auth.contracts as auth_contracts

_APP_ID = re.compile(client_apps_constants.APP_ID_PATTERN)


def web_client_app(named: auth_contracts.ClientApp) -> auth_contracts.ClientApp:
    """Return the app a browser sign-in is recorded under.

    Args:
        named: The app the sign-in named, empty when it named none.

    Returns:
        That app, or Endurain's own web app when the sign-in named none.
    """
    return named if named.app_id is not None else auth_contracts.ClientApp(client_apps_constants.WEB_APP_ID)


def _app_id_for_redirect(address: str) -> str | None:
    """Return the id of the app a native redirect address belongs to.

    A custom scheme is the app's reverse-domain name (RFC 8252 section 7.1). A claimed ``https`` address gives its
    host with the labels reversed.

    Args:
        address: A redirect address the server accepted for a native app.

    Returns:
        The id to record, or None when the address holds no reverse-domain name.
    """
    candidate = core_redirect_schemes.uri_scheme(address) or ""
    if candidate == "https":
        candidate = ".".join(reversed((urlsplit(address).hostname or "").split(".")))
    if len(candidate) > client_apps_constants.APP_ID_MAX_LENGTH or not _APP_ID.fullmatch(candidate):
        return None
    return candidate


def native_client_app(address: str, named: auth_contracts.ClientApp) -> auth_contracts.ClientApp:
    """Return the app a native sign-in is recorded under.

    A custom scheme that is a reverse-domain name belongs to one app, so the sign-in cannot name another. Many apps can
    share the host of an ``https`` address, and any other scheme tells no id, so there the sign-in's own word counts.

    Args:
        address: The redirect address the server accepted for the app.
        named: The app the sign-in named, empty when it named none.

    Returns:
        The app the sign-in named, or the one its address gives, which may have no id.

    Raises:
        InvalidInputError: When the sign-in names another app than its scheme, or its app is Endurain's own web app.
    """
    held = _app_id_for_redirect(address)
    app = named if named.app_id is not None else auth_contracts.ClientApp(held)
    if app.app_id == client_apps_constants.WEB_APP_ID:
        raise core_exceptions.InvalidInputError("app_id is the one of the web app, which a native app cannot use")
    if (
        named.app_id is not None
        and held not in (None, named.app_id)
        and core_redirect_schemes.uri_scheme(address) != "https"
    ):
        raise core_exceptions.InvalidInputError("app_id is not the one of the redirect address")
    return app


def shared_app_id(app_id: str | None) -> str | None:
    """Return the id under which every version of an app counts as one app.

    Args:
        app_id: The id the app signed in with, or None when it named none.

    Returns:
        Gadgetbridge's release id for any version of it, and any other id as it is.
    """
    if app_id is not None and client_apps_constants.GADGETBRIDGE_LABEL in app_id.split("."):
        return client_apps_constants.GADGETBRIDGE_APP_ID
    return app_id
