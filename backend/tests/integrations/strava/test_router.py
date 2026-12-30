"""The Strava routes through the production application: OAuth state, link and gear import."""

import io
import threading
import uuid

import jasil.audit.models as audit_models
import jasil.runtime as platform_runtime
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import core.config as core_config
import core.cryptography as core_cryptography
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.link_service as strava_link_service
import modules.integrations.strava.sync_state_store as strava_sync_state_store
from tests._factories import strava as strava_factories
from tests._factories.gears import gear_payload
from tests._factories.users import PASSWORD, make_user

_API = core_config.ROOT_PATH
_STEP_UP = {"step_up": {"current_password": PASSWORD}}
_SCOPES = ",".join(strava_constants.REQUIRED_OAUTH_SCOPES)
_LINK_AUDIT = strava_audit_actions.ACCOUNT_LINK.id
_REQUEST_AUDIT = strava_audit_actions.ACCOUNT_LINK_REQUEST.id
_CLIENT_AUDIT = strava_audit_actions.CLIENT_UPDATE.id


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
    return created


def _integrations(committed_sessions, user_id):
    with committed_sessions() as db:
        return strava_crud.require_strava_integration(user_id, db)


def _audit(committed_sessions, action_id):
    with committed_sessions() as db:
        return list(db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == action_id)))


_CREDENTIALS = {"client_id": int(strava_factories.CLIENT_ID), "client_secret": strava_factories.CLIENT_SECRET}
_OTHER_APPLICATION = {"client_id": 5151, "client_secret": "other-application-secret"}


def _begin(client, **body):
    return client.post(f"{_API}/strava/state", json={**_CREDENTIALS, **_STEP_UP, **body})


def _state(client, **body) -> str:
    response = _begin(client, **body)
    assert response.status_code == 201, response.text
    return response.json()["state"]


def _decrypted(stored) -> tuple:
    return tuple(
        None if value is None else core_cryptography.decrypt_token_fernet(value)
        for value in (stored.client_id, stored.client_secret, stored.access_token, stored.refresh_token)
    )


def _linked(committed_sessions, user_id) -> None:
    with committed_sessions() as db:
        strava_factories.link_strava(db, user_id)
        db.commit()


def _link_body(state: str, **overrides) -> dict:
    return {"state": state, "code": "authorization-code", "scope": _SCOPES, **overrides}


class TestOAuthState:
    def test_an_issued_state_is_not_cacheable(self, sign_in, user):
        response = _begin(sign_in(user).client)

        assert response.status_code == 201
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Pragma"] == "no-cache"

    def test_a_state_is_issued_unguessable_and_different_each_time_and_a_new_one_replaces_the_old(
        self, sign_in, user, strava
    ):
        client = sign_in(user).client
        first, second = _state(client), _state(client)

        assert first != second
        assert len(first) >= strava_constants.OAUTH_STATE_MIN_LENGTH
        refused = client.post(f"{_API}/strava/link", json=_link_body(first))
        assert refused.status_code == 400, "the replaced state is no longer good"

    def test_another_users_state_is_never_good_for_this_user(self, sign_in, user, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db)
            db.commit()
        other_state = _state(sign_in(other).client)

        refused = sign_in(user).client.post(f"{_API}/strava/link", json=_link_body(other_state))

        assert refused.status_code == 400, refused.text


class TestStateCredentials:
    def test_issuing_a_state_stores_no_application_so_an_abandoned_relink_keeps_the_link(
        self, sign_in, user, committed_sessions
    ):
        _linked(committed_sessions, user.id)
        before = _decrypted(_integrations(committed_sessions, user.id))

        _state(sign_in(user).client, **_OTHER_APPLICATION)

        assert _decrypted(_integrations(committed_sessions, user.id)) == before
        assert _audit(committed_sessions, _CLIENT_AUDIT) == []

    def test_a_wrong_step_up_issues_no_state(self, sign_in, user, committed_sessions):
        client = sign_in(user).client

        response = _begin(client, step_up={"current_password": "wrong"})

        assert response.status_code in (401, 403), response.text
        assert "state" not in response.json()

    def test_a_state_needs_the_step_up(self, sign_in, user):
        response = sign_in(user).client.post(f"{_API}/strava/state", json=_CREDENTIALS)

        assert response.status_code == 422, response.text

    @pytest.mark.parametrize(
        "body",
        [{"client_id": 0}, {"client_id": -5}, {"client_secret": ""}, {"client_secret": "x" * 256}, {"extra": 1}],
        ids=["zero-id", "negative-id", "empty-secret", "long-secret", "unknown-field"],
    )
    def test_invalid_credentials_are_refused_without_echoing_the_secret(self, sign_in, user, body):
        response = _begin(sign_in(user).client, **body)

        assert response.status_code == 422, response.text
        assert strava_factories.CLIENT_SECRET not in response.text


class TestLinkRefusals:
    def test_a_grant_missing_a_required_scope_is_refused_audited_and_leaves_the_state_for_a_retry(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        client = sign_in(user).client
        state = _state(client)

        refused = client.post(f"{_API}/strava/link", json=_link_body(state, scope="read,activity:read_all"))

        assert refused.status_code == 400, refused.text
        assert refused.json()["type"] == "urn:endurain:error:provider-scope-insufficient"
        assert "profile:read_all" in refused.json()["detail"]
        (row,) = _audit(committed_sessions, _LINK_AUDIT)
        assert (row.outcome, row.details) == ("failure", {"reason": "insufficient_scope"})
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))
        retried = client.post(f"{_API}/strava/link", json=_link_body(state))
        link_pool.drain()
        assert retried.status_code == 202, retried.text

    def test_a_grant_with_extra_scopes_is_accepted(self, sign_in, user, strava, link_pool):
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))
        client = sign_in(user).client

        response = client.post(
            f"{_API}/strava/link", json=_link_body(_state(client), scope=f"{_SCOPES},activity:write")
        )
        link_pool.drain()

        assert response.status_code == 202, response.text

    def test_a_state_is_good_for_one_link_only(self, sign_in, user, strava, link_pool):
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))
        client = sign_in(user).client
        state = _state(client)
        first = client.post(f"{_API}/strava/link", json=_link_body(state))
        link_pool.drain()

        replay = client.post(f"{_API}/strava/link", json=_link_body(state))

        assert (first.status_code, replay.status_code) == (202, 400)

    def test_a_wrong_state_is_refused_and_uses_up_the_stored_one(self, sign_in, user):
        client = sign_in(user).client
        state = _state(client)

        wrong = client.post(f"{_API}/strava/link", json=_link_body("w" * len(state)))
        right = client.post(f"{_API}/strava/link", json=_link_body(state))

        assert (wrong.status_code, right.status_code) == (400, 400)

    def test_a_state_shorter_than_the_server_issues_is_not_a_valid_request(self, sign_in, user):
        response = sign_in(user).client.post(f"{_API}/strava/link", json=_link_body("abc"))

        assert response.status_code == 422, response.text

    def test_a_link_already_running_is_a_conflict(self, sign_in, user, strava, link_pool):
        in_exchange, release = threading.Event(), threading.Event()

        def hold_the_exchange(_call):
            in_exchange.set()
            release.wait(timeout=30)
            return strava_factories.ok(strava_factories.token_payload("a", "r"))

        strava.on("POST", "/oauth/token", hold_the_exchange)
        client = sign_in(user).client
        first = client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
        try:
            assert in_exchange.wait(timeout=30)
            second = client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
        finally:
            release.set()
            link_pool.drain()

        assert (first.status_code, second.status_code) == (202, 409)

    def test_a_full_pool_refuses_the_link_and_leaves_the_state_unused(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        release = threading.Event()
        for _ in range(strava_link_service.core_sync_runner.MAX_CONCURRENT_LINKS):
            link_pool.submit(release.wait)
        client = sign_in(user).client
        state = _state(client)
        try:
            full = client.post(f"{_API}/strava/link", json=_link_body(state))
        finally:
            release.set()
            link_pool.drain()
        assert _audit(committed_sessions, _REQUEST_AUDIT) == []
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))

        retried = client.post(f"{_API}/strava/link", json=_link_body(state))
        link_pool.drain()

        assert (full.status_code, retried.status_code) == (503, 202)

    def test_a_link_while_an_unlink_waits_is_refused_names_the_unlink_and_leaves_the_state_for_a_retry(
        self, sign_in, user, strava, link_pool
    ):
        client = sign_in(user).client
        state = _state(client)
        states = strava_sync_state_store.StravaSyncStateStore(platform_runtime.get_state())
        unlink = states.begin(user.id, strava_constants.SyncKind.UNLINK, conflict="busy")

        refused = client.post(f"{_API}/strava/link", json=_link_body(state))

        assert refused.status_code == 409, refused.text
        assert refused.json()["job_id"] == str(unlink.id)
        assert refused.headers["Content-Location"].endswith(f"/jobs/{unlink.id}")
        assert strava.calls == []
        assert states.get(user.id, strava_constants.SyncKind.LINK) is None
        states.set_status(
            user.id, strava_constants.SyncKind.UNLINK, strava_constants.SyncStatus.SUCCEEDED, job_id=unlink.id
        )
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))

        retried = client.post(f"{_API}/strava/link", json=_link_body(state))
        link_pool.drain()

        assert retried.status_code == 202, retried.text


class TestLinkExchange:
    def test_a_successful_exchange_stores_the_tokens_audits_the_link_and_completes_the_job(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        strava.on(
            "POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("linked", "linked-refresh"))
        )
        client = sign_in(user).client

        response = client.post(f"{_API}/strava/link", json=_link_body(_state(client, **_OTHER_APPLICATION)))
        link_pool.drain()

        assert response.status_code == 202, response.text
        assert (response.json()["kind"], response.json()["status"]) == ("strava_link", "queued")
        (call,) = strava.made("POST", "/oauth/token")
        assert call.form == {
            "client_id": "5151",
            "client_secret": "other-application-secret",
            "code": "authorization-code",
            "grant_type": "authorization_code",
        }
        stored = _integrations(committed_sessions, user.id)
        assert _decrypted(stored) == ("5151", "other-application-secret", "linked", "linked-refresh")
        (row,) = _audit(committed_sessions, _LINK_AUDIT)
        assert (row.outcome, row.actor_id, (row.details or {}).get("reason")) == ("success", None, None)
        (request_row,) = _audit(committed_sessions, _REQUEST_AUDIT)
        assert (request_row.outcome, request_row.actor_id, request_row.target_owner_id, request_row.details) == (
            "success",
            str(user.id),
            str(user.id),
            None,
        )
        (client_row,) = _audit(committed_sessions, _CLIENT_AUDIT)
        assert (client_row.target_owner_id, client_row.details) == (str(user.id), None)
        job = client.get(response.headers["Content-Location"])
        assert job.json()["status"] == "succeeded"

    @pytest.mark.parametrize(
        ("reply", "reason"),
        [
            (strava_factories.refused(400), "rejected"),
            (strava_factories.refused(401), "unauthorized"),
            (strava_factories.rate_limited(), "too_many_requests"),
        ],
        ids=["rejected", "unauthorized", "rate-limited"],
    )
    def test_a_code_strava_refuses_fails_the_job_audits_the_reason_and_stores_nothing(
        self, sign_in, user, committed_sessions, strava, reply, reason, link_pool
    ):
        strava.on("POST", "/oauth/token", reply)
        client = sign_in(user).client

        response = client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
        link_pool.drain()

        assert _decrypted(_integrations(committed_sessions, user.id)) == (None, None, None, None)
        (row,) = _audit(committed_sessions, _LINK_AUDIT)
        assert (row.outcome, row.details) == ("failure", {"reason": reason})
        assert _audit(committed_sessions, _CLIENT_AUDIT) == []
        assert client.get(response.headers["Content-Location"]).json()["status"] == "failed"

    def test_a_failure_that_is_not_a_refusal_fails_the_job_and_leaves_no_row(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        strava.on("POST", "/oauth/token", strava_factories.refused(500))
        client = sign_in(user).client

        response = client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
        link_pool.drain()

        assert client.get(response.headers["Content-Location"]).json()["status"] == "failed"
        assert _audit(committed_sessions, _LINK_AUDIT) == []

    def test_no_database_session_is_open_while_strava_exchanges_the_code(self, sign_in, user, strava, link_pool):
        import core.database as core_database

        open_connections = []
        request_done = threading.Event()

        def answer(_call):
            # The request's own session closes when the route returns; counted before that, the process-wide count
            # would include it although the link thread holds nothing.
            assert request_done.wait(timeout=30)
            open_connections.append(core_database.engine.pool.checkedout())
            return strava_factories.ok(strava_factories.token_payload("a", "r"))

        strava.on("POST", "/oauth/token", answer)
        client = sign_in(user).client

        try:
            client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
        finally:
            request_done.set()
            link_pool.drain()

        assert open_connections == [0]

    def test_a_relink_through_another_application_replaces_the_application_and_the_tokens_together(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        _linked(committed_sessions, user.id)
        strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("new", "new-refresh")))
        client = sign_in(user).client

        client.post(f"{_API}/strava/link", json=_link_body(_state(client, **_OTHER_APPLICATION)))
        link_pool.drain()

        stored = _integrations(committed_sessions, user.id)
        assert _decrypted(stored) == ("5151", "other-application-secret", "new", "new-refresh")

    def test_a_relink_strava_refuses_keeps_the_link_and_its_application(
        self, sign_in, user, committed_sessions, strava, link_pool
    ):
        _linked(committed_sessions, user.id)
        before = _decrypted(_integrations(committed_sessions, user.id))
        strava.on("POST", "/oauth/token", strava_factories.refused(401))
        client = sign_in(user).client

        client.post(f"{_API}/strava/link", json=_link_body(_state(client, **_OTHER_APPLICATION)))
        link_pool.drain()

        assert _decrypted(_integrations(committed_sessions, user.id)) == before
        assert _audit(committed_sessions, _CLIENT_AUDIT) == []


class TestGearImport:
    def _upload(self, client, content: bytes, gear_type: str = "bike"):
        return client.post(
            f"{_API}/strava/import/gear",
            params={"gear_type": gear_type},
            files={"file": ("bikes.csv", io.BytesIO(content), "text/csv")},
        )

    def test_the_bikes_in_the_file_are_created_for_the_caller_and_counted(self, sign_in, user, committed_sessions):
        content = b"Bike Name,Bike Brand,Bike Model\nCommuter,Trek,Domane\nGravel,Canyon,Grail\n"

        response = self._upload(sign_in(user).client, content)

        assert (response.status_code, response.json()) == (200, {"imported": 2, "skipped": 0})
        with committed_sessions() as db:
            assert {g.nickname for g in gears_integration.get_gear_user(user.id, db)} == {"Commuter", "Gravel"}

    def test_the_shoes_in_the_file_are_created_when_the_type_says_shoes(self, sign_in, user, committed_sessions):
        response = self._upload(
            sign_in(user).client, b"Shoe Name,Shoe Brand,Shoe Model\nPegasus,Nike,Peg 40\n", gear_type="shoes"
        )

        assert response.json() == {"imported": 1, "skipped": 0}
        with committed_sessions() as db:
            (shoe,) = gears_integration.get_gear_user(user.id, db)
        assert (shoe.nickname, shoe.gear_type.value) == ("Pegasus", "shoes")

    def test_a_second_upload_of_the_same_file_reports_every_row_as_skipped(self, sign_in, user):
        content = b"Bike Name,Bike Brand,Bike Model\nCommuter,Trek,Domane\nGravel,Canyon,Grail\n"
        client = sign_in(user).client
        self._upload(client, content)

        response = self._upload(client, content)

        assert (response.status_code, response.json()) == (200, {"imported": 0, "skipped": 2})

    def test_gear_is_never_created_for_another_user(self, sign_in, user, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db)
            db.commit()

        self._upload(sign_in(user).client, b"Bike Name,Bike Brand,Bike Model\nMine,,\n")

        with committed_sessions() as db:
            assert gears_integration.get_gear_user(other.id, db) == []

    def test_a_file_without_the_columns_is_refused(self, sign_in, user):
        response = self._upload(sign_in(user).client, b"Name,Brand\nx,y\n")

        assert response.status_code == 400, response.text

    @pytest.mark.parametrize(
        ("gear_type", "row"),
        [
            ("bike", "Commuter,{long},Domane"),
            ("bike", "Commuter,Trek,{long}"),
            ("bike", "{long},Trek,Domane"),
            ("shoes", "Pegasus,{long},Peg 40"),
            ("shoes", ",Nike,{long}"),
        ],
    )
    def test_a_value_too_long_to_store_refuses_the_file_and_creates_nothing(
        self, sign_in, user, committed_sessions, gear_type, row
    ):
        header = "Bike Name,Bike Brand,Bike Model" if gear_type == "bike" else "Shoe Name,Shoe Brand,Shoe Model"
        first = "Gravel,Canyon,Grail" if gear_type == "bike" else "Vomero,Nike,Vomero 17"
        content = f"{header}\n{first}\n{row.format(long='x' * 251)}\n".encode()

        response = self._upload(sign_in(user).client, content, gear_type=gear_type)

        assert response.status_code == 400, response.text
        with committed_sessions() as db:
            assert gears_integration.get_gear_user(user.id, db) == []

    @pytest.mark.parametrize("gear_type", ["wetsuit", "ski", "1", ""])
    def test_only_bikes_and_shoes_can_be_imported(self, sign_in, user, gear_type):
        response = self._upload(sign_in(user).client, b"x", gear_type=gear_type)

        assert response.status_code == 422, response.text

    def test_an_oversized_file_is_refused(self, sign_in, user):
        big = b"Bike Name,Bike Brand,Bike Model\n" + b"x," * strava_constants.GEAR_CSV_MAX_BYTES

        response = self._upload(sign_in(user).client, big)

        assert response.status_code == 413, response.text

    def test_a_missing_file_is_refused(self, sign_in, user):
        response = sign_in(user).client.post(f"{_API}/strava/import/gear", params={"gear_type": "bike"})

        assert response.status_code == 422, response.text


class TestComponentImport:
    _HEADER = b"Bike Name,Component Type,Component Brand,Component Model\n"

    def _upload(self, client, content: bytes):
        return client.post(
            f"{_API}/strava/import/components", files={"file": ("components.csv", io.BytesIO(content), "text/csv")}
        )

    def _bike(self, committed_sessions, user, nickname="Road Bike"):
        with committed_sessions() as db:
            gears_integration.create_multiple_gears([gear_payload(nickname, user_id=user.id)], user.id, db)
            db.commit()

    def test_the_components_of_the_callers_bikes_are_created_and_counted(self, sign_in, user, committed_sessions):
        self._bike(committed_sessions, user)
        content = self._HEADER + b"Road Bike,Chain,KMC,X11\nRoad Bike,Rear Wheel,DT Swiss,R470\nGravel,Chain,KMC,X11\n"

        response = self._upload(sign_in(user).client, content)

        assert (response.status_code, response.json()) == (200, {"imported": 2, "skipped": 1})
        with committed_sessions() as db:
            stored = gear_components_integration.get_gear_components_user(user.id, db)
        assert sorted(c.type for c in stored) == ["back_wheel", "chain"]

    def test_a_second_upload_of_the_same_file_creates_nothing(self, sign_in, user, committed_sessions):
        self._bike(committed_sessions, user)
        content = self._HEADER + b"Road Bike,Chain,KMC,X11\n"
        client = sign_in(user).client
        self._upload(client, content)

        response = self._upload(client, content)

        assert response.json() == {"imported": 0, "skipped": 1}

    def test_components_are_never_created_on_another_users_bike(self, sign_in, user, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db)
            db.commit()
        self._bike(committed_sessions, other)

        response = self._upload(sign_in(user).client, self._HEADER + b"Road Bike,Chain,KMC,X11\n")

        assert response.json() == {"imported": 0, "skipped": 1}
        with committed_sessions() as db:
            assert gear_components_integration.get_gear_components_user(other.id, db) == []

    def test_the_import_is_audited(self, sign_in, user, committed_sessions):
        self._bike(committed_sessions, user)

        self._upload(sign_in(user).client, self._HEADER + b"Road Bike,Chain,KMC,X11\n")

        (row,) = _audit(committed_sessions, strava_audit_actions.COMPONENTS_IMPORT.id)
        assert (row.target_owner_id, row.details) == (str(user.id), {"count": 1, "skipped": 0})

    def test_a_file_without_the_columns_is_refused(self, sign_in, user):
        response = self._upload(sign_in(user).client, b"Bike Name,Brand\nx,y\n")

        assert response.status_code == 400, response.text

    def test_an_oversized_file_is_refused(self, sign_in, user):
        response = self._upload(sign_in(user).client, self._HEADER + b"x," * strava_constants.GEAR_CSV_MAX_BYTES)

        assert response.status_code == 413, response.text

    def test_a_missing_file_is_refused(self, sign_in, user):
        response = sign_in(user).client.post(f"{_API}/strava/import/components")

        assert response.status_code == 422, response.text

    def test_a_caller_who_is_not_signed_in_is_refused(self, app):
        response = TestClient(app).post(
            f"{_API}/strava/import/components",
            files={"file": ("components.csv", io.BytesIO(self._HEADER), "text/csv")},
        )

        assert response.status_code == 401, response.text

    def test_the_route_asks_for_the_gear_write_scope(self, app):
        operation = app.openapi()["paths"][f"{_API}/strava/import/components"]["post"]

        assert any("gears:write" in scopes for requirement in operation["security"] for scopes in requirement.values())


def test_the_job_a_link_queued_is_only_readable_by_its_owner(sign_in, user, committed_sessions, strava, link_pool):
    strava.on("POST", "/oauth/token", strava_factories.ok(strava_factories.token_payload("a", "r")))
    client = sign_in(user).client
    response = client.post(f"{_API}/strava/link", json=_link_body(_state(client)))
    link_pool.drain()
    with committed_sessions() as db:
        stranger = make_user(db)
        db.commit()

    seen_by_stranger = sign_in(stranger).client.get(response.headers["Content-Location"])

    assert seen_by_stranger.status_code == 404, seen_by_stranger.text
    assert uuid.UUID(response.json()["id"])
