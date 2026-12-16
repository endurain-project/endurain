"""The API waits for the v0.22 upgrade of the stored data: refused with 503 while it runs, its progress public."""

import dataclasses

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

import core.config as core_config
import core.exceptions as core_exceptions
import migrations.activity_merge as merge_job
import migrations.activity_reprocess as reprocess_job
import migrations.models as migrations_models
import migrations.upgrade_middleware as upgrade_middleware
import migrations.upgrade_service as upgrade_service
from tests._factories.activities import make_activity
from tests._factories.users import make_user

_PROBLEM = "urn:endurain:error:upgrade-in-progress"
_API = core_config.ROOT_PATH


def _set_executed(committed_sessions: sessionmaker[Session], **executed: bool) -> None:
    """Mark the reprocess and the merge rows executed or pending, as ``reprocess=`` and ``merge=`` say."""
    ids = {"reprocess": reprocess_job.MIGRATION_ID, "merge": merge_job.MIGRATION_ID}
    with committed_sessions() as db:
        for name, value in executed.items():
            db.get(migrations_models.Migration, ids[name]).executed = value
        db.commit()


@pytest.fixture
def gated(committed_sessions) -> TestClient:
    """An application behind the gate, with an API route, the routes it leaves open and frontend paths."""
    app = FastAPI()
    core_exceptions.register_exception_handlers(app)
    app.add_middleware(upgrade_middleware.UpgradeGateMiddleware)
    paths = (
        f"{_API}/activities",
        f"{_API}/about",
        f"{_API}/health",
        f"{_API}/public/upgrade",
        "/settings",
        "/env.js",
    )
    for path in paths:
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET", "POST"])
    return TestClient(app)


def _assert_refused(response) -> None:
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["type"] == _PROBLEM
    assert int(response.headers["retry-after"]) > 0


@pytest.mark.usefixtures("upgrade_pending")
class TestWhileTheUpgradeRuns:
    @pytest.mark.parametrize("method", ["GET", "POST"])
    def test_an_api_request_is_refused_with_503_retry_after_and_the_problem_type(self, gated, method):
        _assert_refused(gated.request(method, f"{_API}/activities"))

    def test_an_api_request_is_refused_while_only_the_merge_is_pending(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True)

        _assert_refused(gated.get(f"{_API}/activities"))

    @pytest.mark.parametrize("path", [f"{_API}/about", f"{_API}/health", f"{_API}/public/upgrade"])
    def test_the_version_the_liveness_probe_and_the_upgrade_status_answer(self, gated, path):
        assert gated.get(path).status_code == 200

    @pytest.mark.parametrize("path", ["/settings", "/env.js"])
    def test_the_frontend_is_served(self, gated, path):
        assert gated.get(path).status_code == 200


class TestOnceTheUpgradeIsDone:
    def test_an_api_request_passes(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True, merge=True)

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_the_database_is_not_read_again(self, gated, committed_sessions, monkeypatch):
        _set_executed(committed_sessions, reprocess=True, merge=True)
        assert gated.get(f"{_API}/activities").status_code == 200

        def read() -> bool:
            raise AssertionError("the gate read the database after it saw the upgrade done")

        monkeypatch.setattr(upgrade_service, "is_in_progress", read)

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_an_activity_restored_below_the_analysis_version_does_not_close_the_api(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True, merge=True)
        with committed_sessions() as db:
            make_activity(db, make_user(db).id)
            db.commit()

        assert gated.get(f"{_API}/activities").status_code == 200


class TestTheProductionApplication:
    def test_refuses_an_api_request_with_the_request_id_and_the_cors_headers_while_the_upgrade_runs(
        self, client, committed_sessions
    ):
        _set_executed(committed_sessions, reprocess=True, merge=False)
        origin = core_config.settings.ENDURAIN_HOST

        response = client.get(f"{_API}/users", headers={"Origin": origin})

        _assert_refused(response)
        assert response.headers["x-request-id"]
        assert response.headers["access-control-allow-origin"] == origin


class TestTheUpgradeStatus:
    def test_reports_the_reprocess_with_the_activities_it_has_left(self, client, committed_sessions):
        _set_executed(committed_sessions, reprocess=False, merge=False)
        with committed_sessions() as db:
            user = make_user(db)
            make_activity(db, user.id)
            make_activity(db, user.id)
            db.commit()

        response = client.get(f"{_API}/public/upgrade")

        assert response.status_code == 200
        assert response.json() == {"in_progress": True, "step": "activity_reprocess", "remaining": 2}

    def test_reports_the_merge_with_the_users_it_has_left(self, client, committed_sessions):
        _set_executed(committed_sessions, reprocess=True, merge=False)
        with committed_sessions() as db:
            for _ in range(2):
                make_activity(db, make_user(db).id)
            db.commit()

        response = client.get(f"{_API}/public/upgrade")

        assert response.json() == {"in_progress": True, "step": "activity_merge", "remaining": 2}

    def test_reports_nothing_in_progress_once_the_upgrade_is_done(self, client):
        response = client.get(f"{_API}/public/upgrade")

        assert response.json() == {"in_progress": False, "step": None, "remaining": None}


class TestWhichWalksCloseTheAPI:
    def test_a_pending_walk_that_is_not_listed_leaves_the_api_open(self, gated, committed_sessions, monkeypatch):
        _set_executed(committed_sessions, reprocess=False, merge=True)
        monkeypatch.setattr(upgrade_service, "WALKS_CLOSING_THE_API", (merge_job.WALK,))

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_the_status_names_the_first_pending_listed_walk_and_what_it_says_it_has_left(
        self, client, committed_sessions, monkeypatch
    ):
        _set_executed(committed_sessions, reprocess=True, merge=False)
        other = dataclasses.replace(merge_job.WALK, name="other_walk", remaining=lambda _state: 7)
        monkeypatch.setattr(upgrade_service, "WALKS_CLOSING_THE_API", (reprocess_job.WALK, other))

        response = client.get(f"{_API}/public/upgrade")

        assert response.json() == {"in_progress": True, "step": "other_walk", "remaining": 7}
