"""The liveness and readiness of a process without a web server, and the listener that answers them."""

import socket
import threading
from types import SimpleNamespace

import httpx2
import pytest

import migrations.startup as migrations_startup
import probes as health_probes
from tests._helpers import database as test_database
from tests._helpers import probes as probe_client


@pytest.fixture
def clock(monkeypatch):
    """A clock the test moves."""
    now = SimpleNamespace(seconds=1000.0)
    monkeypatch.setattr(health_probes, "time", SimpleNamespace(monotonic=lambda: now.seconds))
    return now


@pytest.fixture
def schema(monkeypatch):
    """Whether the schema is behind, without a database."""
    state = SimpleNamespace(behind=False)
    monkeypatch.setattr(migrations_startup, "schema_is_behind", lambda: state.behind)
    return state


@pytest.fixture
def stop():
    return threading.Event()


@pytest.fixture
def process(stop):
    return health_probes.BackgroundProbes(stop)


@pytest.fixture
def probe(process):
    """Return a function that asks the listener for a path."""
    with health_probes.listening(process, 0) as port:
        yield lambda path: probe_client.ask(port, path)


class TestLive:
    def test_it_is_live_before_its_loop_starts(self, probe, clock):
        """A process waiting for a migration is not stuck, however long the migration takes."""
        clock.seconds += 100_000

        response = probe("/api/v1/health/live")

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_a_loop_that_stops_ticking_fails_it_until_the_loop_ticks_again(self, process, probe, clock):
        process.start(max_silence_seconds=60)
        clock.seconds += 60
        at_the_bound = probe("/api/v1/health/live")
        clock.seconds += 1
        stuck = probe("/api/v1/health/live")
        process.tick()
        recovered = probe("/api/v1/health/live")

        assert [at_the_bound.status_code, stuck.status_code, recovered.status_code] == [200, 503, 200]
        assert stuck.json() == {"status": "unavailable", "detail": "The main loop is stuck"}

    def test_it_checks_no_dependency(self, process, probe, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())
        process.start(max_silence_seconds=60)

        assert probe("/api/v1/health/live").status_code == 200

    def test_a_process_that_is_stopping_is_live(self, process, probe, stop):
        """A worker finishes the job it runs, so restarting it then would lose the work."""
        process.start(max_silence_seconds=60)
        stop.set()

        assert probe("/api/v1/health/live").status_code == 200


class TestReady:
    def test_it_is_ready_once_its_loop_runs(self, process, probe, schema):
        waiting = probe("/api/v1/health/ready")
        process.start(max_silence_seconds=60)
        running = probe("/api/v1/health/ready")

        assert (waiting.status_code, waiting.json()["detail"]) == (503, "The process is starting")
        assert (running.status_code, running.json()) == (200, {"status": "ok"})

    def test_it_is_not_ready_once_it_is_told_to_stop(self, process, probe, schema, stop):
        process.start(max_silence_seconds=60)
        stop.set()

        response = probe("/api/v1/health/ready")

        assert (response.status_code, response.json()["detail"]) == (503, "The process is shutting down")

    def test_it_is_not_ready_while_the_schema_is_behind(self, process, probe, schema):
        process.start(max_silence_seconds=60)
        schema.behind = True

        response = probe("/api/v1/health/ready")

        assert response.status_code == 503
        assert response.json()["detail"] == "The database schema is older than this release"

    def test_it_is_not_ready_while_the_database_does_not_answer(self, process, probe, monkeypatch):
        monkeypatch.setattr(migrations_startup, "engine", test_database.unreachable_engine())
        process.start(max_silence_seconds=60)

        response = probe("/api/v1/health/ready")

        assert (response.status_code, response.json()["detail"]) == (503, "Database unavailable")


class TestListening:
    def test_any_other_path_is_a_404(self, probe):
        assert probe("/api/v1/health").status_code == 404
        assert probe("/").status_code == 404

    def test_it_stops_listening_when_the_process_ends(self, process):
        with health_probes.listening(process, 0) as port:
            pass

        with pytest.raises(httpx2.ConnectError):
            probe_client.status(port, "live")

    def test_a_port_in_use_names_the_variable(self, process):
        with socket.socket() as taken:
            taken.bind(("0.0.0.0", 0))  # noqa: S104 - the address the listener binds
            taken.listen()
            port = taken.getsockname()[1]

            with pytest.raises(OSError, match=f"HEALTH_PORT={port}"), health_probes.listening(process, port):
                pass

    def test_a_client_that_goes_away_leaves_the_listener_answering(self, process, capfd):
        with health_probes.listening(process, 0) as port:
            with socket.create_connection(("127.0.0.1", port)) as client:
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                client.sendall(b"GET /api")

            assert probe_client.status(port, "live") == 200

        assert "Traceback" not in capfd.readouterr().err
