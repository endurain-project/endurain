"""Tests for what the backend does when the process starts: the real lifespan on the migrated test database."""

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import jasil.publisher as platform_publisher
import jasil.runtime as platform_runtime
import jasil.testing as jasil_testing
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import core.async_bridge as core_async_bridge
import core.config as core_config
import core.database as core_database
import core.network as core_network
import core.scheduler as core_scheduler
import migrations.startup as migrations_startup
import module_registry as runtime_module_registry
import modules.server_settings.constants as server_settings_constants
import modules.users.contributor_registry as users_contributor_registry
import modules.websocket.subscribers as websocket_subscribers
from tests._factories.server_settings import edit_server_settings
from tests._helpers import alembic_chain

#: Alembic reads ``alembic.ini`` from the working directory, which is the application directory in a deployment.
APP_DIR = Path(__file__).parents[2] / "app"
WORKER_THREAD = "durable-job-worker"


@pytest.fixture
def main(app):
    """The application module, imported by the harness under the test settings."""
    import main as main_module

    return main_module


@pytest.fixture
def fresh_process(app, monkeypatch) -> Iterator[None]:
    """A process whose startup has not run: nothing registered or published, in the application directory.

    Startup registers the audit catalog and the contributors itself, so the registrations the harness made for the
    test are cleared first. Afterwards the scheduler is stopped and emptied and the job worker is gone, so a later
    test in this worker process finds neither.
    """
    monkeypatch.chdir(APP_DIR)
    jasil_testing.reset_all()
    users_contributor_registry.clear()
    core_scheduler.stop_scheduler()
    core_scheduler.scheduler.remove_all_jobs()
    yield
    core_scheduler.stop_scheduler()
    core_scheduler.scheduler.remove_all_jobs()
    assert WORKER_THREAD not in _thread_names()


def _thread_names() -> list[str]:
    return [thread.name for thread in threading.enumerate() if thread.is_alive()]


def _job_id(description: str) -> str:
    return "endurain_" + "_".join(description.lower().split())


def _scheduled_ids() -> set[str]:
    return {job.id for job in core_scheduler.scheduler.get_jobs()}


def _declared_job_ids() -> set[str]:
    jobs = (*core_scheduler.platform_jobs(), *runtime_module_registry.recurring_jobs())
    return {_job_id(job.description) for job in jobs}


def test_the_lifespan_starts_and_serves_with_the_scheduler_and_releases_everything_on_exit(
    main, app, fresh_process, committed_sessions
):
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

        assert response.status_code == 200
        assert response.json()["state"] == "ok"
        assert core_scheduler.scheduler.running
        assert platform_runtime.is_platform_active()
        assert app.state.platform is platform_runtime.get_active_platform()
        assert core_async_bridge._main_loop is not None
        assert _declared_job_ids() <= _scheduled_ids()

    assert not core_scheduler.scheduler.running
    assert not platform_runtime.is_platform_active()
    assert core_async_bridge._main_loop is None
    with core_database.SessionLocal() as db:
        assert db.scalar(select(1)) == 1


def test_the_lifespan_releases_everything_when_the_server_stops_on_an_error(
    main, app, fresh_process, committed_sessions
):
    with pytest.raises(RuntimeError, match="stopped by the operator"), TestClient(app):
        assert core_scheduler.scheduler.running
        raise RuntimeError("stopped by the operator")

    assert not core_scheduler.scheduler.running
    assert not platform_runtime.is_platform_active()


def test_the_job_worker_and_job_maintenance_run_when_durable_jobs_are_on(
    main, app, fresh_process, committed_sessions, monkeypatch
):
    monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
    monkeypatch.setattr(core_config.settings, "JOBS_RUN_IN_PROCESS_WORKER", True)

    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert WORKER_THREAD in _thread_names()
        assert {"jasil_outbox_relay", "jasil_job_reaper", "jasil_dead_letter_delivery"} <= _scheduled_ids()

    assert WORKER_THREAD not in _thread_names()


def test_durable_jobs_off_runs_no_worker_and_no_job_maintenance(main, app, fresh_process, committed_sessions):
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert WORKER_THREAD not in _thread_names()
        assert not {"jasil_outbox_relay", "jasil_job_reaper", "jasil_dead_letter_delivery"} & _scheduled_ids()


def test_a_failing_startup_task_is_logged_with_its_name_and_startup_still_serves(
    main, app, fresh_process, committed_sessions, app_log
):
    with committed_sessions() as db:
        db.execute(text("DROP TABLE password_reset_tokens CASCADE"))
        db.commit()

    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert core_scheduler.scheduler.running

    failures = [record for record in app_log.records if record.getMessage() == "Startup task failed"]
    assert [record.levelname for record in failures] == ["ERROR"]
    assert failures[0].task == "purge_expired_password_reset_tokens"
    assert failures[0].exc_info is not None


def test_startup_allows_the_configured_tile_server_in_the_content_security_policy(
    main, app, fresh_process, committed_sessions
):
    with committed_sessions() as db:
        edit_server_settings(db, tileserver_url="https://tiles.example.org/{z}/{x}/{y}.png")
        db.commit()

    with TestClient(app):
        assert app.state.allowed_tile_domains == [
            *server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS,
            "https://tiles.example.org",
        ]


def _set_schema_revision(committed_sessions, revision: str) -> None:
    with committed_sessions() as db:
        db.execute(text("UPDATE alembic_version SET version_num = :revision"), {"revision": revision})
        db.commit()


def _audit_catalog_size(committed_sessions) -> int:
    with committed_sessions() as db:
        return db.scalar(text("SELECT count(*) FROM jasil_audit_actions"))


class TestMigrateOnStartup:
    def test_by_default_startup_migrates_and_publishes_the_audit_catalog(
        self, main, app, fresh_process, committed_sessions
    ):
        assert core_config.Settings.model_fields["MIGRATE_ON_STARTUP"].default is True
        assert _audit_catalog_size(committed_sessions) == 0

        with TestClient(app) as client:
            assert client.get("/api/v1/health").status_code == 200

        assert _audit_catalog_size(committed_sessions) > 0

    def test_turned_off_it_starts_on_a_current_schema_without_migrating(
        self, main, app, fresh_process, committed_sessions, monkeypatch
    ):
        monkeypatch.setattr(core_config.settings, "MIGRATE_ON_STARTUP", False)

        with TestClient(app) as client:
            assert client.get("/api/v1/health").status_code == 200

        assert _audit_catalog_size(committed_sessions) == 0, "only the process that migrates publishes the catalog"

    def test_turned_off_it_waits_for_another_process_to_migrate_then_serves(
        self, main, app, fresh_process, committed_sessions, monkeypatch, app_log
    ):
        head = alembic_chain.script_directory().get_current_head()
        _set_schema_revision(committed_sessions, alembic_chain.V0_22_HEAD)
        monkeypatch.setattr(core_config.settings, "MIGRATE_ON_STARTUP", False)
        monkeypatch.setattr(migrations_startup, "_SCHEMA_POLL_INTERVAL_SECONDS", 0.05)
        started = threading.Event()
        served: list[int] = []

        def serve() -> None:
            with TestClient(app) as client:
                started.set()
                served.append(client.get("/api/v1/health").status_code)

        api = threading.Thread(target=serve)
        api.start()
        try:
            assert _logs(app_log, "Database schema is not current; waiting for another process to migrate it")
            assert not started.is_set()
        finally:
            _set_schema_revision(committed_sessions, head)
            api.join(timeout=60)

        assert served == [200]


class TestSchedulerEnabled:
    def test_by_default_one_process_runs_the_scheduler_and_the_startup_tasks(
        self, main, app, fresh_process, committed_sessions, app_log
    ):
        """The single container a self-hoster runs: no Redis, no worker and no setting to turn on."""
        assert core_config.Settings.model_fields["SCHEDULER_ENABLED"].default is True

        with TestClient(app):
            assert _declared_job_ids() <= _scheduled_ids()

        messages = {record.getMessage() for record in app_log.records}
        assert {task.description for task in runtime_module_registry.startup_tasks()} <= messages

    @pytest.fixture
    def scheduler_elsewhere(self, monkeypatch):
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", True)
        monkeypatch.setattr(core_config.settings, "JOBS_RUN_IN_PROCESS_WORKER", False)
        # The harness has no Redis: this one process keeps the state it would share.
        monkeypatch.setattr(core_config.settings, "ENVIRONMENT", "development")
        monkeypatch.setattr(core_config.settings, "SCHEDULER_ENABLED", False)

    def test_turned_off_the_api_serves_and_schedules_nothing(
        self, main, app, fresh_process, committed_sessions, scheduler_elsewhere, app_log
    ):
        with TestClient(app) as client:
            assert client.get("/api/v1/health").status_code == 200
            assert not core_scheduler.scheduler.running
            assert _scheduled_ids() == set()

        messages = {record.getMessage() for record in app_log.records}
        assert not {task.description for task in runtime_module_registry.startup_tasks()} & messages
        assert any("APP_ROLE=scheduler" in message for message in messages), "the operator is told to run one"

    def test_turned_off_the_api_still_consumes_the_bus_and_the_realtime_hints(
        self, main, app, fresh_process, committed_sessions, scheduler_elsewhere, monkeypatch
    ):
        received: list[str] = []
        monkeypatch.setattr(
            websocket_subscribers, "on_realtime_hint", lambda key, _message: received.append(f"hint {key}")
        )

        with TestClient(app):
            platform = platform_runtime.get_active_platform()
            platform.realtime.notify("someone", {"message": "refetch"})
            platform.events.subscribe("tests.probe", lambda event: received.append(f"event {event.event_type}"))
            platform_publisher.publish("tests.probe", {}, source="tests")

        assert received == ["hint someone", "event tests.probe"]


def test_the_trusted_proxy_hostnames_are_resolved_again_while_the_api_runs(
    main, app, fresh_process, committed_sessions, monkeypatch
):
    """A proxy container that restarts gets a new address, whoever runs the scheduler."""
    addresses = iter(["10.0.0.1", "10.0.0.2"])
    current = ["10.0.0.1"]

    def resolve(_hostname: str) -> list[str]:
        current[0] = next(addresses, current[0])
        return [current[0]]

    monkeypatch.setattr(core_config.settings, "TRUSTED_PROXIES", ["proxy.internal"])
    monkeypatch.setattr(core_network, "_resolve_hostname", resolve)
    monkeypatch.setattr(core_network, "TRUSTED_PROXY_HOSTNAME_REFRESH_SECONDS", 0.05)

    with TestClient(app):
        deadline = time.monotonic() + 30
        while not core_network._is_trusted_peer("10.0.0.2") and time.monotonic() < deadline:
            time.sleep(0.02)

        assert core_network._is_trusted_peer("10.0.0.2")
        assert not core_network._is_trusted_peer("10.0.0.1")

    core_config.settings._resolved_trusted_proxy_ips = set()


def _logs(app_log, message: str, timeout: float = 30) -> bool:
    """Wait until a message is logged by another thread."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if message in app_log.text:
            return True
        time.sleep(0.02)
    return False


class TestSafeRunAsync:
    async def test_a_task_that_raises_is_logged_with_its_label_and_returns_nothing(self, main, app_log):
        async def refuse() -> None:
            raise RuntimeError("dns is down")

        assert await main._safe_run_async("resolve", refuse) is None

        (record,) = [record for record in app_log.records if record.getMessage() == "Startup task failed"]
        assert (record.levelname, record.task) == ("ERROR", "resolve")

    async def test_a_task_that_succeeds_returns_its_result(self, main):
        async def double(value: int) -> int:
            return value * 2

        assert await main._safe_run_async("double", double, 4) == 8


def test_the_tile_domains_fall_back_to_the_defaults_when_the_database_read_fails(
    main, app, committed_sessions, app_log
):
    app.state.allowed_tile_domains = ["https://stale.example.org"]
    with committed_sessions() as db:
        db.execute(text("DROP TABLE server_settings CASCADE"))
        db.commit()

    main._init_allowed_tile_domains(app)

    assert app.state.allowed_tile_domains == server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS
    assert app.state.allowed_tile_domains is not server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS
    assert "Error initializing tile domains, using defaults" in app_log.text
