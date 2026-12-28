"""A session records the app it was signed in with, as the client names it, and that grants nothing."""

import dataclasses

import pytest
import sqlalchemy as sa

import modules.auth.access_tokens.integration_service as access_tokens_integration
import modules.auth.mfa.pending_login_store as pending_login_store
import modules.auth.sessions.models as sessions_models
from tests.auth.authentication.conftest import (
    LOGIN,
    MOBILE,
    NEW_PASSWORD,
    PASSWORD_CHANGE,
    PKCE,
    REFRESH,
    WEB,
    exchange,
    login,
    make_sso_session,
    verify,
)

_WEB_APP = "com.endurain.web"
#: An app that appears nowhere in the application's code.
_APP = {"app_id": "org.example.never-heard-of", "app_name": "Never Heard Of"}
_STORED = (_APP["app_id"], _APP["app_name"])


def _app_of_the_session(sessions, account) -> tuple[str | None, str | None]:
    with sessions() as db:
        row = db.execute(
            sa.select(sessions_models.UsersSessions.app_id, sessions_models.UsersSessions.app_name).where(
                sessions_models.UsersSessions.user_id == account.user.id
            )
        ).one()
    return row.app_id, row.app_name


def _change_password(client, challenge: str, headers):
    return client.post(
        PASSWORD_CHANGE, json={"password_change_challenge": challenge, "password": NEW_PASSWORD}, headers=headers
    )


class TestPasswordSignIn:
    def test_an_app_the_code_does_not_know_is_recorded_as_it_names_itself(self, client, committed_sessions, account):
        assert login(client, account, MOBILE, **PKCE, **_APP).status_code == 200

        assert _app_of_the_session(committed_sessions, account) == _STORED

    def test_the_name_is_optional_and_the_id_is_kept_as_sent(self, client, committed_sessions, account):
        login(client, account, MOBILE, **PKCE, app_id="nodomain.freeyourgadget.gadgetbridge.nightly")

        assert _app_of_the_session(committed_sessions, account) == (
            "nodomain.freeyourgadget.gadgetbridge.nightly",
            None,
        )

    def test_a_mobile_client_that_names_no_app_stays_unknown(self, client, committed_sessions, account):
        login(client, account, MOBILE)

        assert _app_of_the_session(committed_sessions, account) == (None, None)

    def test_a_web_sign_in_that_names_no_app_is_endurains_web_app(self, client, committed_sessions, account):
        login(client, account)

        assert _app_of_the_session(committed_sessions, account) == (_WEB_APP, None)

    def test_another_web_app_is_recorded_as_it_names_itself(self, client, committed_sessions, account):
        assert login(client, account, WEB, **_APP).status_code == 200

        assert _app_of_the_session(committed_sessions, account) == _STORED

    def test_the_app_stays_on_the_session_through_the_exchange_and_a_refresh(self, client, committed_sessions, account):
        session_id = login(client, account, MOBILE, **PKCE, **_APP).json()["session_id"]
        tokens = exchange(client, session_id).json()

        refreshed = client.post(REFRESH, json={"refresh_token": tokens["refresh_token"]}, headers=MOBILE)

        assert refreshed.status_code == 200
        assert _app_of_the_session(committed_sessions, account) == _STORED

    def test_the_app_changes_no_scope_and_is_shown_in_the_own_sessions(self, client, account):
        def signed_in(**app):
            session_id = login(client, account, MOBILE, **PKCE, **app).json()["session_id"]
            return exchange(client, session_id).json()

        named, unnamed = signed_in(**_APP), signed_in()

        manager = access_tokens_integration.get_token_manager()
        granted = [
            manager.get_token_claim(tokens["access_token"], "scope", access_tokens_integration.TokenType.ACCESS)
            for tokens in (named, unnamed)
        ]
        assert granted[0] == granted[1]
        sessions = client.get("/api/v1/profile/sessions", headers={"Authorization": f"Bearer {named['access_token']}"})
        shown = {(item["app_id"], item["app_name"]) for item in sessions.json()["items"]}
        assert shown == {_STORED, (None, None)}


class TestFormChecks:
    @pytest.mark.parametrize(
        ("fields", "refused"),
        [
            ({"app_id": "gadgetbridge"}, "app_id"),
            ({"app_id": "Org.Example.App"}, "app_id"),
            ({"app_id": "org.example app"}, "app_id"),
            ({"app_id": "https://example.org"}, "app_id"),
            ({"app_id": "org." + "a" * 252}, "app_id"),
            ({"app_name": "An app"}, "app_name"),
            ({"app_id": "org.example.app", "app_name": " "}, "app_name"),
            ({"app_id": "org.example.app", "app_name": "a" * 101}, "app_name"),
            ({"app_id": "org.example.app", "app_name": "line\nbreak"}, "app_name"),
            ({"app_id": "org.example.app", "app_name": "a\u202eb"}, "app_name"),
        ],
    )
    @pytest.mark.parametrize("client_fields", [(MOBILE, PKCE), (WEB, {})], ids=["mobile", "web"])
    def test_a_client_must_name_a_well_formed_app(self, client, account, client_fields, fields, refused):
        headers, pkce = client_fields

        response = login(client, account, headers, **pkce, **fields)

        assert response.status_code == 422
        assert [error["field"] for error in response.json()["errors"]] == [f"body.{refused}"]

    @pytest.mark.parametrize("field", ["app_id", "app_name"])
    def test_a_nul_in_a_multipart_field_is_refused(self, client, field):
        form = {"username": "bob", "password": "x", **PKCE, **_APP, field: "org.example.a\x00"}

        response = client.post(LOGIN, files={k: (None, v) for k, v in form.items()}, headers=MOBILE)

        assert response.status_code == 422
        assert response.json()["errors"][0]["field"] == f"body.{field}"

    def test_a_mobile_client_is_not_endurains_web_app(self, client, account):
        response = login(client, account, MOBILE, **PKCE, app_id=_WEB_APP)

        assert response.status_code == 422
        assert [error["field"] for error in response.json()["errors"]] == ["body.app_id"]


class TestLaterSteps:
    def test_the_app_survives_the_mfa_step(self, client, committed_sessions, mfa_account):
        challenge = login(client, mfa_account, MOBILE, **PKCE, **_APP).json()["mfa_challenge"]

        assert verify(client, challenge, mfa_account.backup_code, MOBILE).status_code == 200

        assert _app_of_the_session(committed_sessions, mfa_account) == _STORED

    def test_the_app_survives_the_forced_password_change(self, client, committed_sessions, must_change_account):
        challenge = login(client, must_change_account, MOBILE, **PKCE, **_APP).json()["password_change_challenge"]

        assert _change_password(client, challenge, MOBILE).status_code == 200

        assert _app_of_the_session(committed_sessions, must_change_account) == _STORED

    def test_the_app_survives_the_mfa_step_and_the_forced_password_change(
        self, client, committed_sessions, mfa_must_change_account
    ):
        account = mfa_must_change_account
        first = login(client, account, MOBILE, **PKCE, **_APP).json()["mfa_challenge"]
        second = verify(client, first, account.backup_code, MOBILE).json()["password_change_challenge"]

        assert _change_password(client, second, MOBILE).status_code == 200

        assert _app_of_the_session(committed_sessions, account) == _STORED

    @pytest.mark.parametrize(("named", "stored"), [({}, (_WEB_APP, None)), (_APP, _STORED)], ids=["none", "named"])
    def test_a_web_sign_in_keeps_its_app_through_the_mfa_step(
        self, client, committed_sessions, mfa_account, named, stored
    ):
        challenge = login(client, mfa_account, WEB, **named).json()["mfa_challenge"]

        verify(client, challenge, mfa_account.backup_code)

        assert _app_of_the_session(committed_sessions, mfa_account) == stored

    def test_a_pending_sign_in_stored_without_an_app_still_reads(self, mfa_account):
        stored = pending_login_store.PendingLogin(
            user_id=mfa_account.user.id,
            client_type="mobile",
            code_challenge=PKCE["code_challenge"],
            code_challenge_method="S256",
            client_network="203.0.113.5",
        ).model_dump(mode="json", exclude={"client_app"})

        read = pending_login_store.PendingLogin.model_validate(stored)

        assert dataclasses.astuple(read.client_app) == (None, None)


class TestIdentityProviderSignIn:
    @pytest.mark.parametrize(
        ("redirect", "app_id"),
        [
            ("org.example.never-heard-of:/callback", "org.example.never-heard-of"),
            (
                "nodomain.freeyourgadget.gadgetbridge.nightly://endurain/oauth/callback",
                "nodomain.freeyourgadget.gadgetbridge.nightly",
            ),
            ("https://app.example.org/callback", "org.example.app"),
            ("myapp:/callback", None),
        ],
    )
    def test_a_native_sign_in_has_the_app_of_its_redirect_address(
        self, client, committed_sessions, account, redirect, app_id
    ):
        session_id = make_sso_session(committed_sessions, account.user, client_type="mobile", redirect=redirect)

        assert exchange(client, session_id).status_code == 200

        assert _app_of_the_session(committed_sessions, account) == (app_id, None)

    def test_a_browser_sign_in_is_the_web_app(self, client, committed_sessions, account):
        session_id = make_sso_session(committed_sessions, account.user, redirect="/activities")

        exchange(client, session_id, headers=WEB)

        assert _app_of_the_session(committed_sessions, account) == (_WEB_APP, None)
