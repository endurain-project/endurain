"""The container entrypoint, and the health check of the image that runs beside it."""

import asyncio
import re
import shutil
from pathlib import Path

import pytest

from core.config import Settings

START_SH = Path(__file__).resolve().parents[3] / "docker" / "start.sh"
DOCKERFILE = START_SH.with_name("Dockerfile")

SHELL = shutil.which("sh")

pytestmark = pytest.mark.skipif(SHELL is None, reason="needs a POSIX shell")


def _canonical_in_shell(value: str) -> str:
    """Run start.sh's ``canonical_endurain_host`` on ``value`` in isolation.

    Args:
        value: The raw ``ENDURAIN_HOST``.

    Returns:
        What the function prints.
    """
    match = re.search(r"^canonical_endurain_host\(\) \{\n.*?^\}\n", START_SH.read_text(), re.DOTALL | re.MULTILINE)
    assert match, "canonical_endurain_host is missing from start.sh"

    async def run() -> str:
        process = await asyncio.create_subprocess_exec(
            SHELL, "-c", f'{match.group(0)}\ncanonical_endurain_host "$1"', "sh", value, stdout=asyncio.subprocess.PIPE
        )
        stdout, _ = await process.communicate()
        assert process.returncode == 0
        return stdout.decode()

    return asyncio.run(run())


@pytest.mark.parametrize(
    "value",
    [
        "HTTPS://Host:443",
        "https://host",
        "http://Host:8080",
        "https://[::1]:443",
        "http://host:80",
        "https://[2001:DB8::1]:8443",
        "https://host:",
        "https://host:0",
        "https://host:000000",
        "http://host:080",
    ],
)
def test_shell_matches_backend_canonical_form(value: str) -> None:
    """The shell canonical form equals the Python validator's."""
    assert _canonical_in_shell(value) == Settings._validate_endurain_host(value)


@pytest.mark.parametrize("value", ["https://host/", "ftp://host", "https://user@host", "host", "https://host:abc"])
def test_invalid_value_is_left_for_the_backend_to_reject(value: str) -> None:
    """An invalid value is passed through unchanged so the backend reports it."""
    assert _canonical_in_shell(value) == value


def test_non_ascii_host_is_left_for_the_backend_to_canonicalise() -> None:
    """A host with non-ASCII letters is passed through, because lower-casing it depends on the shell's locale."""
    value = "https://H\u00d4ST:0443"

    assert _canonical_in_shell(value) == value
    assert Settings._validate_endurain_host(_canonical_in_shell(value)) == Settings._validate_endurain_host(value)


def _run_start_script(tmp_path: Path, **env: str) -> tuple[int, str, str]:
    """Run start.sh, as the API role by default, with a stub ``uvicorn`` and ``python`` that print their arguments.

    Args:
        tmp_path: A scratch directory for the data, log and stub directories.
        **env: Extra environment variables for the script.

    Returns:
        The exit status, standard output and standard error.
    """
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "uvicorn"
    stub.write_text('#!/bin/sh\necho "UVICORN $*"\necho "FORWARDED_ALLOW_IPS=$FORWARDED_ALLOW_IPS"\n')
    stub.chmod(0o755)
    python = stub_dir / "python"
    python.write_text('#!/bin/sh\necho "PYTHON $*"\nexit "${STUB_STATUS:-0}"\n')
    python.chmod(0o755)
    environment = {
        "PATH": f"{stub_dir}:/usr/bin:/bin",
        "APP_ROLE": "api",
        "BACKEND_DIR": str(tmp_path / "backend"),
        "DATA_DIR": str(tmp_path / "data"),
        "LOGS_DIR": str(tmp_path / "logs"),
        **env,
    }

    async def run() -> tuple[int, str, str]:
        process = await asyncio.create_subprocess_exec(
            SHELL,
            str(START_SH),
            env=environment,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=60)
        assert process.returncode is not None
        return process.returncode, stdout.decode(), stderr.decode()

    return asyncio.run(run())


@pytest.mark.parametrize("trusted_proxies", ["", "   ", " , "])
def test_start_refuses_behind_proxy_without_a_trusted_proxy(tmp_path: Path, trusted_proxies: str) -> None:
    """BEHIND_PROXY=true with no usable TRUSTED_PROXIES entry stops the start with exit status 1."""
    status, out, err = _run_start_script(tmp_path, BEHIND_PROXY="true", TRUSTED_PROXIES=trusted_proxies)

    assert status == 1
    assert "BEHIND_PROXY=true requires TRUSTED_PROXIES" in err
    assert "UVICORN" not in out


def test_start_honours_forwarded_headers_from_a_trusted_proxy(tmp_path: Path) -> None:
    """A valid TRUSTED_PROXIES entry starts uvicorn with proxy headers and that peer allowed."""
    status, out, _ = _run_start_script(tmp_path, BEHIND_PROXY="true", TRUSTED_PROXIES="10.0.0.1")

    assert status == 0
    assert "--proxy-headers" in out
    assert "FORWARDED_ALLOW_IPS=10.0.0.1" in out


@pytest.mark.parametrize("role", ["worker", "scheduler", "migrate"])
def test_start_runs_the_entry_point_of_the_role_and_no_web_server(tmp_path: Path, role: str) -> None:
    """Each role but the API runs its own script."""
    status, out, _ = _run_start_script(tmp_path, APP_ROLE=role)

    assert status == 0
    assert f"PYTHON {role}.py" in out
    assert "UVICORN" not in out


def test_start_exits_with_the_status_of_a_failed_migration(tmp_path: Path) -> None:
    """A pipeline stops the rollout on the container's exit status."""
    status, _, _ = _run_start_script(tmp_path, APP_ROLE="migrate", STUB_STATUS="1")

    assert status == 1


def test_start_refuses_an_unknown_role(tmp_path: Path) -> None:
    """A typo in APP_ROLE must not start an API."""
    status, out, err = _run_start_script(tmp_path, APP_ROLE="cron")

    assert status == 1
    assert "Supported roles: api, worker, scheduler, migrate." in err
    assert "UVICORN" not in out


def _run_health_check(tmp_path: Path, *, curl_status: int = 0, **env: str) -> tuple[int, str]:
    """Run the command of the image's ``HEALTHCHECK`` with a stub ``curl`` that prints its arguments.

    Args:
        tmp_path: A scratch directory for the stub.
        curl_status: The exit status of ``curl``.
        **env: The environment of the container.

    Returns:
        The exit status and standard output.
    """
    match = re.search(r"^HEALTHCHECK (?:.*\\\n)*?.*?\bCMD (.*(?:(?<=\\)\n.*)*)", DOCKERFILE.read_text(), re.MULTILINE)
    assert match, "HEALTHCHECK is missing from the Dockerfile"
    curl = tmp_path / "curl"
    curl.write_text(f'#!/bin/sh\necho "$*"\nexit {curl_status}\n')
    curl.chmod(0o755)

    async def run() -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec(
            SHELL,
            "-c",
            match.group(1).replace("\\\n", ""),
            env={"PATH": f"{tmp_path}:/usr/bin:/bin", **env},
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process.communicate()
        assert process.returncode is not None
        return process.returncode, stdout.decode()

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("env", "port"),
    [
        ({}, 8080),
        ({"APP_ROLE": "api", "HEALTH_PORT": "9000"}, 8080),
        ({"APP_ROLE": "worker"}, 8081),
        ({"APP_ROLE": "scheduler"}, 8081),
        ({"APP_ROLE": "worker", "HEALTH_PORT": "9000"}, 9000),
    ],
)
def test_the_health_check_asks_the_liveness_probe_of_the_role(tmp_path: Path, env: dict[str, str], port: int) -> None:
    """The API answers on its own port, the worker and the scheduler on ``HEALTH_PORT``."""
    status, out = _run_health_check(tmp_path, **env)

    assert status == 0
    assert out.split()[-1] == f"http://localhost:{port}/api/v1/health/live"


@pytest.mark.parametrize("role", ["api", "worker", "scheduler"])
def test_the_health_check_fails_when_the_probe_does(tmp_path: Path, role: str) -> None:
    """Docker reads the status 1 as unhealthy and reserves the others."""
    status, _ = _run_health_check(tmp_path, curl_status=22, APP_ROLE=role)

    assert status == 1


def test_the_health_check_passes_for_the_migration_step(tmp_path: Path) -> None:
    """It listens on nothing and is healthy as long as it runs."""
    status, out = _run_health_check(tmp_path, curl_status=7, APP_ROLE="migrate")

    assert (status, out) == (0, "")
