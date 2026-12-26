"""The API waits for the upgrade of the stored data: refused with 503 while it runs, its progress public."""

import dataclasses

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

import core.config as core_config
import core.exceptions as core_exceptions
import migrations.activity_reprocess as reprocess_job
import migrations.models as migrations_models
import migrations.track_overviews as overviews_job
import migrations.upgrade_middleware as upgrade_middleware
import migrations.upgrade_service as upgrade_service
from tests._factories.activities import make_activity
from tests._factories.users import make_user

_PROBLEM = "urn:endurain:error:upgrade-in-progress"
_API = core_config.ROOT_PATH


def _set_executed(committed_sessions: sessionmaker[Session], **executed: bool) -> None:
    """Mark the reprocess and the track overview rows executed or pending, as ``reprocess=`` and ``overviews=`` say.

    The reprocess closes the API; the track overview walk, which does not, stands for any other walk.
    """
    ids = {"reprocess": reprocess_job.MIGRATION_ID, "overviews": overviews_job.MIGRATION_ID}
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
        f"{_API}/health/live",
        f"{_API}/health/ready",
        f"{_API}/public/upgrade",
        f"{_API}/public/client-config",
        "/settings",
        "/index.html",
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

    @pytest.mark.parametrize(
        "path", ["/about", "/health", "/health/live", "/health/ready", "/public/client-config", "/public/upgrade"]
    )
    def test_the_version_the_probes_the_client_config_and_the_upgrade_status_answer(self, gated, path):
        assert gated.get(f"{_API}{path}").status_code == 200

    @pytest.mark.parametrize("path", ["/settings", "/index.html"])
    def test_the_frontend_is_served(self, gated, path):
        assert gated.get(path).status_code == 200


class TestOnceTheUpgradeIsDone:
    def test_an_api_request_passes(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True)

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_the_database_is_not_read_again(self, gated, committed_sessions, monkeypatch):
        _set_executed(committed_sessions, reprocess=True)
        assert gated.get(f"{_API}/activities").status_code == 200

        def read() -> bool:
            raise AssertionError("the gate read the database after it saw the upgrade done")

        monkeypatch.setattr(upgrade_service, "is_in_progress", read)

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_an_activity_restored_below_the_analysis_version_does_not_close_the_api(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True)
        with committed_sessions() as db:
            make_activity(db, make_user(db).id)
            db.commit()

        assert gated.get(f"{_API}/activities").status_code == 200


class TestTheProductionApplication:
    def test_refuses_an_api_request_with_the_request_id_and_the_cors_headers_while_the_upgrade_runs(
        self, client, committed_sessions
    ):
        _set_executed(committed_sessions, reprocess=False)
        origin = core_config.settings.ENDURAIN_HOST

        response = client.get(f"{_API}/users", headers={"Origin": origin})

        _assert_refused(response)
        assert response.headers["x-request-id"]
        assert response.headers["access-control-allow-origin"] == origin


class TestTheUpgradeStatus:
    def test_reports_the_reprocess_with_the_activities_it_has_left(self, client, committed_sessions):
        _set_executed(committed_sessions, reprocess=False)
        with committed_sessions() as db:
            user = make_user(db)
            make_activity(db, user.id)
            make_activity(db, user.id)
            db.commit()

        response = client.get(f"{_API}/public/upgrade")

        assert response.status_code == 200
        assert response.json() == {"in_progress": True, "step": "activity_reprocess", "remaining": 2}

    def test_reports_nothing_in_progress_once_the_upgrade_is_done(self, client):
        response = client.get(f"{_API}/public/upgrade")

        assert response.json() == {"in_progress": False, "step": None, "remaining": None}


class TestWhichWalksCloseTheAPI:
    def test_a_pending_walk_that_is_not_listed_leaves_the_api_open(self, gated, committed_sessions):
        _set_executed(committed_sessions, reprocess=True, overviews=False)

        assert gated.get(f"{_API}/activities").status_code == 200

    def test_the_status_names_the_first_pending_listed_walk_and_what_it_says_it_has_left(
        self, client, committed_sessions, monkeypatch
    ):
        _set_executed(committed_sessions, reprocess=True, overviews=False)
        other = dataclasses.replace(overviews_job.WALK, name="other_walk", remaining=lambda _state: 7)
        monkeypatch.setattr(upgrade_service, "WALKS_CLOSING_THE_API", (reprocess_job.WALK, other))

        response = client.get(f"{_API}/public/upgrade")

        assert response.json() == {"in_progress": True, "step": "other_walk", "remaining": 7}
