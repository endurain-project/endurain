"""Tests for the length bound of a refresh token, sent in a body or in a cookie."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import modules.auth.authentication.constants as authentication_constants
import modules.auth.authentication.dependencies as authentication_dependencies
import modules.auth.constants as auth_constants

_TOO_LONG = "a" * (authentication_constants.REFRESH_TOKEN_MAX_LENGTH + 1)
_AT_THE_LIMIT = "a" * authentication_constants.REFRESH_TOKEN_MAX_LENGTH


@pytest.fixture
def body_client():
    app = FastAPI()

    @app.post("/token")
    def read_token(token: str | None = Depends(authentication_dependencies.get_body_refresh_token)) -> dict:
        return {"length": len(token) if token else 0}

    return TestClient(app)


def test_a_refresh_token_in_the_body_over_the_limit_is_refused_with_422(body_client):
    response = body_client.post("/token", json={"refresh_token": _TOO_LONG})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "refresh_token"


def test_a_refresh_token_in_the_body_at_the_limit_is_accepted(body_client):
    response = body_client.post("/token", json={"refresh_token": _AT_THE_LIMIT})

    assert response.status_code == 200


def test_a_refresh_cookie_over_the_limit_ends_the_session_and_clears_the_cookie():
    with pytest.raises(authentication_dependencies.ClearRefreshTokenCookieError):
        authentication_dependencies.get_refresh_token(None, _TOO_LONG, auth_constants.ClientType.WEB)


def test_a_refresh_cookie_at_the_limit_is_read():
    token = authentication_dependencies.get_refresh_token(None, _AT_THE_LIMIT, auth_constants.ClientType.WEB)

    assert token == _AT_THE_LIMIT
