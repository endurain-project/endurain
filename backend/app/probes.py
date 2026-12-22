"""Whether a process is alive and whether it may be given work, for an orchestrator to ask.

Every role answers the same two paths. The API serves them with its other routes (``probes_router``); the job worker
and the scheduler have no web server, so :func:`listening` answers them on ``HEALTH_PORT``.

Liveness checks no dependency: restarting a process brings no database back. Readiness asks what the process needs.
"""

import json
import socketserver
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

import core.config as core_config
import core.logger as core_logger
import migrations.startup as migrations_startup

logger = core_logger.get_logger(__name__)

LIVE_PATH = f"{core_config.ROOT_PATH}/health/live"
READY_PATH = f"{core_config.ROOT_PATH}/health/ready"

#: Seconds a client of the listener may take to send its request.
_REQUEST_TIMEOUT_SECONDS = 5


def not_ready_reason(stopping: threading.Event) -> str | None:
    """Find why a running process must get no more work.

    Args:
        stopping: Set once the process is told to stop.

    Returns:
        A fixed description of the first reason found, or ``None`` when the process is ready.
    """
    if stopping.is_set():
        return "The process is shutting down"
    try:
        behind = migrations_startup.schema_is_behind()
    except SQLAlchemyError as err:
        logger.debug("The database did not answer the readiness probe", exc_info=err)
        return "Database unavailable"
    return "The database schema is older than this release" if behind else None


class BackgroundProbes:
    """The state the probes of a process without a web server read, which its main loop writes."""

    def __init__(self, stop: threading.Event) -> None:
        """Start as a process whose main loop does not run yet: alive, and not ready.

        Args:
            stop: Set once the process is told to stop.
        """
        self._stop = stop
        self._max_silence_seconds = 0.0
        self._last_tick: float | None = None

    def start(self, *, max_silence_seconds: float) -> None:
        """Record that the main loop starts, from when on its silence counts.

        Args:
            max_silence_seconds: How long the loop may go without a tick before it is stuck.
        """
        self._max_silence_seconds = max_silence_seconds
        self.tick()

    def tick(self) -> None:
        """Record that the main loop is running. Called by the loop itself, so a loop that hangs goes silent."""
        self._last_tick = time.monotonic()

    def not_live_reason(self) -> str | None:
        """Find why the process should be restarted.

        Returns:
            A fixed description, or ``None`` when the loop is running or has not started, as while the process waits
            for a migration.
        """
        if self._last_tick is None or time.monotonic() - self._last_tick <= self._max_silence_seconds:
            return None
        return "The main loop is stuck"

    def not_ready_reason(self) -> str | None:
        """Find why the process does no work.

        Returns:
            A fixed description, or ``None`` when the process is ready.
        """
        return "The process is starting" if self._last_tick is None else not_ready_reason(self._stop)


class _ProbeHandler(BaseHTTPRequestHandler):
    """Answer the two probe paths, and 404 for any other."""

    server_version = "Endurain"
    sys_version = ""
    timeout = _REQUEST_TIMEOUT_SECONDS

    def __init__(self, probes: BackgroundProbes, *args: Any) -> None:
        """Answer one request, which the base class does while it is built.

        Args:
            probes: What the probes read.
            *args: What the server passes: the connection, the address of the client and the server.
        """
        self._probes = probes
        super().__init__(*args)

    def do_GET(self) -> None:
        """Answer 200, or 503 with the reason."""
        if self.path == LIVE_PATH:
            reason = self._probes.not_live_reason()
        elif self.path == READY_PATH:
            reason = self._probes.not_ready_reason()
        else:
            self._answer(HTTPStatus.NOT_FOUND, {"status": "not_found"})
            return
        if reason is None:
            self._answer(HTTPStatus.OK, {"status": "ok"})
        else:
            self._answer(HTTPStatus.SERVICE_UNAVAILABLE, {"status": "unavailable", "detail": reason})

    def _answer(self, status: HTTPStatus, content: dict[str, str]) -> None:
        body = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any, **kwargs: Any) -> None:
        """Log nothing: an orchestrator probes every few seconds.

        Args:
            *args: The message and its arguments.
            **kwargs: None are passed.
        """


class _ProbeServer(socketserver.ThreadingTCPServer):
    """Listen for probes, each answered on a thread of its own so that a slow one holds up no other."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, probes: BackgroundProbes, port: int) -> None:
        """Bind the port.

        Args:
            probes: What the probes read.
            port: The port to listen on, on every interface.
        """
        super().__init__(("0.0.0.0", port), partial(_ProbeHandler, probes))  # noqa: S104 - the orchestrator probes from outside

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Log a probe that could not be answered, usually one whose client went away.

        Args:
            request: The connection.
            client_address: The address of the client.
        """
        logger.debug("A health probe could not be answered", exc_info=sys.exception())


@contextmanager
def listening(probes: BackgroundProbes, port: int) -> Generator[int]:
    """Answer the probes of a process without a web server while the block runs.

    Args:
        probes: What the probes read.
        port: The port to listen on, ``HEALTH_PORT``.

    Yields:
        The port it listens on.

    Raises:
        OSError: When the port cannot be used, as when another process holds it.
    """
    try:
        server = _ProbeServer(probes, port)
    except OSError as err:
        raise OSError(f"HEALTH_PORT={port} cannot be used for the health probes: {err.strerror}") from err
    thread = threading.Thread(target=server.serve_forever, name="health-probes", daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
