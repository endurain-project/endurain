"""Garmin Connect token storage formats and the restore of a username and password session."""

import json
import re
from typing import Any

import garminconnect

import core.cryptography as core_cryptography
import core.logger as core_logger
import modules.integrations.garmin.constants as garmin_constants

logger = core_logger.get_logger(__name__)

#: The HTTP status garminconnect names in the error of a refresh Garmin Connect did not answer 200. The error is the
#: same class for every status and carries it nowhere else.
_REFRESH_STATUS = re.compile(r"DI token refresh failed: (\d{3})")


def login_garminconnect_using_tokens(token: dict[str, Any]) -> garminconnect.Garmin | None:
    """Restore a Garmin Connect client from a stored token.

    Args:
        token: The token as stored by :func:`serialize_garmin_token`.

    Returns:
        An authenticated client, or ``None`` when Garmin Connect rejects the stored session.
    """
    try:
        # Tokens created before the China flag existed carry none; they are global accounts.
        is_cn = token.get("is_cn", False) if isinstance(token, dict) else False

        # As at the link, the calls this client makes are bounded by the library's default timeout; its
        # constructor exposes no timeout to set.
        garmin = garminconnect.Garmin(is_cn=is_cn)

        # Restore session from stored DI tokens
        garmin.client.loads(deserialize_garmin_token(token))
        return garmin
    except (
        garminconnect.GarminConnectAuthenticationError,
        garminconnect.GarminConnectConnectionError,
    ) as err:
        logger.warning(
            "Garmin Connect rejected the stored session",
            exc_info=err,
        )
        return None


def expires_soon(client: garminconnect.client.Client) -> bool:
    """Whether the client would refresh its token before its next call.

    Args:
        client: The restored Garmin Connect client.

    Returns:
        True when the access token is within the client's refresh window.
    """
    return client._token_expires_soon()


def refresh(client: garminconnect.client.Client) -> None:
    """Refresh a client's token with its refresh token, now.

    Unlike the refresh the client does on its own, a failure is raised, and a refused refresh token is told apart from
    a token endpoint that is rate limiting or down.

    Args:
        client: The restored Garmin Connect client.

    Raises:
        GarminConnectAuthenticationError: When there is no refresh token or Garmin Connect refuses it.
        GarminConnectTooManyRequestsError: When Garmin Connect rate limits the refresh.
        GarminConnectConnectionError: When Garmin Connect could not answer the refresh.
    """
    try:
        client._refresh_di_token()
    except garminconnect.GarminConnectAuthenticationError as err:
        failure = _REFRESH_STATUS.search(str(err))
        if failure is None or failure[1] in ("400", "401"):
            raise
        if failure[1] == "429":
            raise garminconnect.GarminConnectTooManyRequestsError(str(err)) from err
        raise garminconnect.GarminConnectConnectionError(str(err)) from err


def refreshed_token(token: dict[str, Any], client: garminconnect.client.Client) -> dict[str, Any] | None:
    """Build the storable form of a client's token when the client has refreshed it.

    Args:
        token: The token as stored when the client was restored.
        client: The restored Garmin Connect client, which refreshes its token as it is used.

    Returns:
        The token to store, or ``None`` when the client still holds the stored one.
    """
    stored = json.loads(deserialize_garmin_token(token))
    if stored["di_token"] == client.di_token and stored["di_refresh_token"] == client.di_refresh_token:
        return None
    return serialize_garmin_token(client, token.get("is_cn", False))


def serialize_garmin_token(client: garminconnect.client.Client, is_cn: bool = False) -> dict[str, Any]:
    """Build the storable form of a logged-in client's token, encrypting its secrets.

    Args:
        client: The logged-in Garmin Connect client.
        is_cn: Whether the account is on Garmin's China region.

    Returns:
        The token as stored on the user's Garmin Connect link.

    Raises:
        CryptographyError: When a secret cannot be encrypted.
    """
    return {
        "di_token": (core_cryptography.encrypt_token_fernet(client.di_token) if client.di_token else None),
        "di_refresh_token": (
            core_cryptography.encrypt_token_fernet(client.di_refresh_token) if client.di_refresh_token else None
        ),
        "di_client_id": client.di_client_id,
        "is_cn": is_cn,
    }


def serialize_personal_api_key(api_key: str, is_cn: bool) -> dict[str, Any]:
    """Build the storable form of a personal API key link, encrypting the key.

    Args:
        api_key: The personal API key Garmin Connect accepted.
        is_cn: Whether the account is on Garmin's China region.

    Returns:
        The token as stored on the user's Garmin Connect link.

    Raises:
        CryptographyError: When the key cannot be encrypted.
    """
    return {
        "method": garmin_constants.GarminLinkMethod.PERSONAL_API_KEY.value,
        "api_key": core_cryptography.encrypt_token_fernet(api_key),
        "is_cn": is_cn,
    }


def deserialize_garmin_token(data: dict[str, Any]) -> str:
    """Build the JSON a client loads from a stored token, decrypting its secrets.

    Args:
        data: The token as stored on the user's Garmin Connect link.

    Returns:
        The token JSON for ``garminconnect`` to load.

    Raises:
        UndecryptableError: When a secret was not encrypted with the configured key.
        CryptographyError: When a secret cannot be decrypted for any other reason.
    """
    return json.dumps(
        {
            "di_token": (core_cryptography.decrypt_token_fernet(data["di_token"]) if data.get("di_token") else None),
            "di_refresh_token": (
                core_cryptography.decrypt_token_fernet(data["di_refresh_token"])
                if data.get("di_refresh_token")
                else None
            ),
            "di_client_id": data.get("di_client_id"),
        }
    )
