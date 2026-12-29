"""Linking a Garmin Connect account: the background login, the MFA hand-off, the stored token and its audit rows."""

import time
import uuid

import garminconnect
import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select

import core.attempt_state as core_attempt_state
import core.cryptography as core_cryptography
import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.schema as auth_schema
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.integration_service as garmin_integration
import modules.integrations.garmin.link_service as garmin_link_service
import modules.integrations.garmin.link_state_store as garmin_link_state_store
import modules.integrations.garmin.models as garmin_models
import modules.integrations.garmin.schema as garmin_schema
from tests._factories import garmin as garmin_factories
from tests._factories.tokens import audit_rows
from tests.integrations.garmin.conftest import stored_access_token, stored_token

Status = core_job_status.JobState
Failure = garmin_constants.LinkFailure

_STEP_UP = auth_schema.StepUpVerification(current_password="pw")
_LOGIN = garmin_schema.GarminLogin(username="me@example.com", password="pw-secret", step_up=_STEP_UP)
_KEY_LINK = garmin_schema.GarminApiKeyLink(api_key=SecretStr(garmin_factories.API_KEY), step_up=_STEP_UP)


def _accept(step_up, action) -> None:
    """A step-up verifier that accepts every step-up."""


def _start_link(user_id, mfa_codes, link_states, *, verify=_accept):
    """Start a password link with a step-up verifier and a session of its own."""
    with core_database.SessionLocal() as db:
        return garmin_link_service.start_link(user_id, _LOGIN, verify, mfa_codes, link_states, db)


def _start_key_link(user_id, link_states, *, verify=_accept):
    """Start a personal API key link with a step-up verifier and a session of its own."""
    with core_database.SessionLocal() as db:
        return garmin_link_service.start_api_key_link(user_id, _KEY_LINK, verify, link_states, db)


def _link(user, mfa_codes, link_states, *, is_cn: bool = False) -> uuid.UUID:
    """Run a link attempt on this thread, as the login pool would, and return its job id."""
    job = link_states.begin(user.id, conflict="busy")
    garmin_link_service.link_garminconnect(user.id, job.id, "me@example.com", "pw", mfa_codes, link_states, is_cn)
    return job.id


def _link_with_key(user, link_states, *, is_cn: bool = False) -> uuid.UUID:
    """Run a personal API key link on this thread, as the login pool would, and return its job id."""
    job = link_states.begin(user.id, conflict="busy")
    garmin_link_service.link_with_api_key(user.id, job.id, SecretStr(garmin_factories.API_KEY), link_states, is_cn)
    return job.id


def _sync_gear(sessions, user_id: uuid.UUID) -> bool:
    with sessions() as db:
        return db.scalars(
            select(garmin_models.GarminLinks.sync_gear).where(garmin_models.GarminLinks.user_id == user_id)
        ).one()


def _job_hints(hints, kind: str = "garmin_link") -> list[dict]:
    return [hint for _, hint in hints if hint.get("kind") == kind]


class TestSuccessfulLink:
    def test_the_token_is_stored_encrypted_and_the_attempt_succeeds(
        self, committed_sessions, account, unlinked, mfa_codes, link_states
    ):
        _link(unlinked, mfa_codes, link_states)

        token = stored_token(committed_sessions, unlinked.id)
        assert token is not None
        assert token["di_token"] != "login-access"
        assert stored_access_token(committed_sessions, unlinked.id) == "login-access"
        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(status=Status.SUCCEEDED)

    def test_the_china_region_is_asked_for_and_remembered(
        self, committed_sessions, account, unlinked, mfa_codes, link_states
    ):
        _link(unlinked, mfa_codes, link_states, is_cn=True)

        assert account.clients[0].is_cn is True
        assert stored_token(committed_sessions, unlinked.id)["is_cn"] is True

    def test_a_completed_link_is_audited_and_the_password_is_nowhere_in_it(
        self, committed_sessions, account, unlinked, mfa_codes, link_states
    ):
        _link(unlinked, mfa_codes, link_states)

        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert (row.outcome, row.target_type, row.target_id, row.target_owner_id, row.details) == (
            "success",
            "user",
            str(unlinked.id),
            str(unlinked.id),
            {"reason": None, "method": "password"},
        )

    def test_a_completed_link_queues_the_recent_health_history(
        self, account, unlinked, mfa_codes, link_states, queued_health
    ):
        _link(unlinked, mfa_codes, link_states)

        [(payload, _states)] = queued_health.jobs
        assert (payload.user_id, payload.provider, payload.recent) == (unlinked.id, "garmin", False)

    def test_a_completed_link_is_announced_once(self, account, unlinked, mfa_codes, link_states, hints):
        job_id = _link(unlinked, mfa_codes, link_states)

        finished = [hint for hint in _job_hints(hints) if hint["job_id"] == str(job_id)]
        assert len(finished) == 1


class TestRefusedLink:
    @pytest.mark.parametrize(
        ("error", "reason"),
        [
            (garminconnect.GarminConnectAuthenticationError("no"), Failure.INVALID_CREDENTIALS),
            (garminconnect.GarminConnectTooManyRequestsError("slow down"), Failure.TOO_MANY_REQUESTS),
        ],
    )
    def test_a_refusal_is_recorded_stores_nothing_and_is_audited_with_its_reason_only(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, error, reason
    ):
        def refuse(_garmin):
            raise error

        account.login_script = refuse

        _link(unlinked, mfa_codes, link_states)

        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(
            status=Status.FAILED, error_code=reason
        )
        assert stored_token(committed_sessions, unlinked.id) is None
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert (row.outcome, row.target_owner_id, row.details) == (
            "failure",
            str(unlinked.id),
            {"reason": reason.value, "method": "password"},
        )

    def test_a_login_that_returns_no_token_is_a_credentials_failure(
        self, committed_sessions, account, unlinked, mfa_codes, link_states
    ):
        account.login_script = lambda garmin: None

        _link(unlinked, mfa_codes, link_states)

        assert link_states.get(unlinked.id).error_code == Failure.INVALID_CREDENTIALS
        assert stored_token(committed_sessions, unlinked.id) is None
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert row.details == {"reason": "invalid_credentials", "method": "password"}

    @pytest.mark.parametrize(
        "error",
        [garminconnect.GarminConnectConnectionError("down"), RuntimeError("boom"), TypeError("not an mfa problem")],
    )
    def test_an_internal_error_is_recorded_without_an_audit_row(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, error
    ):
        def fail(_garmin):
            raise error

        account.login_script = fail

        _link(unlinked, mfa_codes, link_states)

        assert link_states.get(unlinked.id).error_code == Failure.INTERNAL
        assert audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK) == []

    def test_a_failed_link_is_announced(self, account, unlinked, mfa_codes, link_states, hints):
        account.login_script = lambda garmin: (_ for _ in ()).throw(RuntimeError("boom"))

        job_id = _link(unlinked, mfa_codes, link_states)

        assert [hint for hint in _job_hints(hints) if hint["job_id"] == str(job_id)]


class TestApiKeyLink:
    def test_the_key_is_stored_encrypted_and_the_attempt_succeeds(
        self, committed_sessions, unlinked, personal_api, link_states
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        _link_with_key(unlinked, link_states)

        token = stored_token(committed_sessions, unlinked.id)
        assert token is not None
        assert (token.keys(), token["method"], token["is_cn"]) == (
            {"method", "api_key", "is_cn"},
            "personal_api_key",
            False,
        )
        assert token["api_key"] != garmin_factories.API_KEY
        assert core_cryptography.decrypt_token_fernet(token["api_key"]) == garmin_factories.API_KEY
        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(status=Status.SUCCEEDED)
        [exchange] = personal_api.calls("POST")
        assert exchange["headers"]["Authorization"] == f"ApiKey {garmin_factories.API_KEY}"
        assert exchange["url"].startswith(garmin_constants.PERSONAL_API_HOST)
        assert personal_api.calls("GET") == []

    def test_the_china_region_is_asked_for_and_remembered(
        self, committed_sessions, unlinked, personal_api, link_states
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        _link_with_key(unlinked, link_states, is_cn=True)

        assert personal_api.calls("POST")[0]["url"].startswith(garmin_constants.PERSONAL_API_HOST_CN)
        assert stored_token(committed_sessions, unlinked.id)["is_cn"] is True

    def test_a_password_link_with_gear_sync_on_switched_to_a_key_turns_gear_sync_off(
        self, committed_sessions, make_linked, personal_api, link_states
    ):
        user = make_linked(sync_gear=True)
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        _link_with_key(user, link_states)

        assert stored_token(committed_sessions, user.id)["method"] == "personal_api_key"
        assert _sync_gear(committed_sessions, user.id) is False

    def test_a_password_relink_keeps_the_gear_sync_setting(
        self, committed_sessions, account, make_linked, mfa_codes, link_states
    ):
        user = make_linked(sync_gear=True)

        _link(user, mfa_codes, link_states)

        assert stored_access_token(committed_sessions, user.id) == "login-access"
        assert _sync_gear(committed_sessions, user.id) is True

    def test_the_key_is_exchanged_with_no_database_connection_checked_out(self, unlinked, personal_api, link_states):
        checked_out: list[int] = []
        personal_api.on_request = lambda _method: checked_out.append(core_database.engine.pool.checkedout())
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        _link_with_key(unlinked, link_states)

        assert checked_out == [0]

    @pytest.mark.parametrize(
        "answer", [httpx2.Response(200, text="token"), httpx2.Response(401), httpx2.Response(500)], ids=str
    )
    def test_the_http_client_is_closed_whatever_the_outcome(
        self, unlinked, personal_api, link_states, monkeypatch, answer
    ):
        closed: list[httpx2.Client] = []
        close = httpx2.Client.close

        def recording_close(http: httpx2.Client) -> None:
            closed.append(http)
            close(http)

        monkeypatch.setattr(httpx2.Client, "close", recording_close)
        personal_api.exchanges = [answer]

        _link_with_key(unlinked, link_states)

        assert len(closed) == 1
        assert closed[0].is_closed

    def test_a_completed_key_link_is_audited_with_its_method_only(
        self, committed_sessions, unlinked, personal_api, link_states, caplog
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        with caplog.at_level("DEBUG"):
            _link_with_key(unlinked, link_states)

        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert (row.outcome, row.target_type, row.target_id, row.target_owner_id, row.details) == (
            "success",
            "user",
            str(unlinked.id),
            str(unlinked.id),
            {"reason": None, "method": "personal_api_key"},
        )
        assert garmin_factories.API_KEY not in caplog.text

    @pytest.mark.parametrize(
        ("status", "reason"),
        [
            (400, Failure.INVALID_API_KEY),
            (401, Failure.INVALID_API_KEY),
            (403, Failure.INVALID_API_KEY),
            (404, Failure.INVALID_API_KEY),
            (429, Failure.TOO_MANY_REQUESTS),
        ],
    )
    def test_a_refusal_is_recorded_stores_nothing_and_is_audited_with_its_reason_only(
        self, committed_sessions, unlinked, personal_api, link_states, caplog, status, reason
    ):
        personal_api.exchanges = [httpx2.Response(status)]

        with caplog.at_level("DEBUG"):
            _link_with_key(unlinked, link_states)

        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(
            status=Status.FAILED, error_code=reason
        )
        assert stored_token(committed_sessions, unlinked.id) is None
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert (row.outcome, row.target_owner_id, row.details) == (
            "failure",
            str(unlinked.id),
            {"reason": reason.value, "method": "personal_api_key"},
        )
        assert garmin_factories.API_KEY not in caplog.text

    @pytest.mark.parametrize(
        "answer",
        [httpx2.Response(500), httpx2.ConnectError("down"), httpx2.Response(200, text="  \n")],
        ids=["server-error", "unreachable", "no-token"],
    )
    def test_an_internal_error_is_logged_without_the_key_and_recorded_without_an_audit_row(
        self, committed_sessions, unlinked, personal_api, link_states, caplog, answer
    ):
        personal_api.exchanges = [answer]

        with caplog.at_level("DEBUG"):
            _link_with_key(unlinked, link_states)

        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(
            status=Status.FAILED, error_code=Failure.INTERNAL
        )
        assert stored_token(committed_sessions, unlinked.id) is None
        assert audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK) == []
        [record] = [r for r in caplog.records if r.getMessage() == "Internal error while linking Garmin Connect"]
        assert record.exc_info is not None
        rendered = caplog.text + "".join(core_logger.JsonFormatter().format(r) for r in caplog.records)
        assert garmin_factories.API_KEY not in rendered


class TestStartApiKeyLink:
    def test_the_exchange_runs_on_the_pool_and_the_outcome_is_recorded(
        self, committed_sessions, unlinked, personal_api, link_states, link_pool
    ):
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        started = _start_key_link(unlinked.id, link_states)
        link_pool.drain()

        assert (started.kind, started.status) == ("garmin_link", Status.RUNNING)
        assert link_states.current_job(unlinked.id).id == started.id
        assert link_states.get(unlinked.id).status == Status.SUCCEEDED
        assert stored_token(committed_sessions, unlinked.id)["method"] == "personal_api_key"

    def test_a_link_while_another_runs_is_a_conflict(
        self, unlinked, personal_api, mfa_codes, link_states, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", blocked_pool(2))
        personal_api.on_request = lambda _method: blocked_pool.release.wait(10)
        personal_api.exchanges = [httpx2.Response(200, text="token")]
        _start_key_link(unlinked.id, link_states)

        with pytest.raises(core_exceptions.ConflictError):
            _start_key_link(unlinked.id, link_states)
        with pytest.raises(core_exceptions.ConflictError):
            _start_link(unlinked.id, mfa_codes, link_states)

    def test_a_link_beyond_the_capacity_is_refused_and_leaves_no_attempt_behind(
        self, make_linked, personal_api, link_states, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", blocked_pool(core_sync_runner.MAX_CONCURRENT_LINKS))
        personal_api.on_request = lambda _method: blocked_pool.release.wait(10)
        users = [make_linked() for _ in range(core_sync_runner.MAX_CONCURRENT_LINKS + 1)]
        personal_api.exchanges = [httpx2.Response(200, text="token") for _ in users]
        for user in users[:-1]:
            _start_key_link(user.id, link_states)

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            _start_key_link(users[-1].id, link_states)

        assert link_states.get(users[-1].id) is None


class TestMfaHandOff:
    def test_the_prompt_is_shared_state_and_the_submitted_code_reaches_the_login(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, monkeypatch
    ):
        seen_while_waiting: list[bool] = []
        received: list[str] = []

        def user_types_the_code(_seconds):
            seen_while_waiting.append(link_states.get(unlinked.id).mfa_required)
            garmin_link_service.submit_mfa_code(unlinked.id, "123456", mfa_codes, link_states)

        def login(garmin):
            received.append(garmin.prompt_mfa())
            garmin.client.di_token = "mfa-access"
            garmin.client.di_refresh_token = "mfa-refresh"

        account.login_script = login
        monkeypatch.setattr(time, "sleep", user_types_the_code)

        _link(unlinked, mfa_codes, link_states)

        assert received == ["123456"]
        assert seen_while_waiting == [True]
        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(status=Status.SUCCEEDED)
        assert stored_access_token(committed_sessions, unlinked.id) == "mfa-access"
        assert mfa_codes.get_code(unlinked.id) is None

    def test_a_rejection_after_the_prompt_is_an_incorrect_code(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, monkeypatch
    ):
        def user_types_the_code(_seconds):
            garmin_link_service.submit_mfa_code(unlinked.id, "000000", mfa_codes, link_states)

        def login(garmin):
            garmin.prompt_mfa()
            raise garminconnect.GarminConnectAuthenticationError("MFA verification failed")

        account.login_script = login
        monkeypatch.setattr(time, "sleep", user_types_the_code)

        _link(unlinked, mfa_codes, link_states)

        assert link_states.get(unlinked.id).error_code == Failure.INCORRECT_MFA
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert row.details == {"reason": "incorrect_mfa", "method": "password"}

    def test_a_code_that_never_arrives_fails_without_reaching_garmin(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, monkeypatch, no_waiting
    ):
        monkeypatch.setattr(garmin_constants, "MFA_WAIT_SECONDS", 2)
        sent: list[str] = []
        account.login_script = lambda garmin: sent.append(garmin.prompt_mfa())

        _link(unlinked, mfa_codes, link_states)

        assert sent == []
        assert no_waiting == [1, 1]
        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(
            status=Status.FAILED, error_code=Failure.INCORRECT_MFA
        )
        assert stored_token(committed_sessions, unlinked.id) is None
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert row.details == {"reason": "incorrect_mfa", "method": "password"}

    def test_an_mfa_timeout_is_an_incorrect_code_through_the_librarys_login_wrapping(
        self, committed_sessions, unlinked, mfa_codes, link_states, monkeypatch, no_waiting
    ):
        def client_login(_self, _email, _password, prompt_mfa=None, **_kwargs):
            prompt_mfa()

        # The real Garmin.login runs, so its final handler rewraps the timeout as a connection error.
        monkeypatch.setattr(garminconnect.client.Client, "login", client_login)
        monkeypatch.setattr(garmin_constants, "MFA_WAIT_SECONDS", 1)

        _link(unlinked, mfa_codes, link_states)

        assert link_states.get(unlinked.id) == garmin_link_state_store.LinkState(
            status=Status.FAILED, error_code=Failure.INCORRECT_MFA
        )
        [row] = audit_rows(committed_sessions, garmin_audit_actions.ACCOUNT_LINK)
        assert row.details == {"reason": "incorrect_mfa", "method": "password"}

    def test_a_stale_code_does_not_answer_the_prompt_and_is_cleared(self, account, unlinked, mfa_codes, link_states):
        mfa_codes.add_code(unlinked.id, "stale")
        seen: list[str | None] = []

        def login(garmin):
            seen.append(mfa_codes.get_code(unlinked.id))
            raise RuntimeError("boom")

        account.login_script = login

        _link(unlinked, mfa_codes, link_states)

        assert seen == [None]
        assert mfa_codes.get_code(unlinked.id) is None

    def test_asking_for_the_code_is_announced(self, account, unlinked, mfa_codes, link_states, hints, monkeypatch):
        monkeypatch.setattr(
            time, "sleep", lambda _s: garmin_link_service.submit_mfa_code(unlinked.id, "123456", mfa_codes, link_states)
        )
        account.login_script = lambda garmin: garmin.prompt_mfa()

        job_id = _link(unlinked, mfa_codes, link_states)

        assert len([hint for hint in _job_hints(hints) if hint["job_id"] == str(job_id)]) == 2


class TestSubmitMfaCode:
    def test_a_code_is_taken_while_the_login_waits_for_it(self, unlinked, mfa_codes, link_states):
        job = link_states.begin(unlinked.id, conflict="busy")
        link_states.set_status(unlinked.id, job.id, Status.RUNNING, mfa_required=True)

        garmin_link_service.submit_mfa_code(unlinked.id, "123456", mfa_codes, link_states)

        assert mfa_codes.get_code(unlinked.id) == "123456"

    def test_a_code_with_no_login_waiting_is_a_conflict(self, unlinked, mfa_codes, link_states):
        link_states.begin(unlinked.id, conflict="busy")

        with pytest.raises(core_exceptions.ConflictError):
            garmin_link_service.submit_mfa_code(unlinked.id, "123456", mfa_codes, link_states)

        assert mfa_codes.get_code(unlinked.id) is None


class TestStartLink:
    def test_the_login_runs_on_the_pool_and_the_outcome_is_recorded(
        self, committed_sessions, account, unlinked, mfa_codes, link_states, link_pool
    ):
        started = _start_link(unlinked.id, mfa_codes, link_states)
        link_pool.drain()

        assert (started.kind, started.status) == ("garmin_link", Status.RUNNING)
        assert link_states.current_job(unlinked.id).id == started.id
        assert link_states.get(unlinked.id).status == Status.SUCCEEDED
        assert stored_access_token(committed_sessions, unlinked.id) == "login-access"
        assert (account.clients[0].email, account.clients[0].password) == ("me@example.com", "pw-secret")

    def test_a_link_beyond_the_capacity_is_refused_and_leaves_no_attempt_behind(
        self, committed_sessions, account, make_linked, mfa_codes, link_states, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", blocked_pool(core_sync_runner.MAX_CONCURRENT_LINKS))
        account.login_script = lambda garmin: blocked_pool.release.wait(10)
        users = [make_linked() for _ in range(core_sync_runner.MAX_CONCURRENT_LINKS + 1)]
        for user in users[:-1]:
            _start_link(user.id, mfa_codes, link_states)

        with pytest.raises(core_exceptions.ServiceUnavailableError):
            _start_link(users[-1].id, mfa_codes, link_states)

        assert link_states.get(users[-1].id) is None

    def test_a_refused_duplicate_link_takes_no_capacity(
        self, account, make_linked, mfa_codes, link_states, blocked_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", blocked_pool(2))
        account.login_script = lambda garmin: blocked_pool.release.wait(10)
        first, second = make_linked(), make_linked()
        _start_link(first.id, mfa_codes, link_states)
        for _ in range(3):
            with pytest.raises(core_exceptions.ConflictError):
                _start_link(first.id, mfa_codes, link_states)

        assert _start_link(second.id, mfa_codes, link_states).status == Status.RUNNING

    def test_a_link_that_cannot_start_releases_its_claim(
        self, unlinked, mfa_codes, link_states, closed_pool, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", closed_pool)
        with pytest.raises(RuntimeError):
            _start_link(unlinked.id, mfa_codes, link_states)

        link_states.begin(unlinked.id, conflict="busy")


class TestLinkStepUp:
    @pytest.mark.parametrize("by_key", [False, True], ids=["password", "api-key"])
    def test_the_step_up_is_verified_for_the_link_action_before_the_attempt_is_claimed(
        self, by_key, unlinked, mfa_codes, link_states, link_pool, personal_api
    ):
        asked: list[tuple[object, object, object]] = []
        personal_api.exchanges = [httpx2.Response(200, text="token")]

        def verify(step_up, action):
            asked.append((step_up, action, link_states.get(unlinked.id)))

        if by_key:
            _start_key_link(unlinked.id, link_states, verify=verify)
        else:
            _start_link(unlinked.id, mfa_codes, link_states, verify=verify)
        link_pool.drain()

        assert asked == [(_STEP_UP, identity_providers_constants.StepUpAction.GARMIN_LINK, None)]

    @pytest.mark.parametrize("by_key", [False, True], ids=["password", "api-key"])
    def test_a_refused_step_up_asks_the_pool_for_nothing_and_claims_nothing(
        self, by_key, unlinked, mfa_codes, link_states, monkeypatch
    ):
        monkeypatch.setattr(garmin_link_service, "_link_pool", object())

        def refuse(step_up, action):
            raise core_exceptions.StepUpFailedError("no")

        with pytest.raises(core_exceptions.StepUpFailedError):
            if by_key:
                _start_key_link(unlinked.id, link_states, verify=refuse)
            else:
                _start_link(unlinked.id, mfa_codes, link_states, verify=refuse)

        assert link_states.get(unlinked.id) is None

    def test_the_step_up_is_committed_before_the_attempt_starts(self, unlinked, link_states, link_pool):
        committed: list[bool] = []

        class Session:
            def commit(self) -> None:
                committed.append(True)

        garmin_link_service.start_api_key_link(unlinked.id, _KEY_LINK, _accept, link_states, Session())
        link_pool.drain()

        assert committed == [True]


class TestReadLinkJob:
    def test_a_job_reads_with_its_id_kind_and_progress(self, unlinked, link_states):
        import jasil.runtime as jasil_runtime

        job = link_states.begin(unlinked.id, conflict="busy")
        link_states.set_status(unlinked.id, job.id, Status.RUNNING, mfa_required=True)

        read = garmin_integration.read_link_job(job, jasil_runtime.get_state())

        assert (read.id, read.kind, read.status, read.mfa_required) == (job.id, "garmin_link", Status.RUNNING, True)

    def test_an_earlier_job_reads_as_gone_once_the_user_links_again(self, unlinked, link_states):
        import jasil.runtime as jasil_runtime

        first = link_states.begin(unlinked.id, conflict="busy")
        link_states.set_status(unlinked.id, first.id, Status.FAILED, Failure.INVALID_CREDENTIALS)
        second = link_states.begin(unlinked.id, conflict="busy")
        state = jasil_runtime.get_state()

        assert garmin_integration.read_link_job(first, state) is None
        assert garmin_integration.read_link_job(second, state).id == second.id

    def test_an_expired_job_reads_as_gone(self, unlinked, link_states):
        import jasil.runtime as jasil_runtime

        state = jasil_runtime.get_state()
        job = link_states.begin(unlinked.id, conflict="busy")
        link_states.release(unlinked.id)
        state.delete(core_attempt_state.key("garmin", "link:state", str(unlinked.id)))

        assert garmin_integration.read_link_job(job, state) is None
