"""The Garmin Connect routes, through the production application: real sign-in, step-up, stores and database."""

import threading
import time
from datetime import UTC, datetime, timedelta

import garminconnect
import httpx2
import jasil.runtime as jasil_runtime
import pytest
from sqlalchemy import select

import core.config as core_config
import core.cryptography as core_cryptography
import core.sync_runner as core_sync_runner
import core.timezone as core_timezone
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.auth.login_audit.audit_actions as login_audit_actions
import modules.health.health_ingestion.sync_state_store as health_ingestion_sync_state_store
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.models as garmin_models
import modules.integrations.garmin.sync_service as garmin_sync_service
from tests._factories import garmin as garmin_factories
from tests._factories.auth import SignedIn
from tests._factories.ingestion import stage_job
from tests._factories.tokens import audit_rows
from tests._factories.users import PASSWORD, make_user
from tests._helpers.clock import platform_clock
from tests.integrations.garmin.conftest import stored_access_token, stored_token

_URL = f"{core_config.ROOT_PATH}/garmin"
_STEP_UP = {"step_up": {"current_password": PASSWORD}}
_BODY = {"username": "me@example.com", "password": "pw", "is_cn": False, **_STEP_UP}
_KEY_BODY = {"api_key": garmin_factories.API_KEY, **_STEP_UP}


def _today():
    """The user's today: the tests' users have a UTC timezone, and the code reads the day from the platform clock."""
    return core_timezone.today_in(core_timezone.or_default("UTC"))


@pytest.fixture
def me(sign_in, committed_sessions) -> SignedIn:
    """A signed-in user who has not linked Garmin Connect."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        db.commit()
    return sign_in(user)


@pytest.fixture
def linked_me(sign_in, linked) -> SignedIn:
    """A signed-in user with Garmin Connect linked."""
    return sign_in(linked)


class TestLink:
    def test_a_link_answers_running_at_once_and_the_poll_reports_the_outcome(
        self, committed_sessions, account, me, link_pool
    ):
        response = me.client.post(f"{_URL}/link", json=_BODY)

        body = response.json()
        assert response.status_code == 202
        assert body["kind"] == "garmin_link"
        assert (body["status"], body["error_code"], body["finished_at"], body["mfa_required"]) == (
            "running",
            None,
            None,
            False,
        )
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{body['id']}"
        link_pool.drain()
        polled = me.client.get(response.headers["Content-Location"]).json()
        assert (polled["id"], polled["status"]) == (body["id"], "succeeded")
        assert stored_access_token(committed_sessions, me.user.id) == "login-access"

    def test_a_second_link_while_one_runs_is_a_conflict_naming_the_running_job(
        self, account, me, link_pool, blocked_pool
    ):
        account.login_script = lambda garmin: blocked_pool.release.wait(10)
        first = me.client.post(f"{_URL}/link", json=_BODY)

        second = me.client.post(f"{_URL}/link", json=_BODY)

        assert (first.status_code, second.status_code) == (202, 409)
        assert second.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{first.json()['id']}"
        assert len(account.clients) <= 1

    def test_a_failed_link_reports_its_reason_and_can_be_retried(self, account, me, link_pool):
        def refuse(_garmin):
            raise garminconnect.GarminConnectAuthenticationError("bad password")

        account.login_script = refuse
        first = me.client.post(f"{_URL}/link", json=_BODY)
        link_pool.drain()

        polled = me.client.get(first.headers["Content-Location"]).json()
        assert (polled["status"], polled["error_code"]) == ("failed", "invalid_credentials")
        assert me.client.post(f"{_URL}/link", json=_BODY).status_code == 202

    def test_oversized_credentials_are_a_validation_error(self, me):
        assert me.client.post(f"{_URL}/link", json={**_BODY, "password": "x" * 1000}).status_code == 422


class TestApiKeyLink:
    def test_a_key_link_answers_running_at_once_and_the_poll_reports_the_outcome(
        self, committed_sessions, personal_api, me, link_pool
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        response = me.client.post(
            f"{_URL}/link/api-key", json={**_KEY_BODY, "api_key": f"  {garmin_factories.API_KEY}\n"}
        )

        body = response.json()
        assert response.status_code == 202
        assert (body["kind"], body["status"], body["error_code"], body["mfa_required"]) == (
            "garmin_link",
            "running",
            None,
            False,
        )
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{body['id']}"
        link_pool.drain()
        polled = me.client.get(response.headers["Content-Location"])
        assert (polled.json()["id"], polled.json()["status"]) == (body["id"], "succeeded")
        token = stored_token(committed_sessions, me.user.id)
        assert token is not None
        assert core_cryptography.decrypt_token_fernet(token["api_key"]) == garmin_factories.API_KEY
        assert personal_api.calls("POST")[0]["headers"]["Authorization"] == f"ApiKey {garmin_factories.API_KEY}"
        assert garmin_factories.API_KEY not in response.text + polled.text

    def test_a_second_link_while_one_runs_is_a_conflict_naming_the_running_job(
        self, personal_api, account, me, link_pool, blocked_pool
    ):
        personal_api.on_request = lambda _method: blocked_pool.release.wait(10)
        personal_api.exchanges = [httpx2.Response(200, text="token")]
        first = me.client.post(f"{_URL}/link/api-key", json=_KEY_BODY)

        second = me.client.post(f"{_URL}/link/api-key", json=_KEY_BODY)
        password = me.client.post(f"{_URL}/link", json=_BODY)

        assert (first.status_code, second.status_code, password.status_code) == (202, 409, 409)
        running = f"{core_config.ROOT_PATH}/jobs/{first.json()['id']}"
        assert second.headers["Content-Location"] == password.headers["Content-Location"] == running
        assert len(personal_api.calls("POST")) <= 1
        assert account.clients == []

    def test_a_refused_key_reports_its_reason_and_can_be_retried(self, personal_api, me, link_pool):
        personal_api.exchanges = [httpx2.Response(401)]
        first = me.client.post(f"{_URL}/link/api-key", json=_KEY_BODY)
        link_pool.drain()

        polled = me.client.get(first.headers["Content-Location"]).json()
        assert (polled["status"], polled["error_code"]) == ("failed", "invalid_api_key")
        personal_api.exchanges = [httpx2.Response(200, text="token")]
        assert me.client.post(f"{_URL}/link/api-key", json=_KEY_BODY).status_code == 202

    @pytest.mark.parametrize(
        "body",
        [
            {**_STEP_UP},
            {**_STEP_UP, "api_key": " \t\n "},
            {**_STEP_UP, "api_key": "k" * 501},
            {**_KEY_BODY, "username": "me@example.com"},
            {**_KEY_BODY, "user_id": "00000000-0000-4000-8000-000000000001"},
            {**_STEP_UP, "api_key": f"{garmin_factories.API_KEY}\n{garmin_factories.API_KEY}"},
        ],
        ids=["missing", "blank", "oversized", "unknown-field", "server-owned-field", "embedded-newline"],
    )
    def test_an_invalid_body_is_a_validation_error_that_does_not_echo_the_key(self, personal_api, me, body):
        response = me.client.post(f"{_URL}/link/api-key", json=body)

        assert response.status_code == 422
        assert "k" * 501 not in response.text
        assert garmin_factories.API_KEY not in response.text
        assert personal_api.requests == []


_ROUTES = [
    pytest.param("/link", _BODY, id="password"),
    pytest.param("/link/api-key", _KEY_BODY, id="api-key"),
]


class TestLinkStepUp:
    @pytest.mark.parametrize(("path", "body"), _ROUTES)
    def test_a_link_without_the_step_up_is_a_validation_error_and_starts_nothing(
        self, path, body, me, personal_api, account, link_states
    ):
        response = me.client.post(f"{_URL}{path}", json={k: v for k, v in body.items() if k != "step_up"})

        assert response.status_code == 422
        assert link_states.get(me.user.id) is None
        assert personal_api.requests == [] and account.clients == []

    @pytest.mark.parametrize(("path", "body"), _ROUTES)
    def test_a_wrong_password_is_refused_and_leaves_no_attempt_behind(
        self, path, body, me, personal_api, account, link_states, link_pool
    ):
        refused = me.client.post(f"{_URL}{path}", json={**body, "step_up": {"current_password": "wrong"}})

        assert refused.status_code in (401, 403), refused.text
        assert link_states.get(me.user.id) is None
        assert personal_api.requests == [] and account.clients == []
        personal_api.exchanges = [httpx2.Response(200, text="token")]
        assert me.client.post(f"{_URL}{path}", json=body).status_code == 202

    @pytest.mark.parametrize(("path", "body"), _ROUTES)
    def test_a_refused_step_up_is_audited_once_by_the_step_up_service(self, path, body, me, committed_sessions):
        me.client.post(f"{_URL}{path}", json={**body, "step_up": {"current_password": "wrong"}})

        assert len(audit_rows(committed_sessions, login_audit_actions.STEP_UP_VERIFY)) == 1


class TestMfa:
    def test_a_code_with_no_login_waiting_is_a_conflict(self, me, link_states):
        link_states.begin(me.user.id, conflict="busy")

        assert me.client.post(f"{_URL}/mfa", json={"mfa_code": "123456"}).status_code == 409

    def test_a_code_is_accepted_while_the_login_waits_and_reaches_the_login(
        self, account, me, link_pool, link_states, mfa_codes, monkeypatch
    ):
        received: list[str] = []
        waiting = threading.Event()

        def login(garmin):
            received.append(garmin.prompt_mfa())

        def poll_for_the_code(_seconds):
            waiting.set()
            deadline = time.monotonic() + 10
            while mfa_codes.get_code(me.user.id) is None and time.monotonic() < deadline:
                threading.Event().wait(0.01)

        account.login_script = login
        monkeypatch.setattr(time, "sleep", poll_for_the_code)
        me.client.post(f"{_URL}/link", json=_BODY)
        assert waiting.wait(10)

        response = me.client.post(f"{_URL}/mfa", json={"mfa_code": "123 456"})
        link_pool.drain()

        assert response.status_code == 204
        assert received == ["123456"]

    @pytest.mark.parametrize("code", ["1" * 100, "12 34!"])
    def test_an_oversized_or_non_alphanumeric_code_is_a_validation_error(self, me, code):
        assert me.client.post(f"{_URL}/mfa", json={"mfa_code": code}).status_code == 422


@pytest.fixture
def health_states() -> health_ingestion_sync_state_store.HealthSyncStateStore:
    """The shared health sync's state store, over the platform state."""
    return health_ingestion_sync_state_store.HealthSyncStateStore(jasil_runtime.get_state())


class TestSyncRoutes:
    def test_a_gear_sync_is_queued_and_polls_to_its_outcome(self, committed_sessions, account, linked_me, sync_pool):
        account.gear = [garmin_factories.gear_payload("g-1")]

        response = linked_me.client.post(f"{_URL}/gear")
        body = response.json()
        sync_pool.drain()

        assert response.status_code == 202
        assert (body["kind"], body["status"]) == ("garmin_sync_gear", "queued")
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{body['id']}"
        assert linked_me.client.get(response.headers["Content-Location"]).json()["status"] == "succeeded"

    def test_a_second_gear_sync_while_one_is_pending_is_a_conflict(self, linked_me, blocked_pool, monkeypatch):
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(3))

        first = linked_me.client.post(f"{_URL}/gear")
        second = linked_me.client.post(f"{_URL}/gear")

        assert (first.status_code, second.status_code) == (202, 409)

    def test_a_gear_sync_of_a_key_linked_account_is_a_conflict(self, sign_in, key_linked, sync_states, personal_api):
        response = sign_in(key_linked).client.post(f"{_URL}/gear")

        assert response.status_code == 409
        assert sync_states.get(key_linked.id, garmin_constants.SyncKind.GEAR) is None
        assert personal_api.requests == []

    def test_a_health_sync_is_queued_and_names_its_job(self, linked_me):
        day = _today().isoformat()

        response = linked_me.client.post(f"{_URL}/health", params={"start_date": day, "end_date": day})

        body = response.json()
        assert response.status_code == 202
        assert (body["kind"], body["provider"], body["recent"]) == ("health_sync", "garmin", False)
        assert body["status"] == "queued"
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{body['id']}"
        assert (body["start_date"], body["end_date"]) == (day, day)
        polled = linked_me.client.get(response.headers["Content-Location"]).json()
        assert (polled["start_date"], polled["end_date"]) == (day, day)

    def test_a_health_sync_waiting_for_a_rate_limit_reads_with_when_it_runs_again(self, linked_me, health_states):
        job = health_states.begin(linked_me.user.id, "garmin.range", conflict="busy")
        retry_at = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=15)
        health_states.defer(
            linked_me.user.id,
            "garmin.range",
            job_id=job.id,
            retry_at=retry_at,
            now=platform_clock().now(),
        )

        response = linked_me.client.get(f"{core_config.ROOT_PATH}/jobs/{job.id}")

        assert response.status_code == 200
        body = response.json()
        assert (body["kind"], body["status"], body["error_code"]) == ("health_sync", "queued", None)
        assert datetime.fromisoformat(body["retry_after"]) == retry_at

    def test_the_scheduled_recent_pull_reads_as_a_recent_one(self, linked_me, health_states):
        job = health_states.begin(linked_me.user.id, "garmin.recent", conflict="busy")

        response = linked_me.client.get(f"{core_config.ROOT_PATH}/jobs/{job.id}")

        assert response.status_code == 200
        assert (response.json()["kind"], response.json()["recent"]) == ("health_sync", True)
        assert response.json()["retry_after"] is None
        assert (response.json()["start_date"], response.json()["end_date"]) == (None, None)

    def test_a_reversed_health_range_is_a_validation_error(self, linked_me):
        today = _today()

        response = linked_me.client.post(
            f"{_URL}/health",
            params={"start_date": today.isoformat(), "end_date": (today - timedelta(days=1)).isoformat()},
        )

        assert response.status_code == 422

    def test_a_health_range_starting_before_the_floor_date_is_refused_and_nothing_is_queued(
        self, linked_me, health_states
    ):
        before_the_floor = core_sync_runner.EARLIEST_SYNC_DATE - timedelta(days=1)

        response = linked_me.client.post(
            f"{_URL}/health", params={"start_date": before_the_floor.isoformat(), "end_date": _today().isoformat()}
        )

        assert response.status_code == 400
        assert health_states.get(linked_me.user.id, "garmin.range") is None

    def test_a_multi_year_health_range_is_queued(self, linked_me):
        today = _today()

        response = linked_me.client.post(
            f"{_URL}/health",
            params={"start_date": (today - timedelta(days=5 * 366)).isoformat(), "end_date": today.isoformat()},
        )

        assert response.status_code == 202

    def test_an_activities_range_ending_in_the_future_is_refused(self, linked_me):
        tomorrow = (_today() + timedelta(days=1)).isoformat()

        response = linked_me.client.post(f"{_URL}/activities", params={"start_date": tomorrow, "end_date": tomorrow})

        assert response.status_code == 400

    def test_a_second_open_activities_range_is_a_conflict_naming_the_open_job(self, linked_me, committed_sessions):
        today = _today()
        with committed_sessions() as db:
            open_range = stage_job(
                db,
                linked_me.user.id,
                kind=activity_ingestion_constants.IngestionJobKind.REFRESH,
                provider=garmin_constants.PROVIDER_NAME,
                window_start=datetime.now(UTC) - timedelta(days=9),
                window_end=datetime.now(UTC),
            )
            db.commit()

        response = linked_me.client.post(
            f"{_URL}/activities",
            params={
                "start_date": (today - timedelta(days=3)).isoformat(),
                "end_date": (today - timedelta(days=1)).isoformat(),
            },
        )

        assert response.status_code == 409, response.text
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{open_range.id}"
        assert response.json()["job_id"] == str(open_range.id)

    def test_the_status_routes_are_gone(self, linked_me):
        assert linked_me.client.get(f"{_URL}/link/status").status_code in (404, 405)
        assert linked_me.client.get(f"{_URL}/sync/gear").status_code in (404, 405)


class TestUnlink:
    def test_unlinking_clears_the_token_and_gear_sync_and_is_audited(self, committed_sessions, make_linked, sign_in):
        user = make_linked(sync_gear=True)
        me = sign_in(user)

        response = me.client.post(f"{_URL}/unlink", json=_STEP_UP)

        assert response.status_code == 204
        assert response.content == b""
        assert stored_token(committed_sessions, user.id) is None
        with committed_sessions() as db:
            row = db.scalars(select(garmin_models.GarminLinks).filter_by(user_id=user.id)).one()
            assert row.sync_gear is False
        [audited] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_UNLINK)
        assert (audited.target_id, audited.target_owner_id) == (str(user.id), str(user.id))

    def test_a_wrong_password_unlinks_nothing(self, committed_sessions, linked, sign_in):
        me = sign_in(linked)

        response = me.client.post(f"{_URL}/unlink", json={"step_up": {"current_password": "not-the-password"}})

        assert response.status_code in (401, 403)
        assert stored_token(committed_sessions, linked.id) is not None
        assert audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_UNLINK) == []

    def test_unlinking_needs_a_step_up_body_and_the_delete_route_is_gone(self, committed_sessions, linked, sign_in):
        me = sign_in(linked)

        assert me.client.post(f"{_URL}/unlink", json={}).status_code == 422
        assert me.client.delete(f"{_URL}/link").status_code == 405
        assert stored_token(committed_sessions, linked.id) is not None
