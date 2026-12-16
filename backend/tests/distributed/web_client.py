"""Drive a deployment's API replicas over HTTP as the web client does."""

import httpx2

import modules.auth.constants as auth_constants
import modules.users.users.schema as users_schema
from tests._factories.users import PASSWORD

#: The header every web client request carries.
WEB = {"X-Client-Type": auth_constants.ClientType.WEB.value}


def url(api, path: str) -> str:
    """Return the address of an API path on one replica."""
    return f"http://127.0.0.1:{api.port}/api/v1{path}"


def login(api, username: str, password: str = PASSWORD) -> httpx2.Response:
    """Send a password sign-in to one replica and return its answer."""
    return httpx2.post(
        url(api, "/auth/login"), data={"username": username, "password": password}, headers=WEB, timeout=30
    )


def sign_in(api, user: users_schema.UserRead) -> dict[str, str]:
    """Sign in over HTTP and return the headers of an authenticated web client."""
    response = login(api, user.username)
    assert response.status_code == 200, response.text
    return {**WEB, "Authorization": f"Bearer {response.json()['access_token']}"}
