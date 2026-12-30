"""The container entrypoint, and the health check of the image that runs beside it."""

import asyncio
import re
import shutil
from pathlib import Path

import pytest

START_SH = Path(__file__).resolve().parents[3] / "docker" / "start.sh"
DOCKERFILE = START_SH.with_name("Dockerfile")

SHELL = shutil.which("sh")

pytestmark = pytest.mark.skipif(SHELL is None, reason="needs a POSIX shell")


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
    stub.write_text(
        '#!/bin/sh\necho "UVICORN $*"\n'
        'echo "FORWARDED_ALLOW_IPS=$FORWARDED_ALLOW_IPS"\necho "FRONTEND_DIR=$FRONTEND_DIR"\n'
    )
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


@pytest.mark.parametrize(
    ("trusted_proxies", "allowed"),
    [
        ("10.0.0.1", "10.0.0.1,::ffff:10.0.0.1"),
        ("10.0.0.0/8,0.0.0.0/0", "10.0.0.0/8,::ffff:10.0.0.0/104,0.0.0.0/0,::ffff:0.0.0.0/96"),
        ("10.0.0.1,::ffff:10.0.0.1,10.0.0.1", "10.0.0.1,::ffff:10.0.0.1"),
        ("2001:db8::1,2001:db8::/32", "2001:db8::1,2001:db8::/32"),
        ("*", "*"),
        ("10.0.0.0/19,10.0.0.1/32", "10.0.0.0/19,::ffff:10.0.0.0/115,10.0.0.1/32,::ffff:10.0.0.1/128"),
        # Only a decimal prefix length from 0 to 32 is translated.
        ("10.0.0.0/33", "10.0.0.0/33"),
        ("10.0.0.1/18446744073709551520", "10.0.0.1/18446744073709551520"),
        ("10.0.0.0/255.0.0.0", "10.0.0.0/255.0.0.0"),
        ("10.0.0.0/08", "10.0.0.0/08"),
        ("10.0.0.0/", "10.0.0.0/"),
    ],
)
def test_start_allows_an_ipv4_proxy_in_its_ipv4_mapped_form(tmp_path: Path, trusted_proxies: str, allowed: str) -> None:
    """A dual-stack socket reports an IPv4 proxy as ::ffff:a.b.c.d, so that form is allowed too."""
    status, out, _ = _run_start_script(tmp_path, BEHIND_PROXY="true", TRUSTED_PROXIES=trusted_proxies)

    assert status == 0
    assert f"FORWARDED_ALLOW_IPS={allowed}" in out.splitlines()


@pytest.mark.parametrize(
    ("env", "option"),
    [({}, "--host 0.0.0.0 "), ({"UVICORN_HOST": ""}, "--host 0.0.0.0 "), ({"UVICORN_HOST": "::"}, "--host :: ")],
)
def test_start_listens_on_the_configured_address(tmp_path: Path, env: dict[str, str], option: str) -> None:
    """UVICORN_HOST sets the address uvicorn listens on, all IPv4 addresses by default."""
    status, out, _ = _run_start_script(tmp_path, **env)

    assert status == 0
    assert option in out


def test_start_serves_the_frontend_bundle_as_it_was_built(tmp_path: Path) -> None:
    """The API is given the bundle itself, not a rewritten copy of it."""
    bundle = tmp_path / "dist"
    bundle.mkdir()
    (bundle / "index.html").write_text("<html>the app shell</html>")

    status, out, _ = _run_start_script(
        tmp_path, ENDURAIN_HOST="https://endurain.example.test", FRONTEND_DIR=str(bundle)
    )

    assert status == 0
    assert f"FRONTEND_DIR={bundle}\n" in out
    assert [path.name for path in bundle.iterdir()] == ["index.html"]
    assert (bundle / "index.html").read_text() == "<html>the app shell</html>"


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
    # The last stage is the image; an earlier one is the web image, which has a health check of its own.
    stage = DOCKERFILE.read_text().rsplit("\nFROM ", 1)[1]
    match = re.search(r"^HEALTHCHECK (?:.*\\\n)*?.*?\bCMD (.*(?:(?<=\\)\n.*)*)", stage, re.MULTILINE)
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


@pytest.mark.parametrize(
    ("env", "address"),
    [
        ({"UVICORN_HOST": ""}, "localhost:8080"),
        ({"UVICORN_HOST": "127.0.0.2"}, "127.0.0.2:8080"),
        ({"UVICORN_HOST": "::"}, "[::]:8080"),
        ({"UVICORN_HOST": "2001:db8::1"}, "[2001:db8::1]:8080"),
        # The probes of a worker do not listen on the address of the web server.
        ({"UVICORN_HOST": "2001:db8::1", "APP_ROLE": "worker"}, "localhost:8081"),
    ],
)
def test_the_health_check_calls_the_configured_address(tmp_path: Path, env: dict[str, str], address: str) -> None:
    """It requests the address uvicorn listens on, past any proxy, an IPv6 one in brackets."""
    status, out = _run_health_check(tmp_path, **env)

    assert status == 0
    assert out.strip() == f"-fsS --noproxy * http://{address}/api/v1/health/live"


@pytest.mark.parametrize("role", ["api", "worker", "scheduler"])
def test_the_health_check_fails_when_the_probe_does(tmp_path: Path, role: str) -> None:
    """Docker reads the status 1 as unhealthy and reserves the others."""
    status, _ = _run_health_check(tmp_path, curl_status=22, APP_ROLE=role)

    assert status == 1


def test_the_health_check_passes_for_the_migration_step(tmp_path: Path) -> None:
    """It listens on nothing and is healthy as long as it runs."""
    status, out = _run_health_check(tmp_path, curl_status=7, APP_ROLE="migrate")

    assert (status, out) == (0, "")
