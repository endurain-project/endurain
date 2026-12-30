"""Ask a process for its health probes over HTTP."""

import socket

import httpx2


def free_port() -> int:
    """Return a port nothing listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def ask(port: int, path: str) -> httpx2.Response:
    """Request a path from a process on this host."""
    return httpx2.get(f"http://127.0.0.1:{port}{path}", timeout=10)


def status(port: int, name: str) -> int:
    """Return the status the ``live`` or ``ready`` probe answers with."""
    return ask(port, f"/api/v1/health/{name}").status_code
