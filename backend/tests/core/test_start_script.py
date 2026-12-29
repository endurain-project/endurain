"""The container entrypoint writes the same canonical ``ENDURAIN_HOST`` the backend validates."""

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
    """Run start.sh as the API role with a stub ``uvicorn`` that prints what it was started with.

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


@pytest.mark.parametrize(
    ("env", "host"),
    [
        ({}, "localhost"),
        ({"UVICORN_HOST": ""}, "localhost"),
        ({"UVICORN_HOST": "127.0.0.2"}, "127.0.0.2"),
        ({"UVICORN_HOST": "::"}, "[::]"),
        ({"UVICORN_HOST": "2001:db8::1"}, "[2001:db8::1]"),
    ],
)
def test_the_image_health_check_calls_the_configured_address(tmp_path: Path, env: dict[str, str], host: str) -> None:
    """The image's HEALTHCHECK requests the address uvicorn listens on, past any proxy, an IPv6 one in brackets."""
    match = re.search(r"^HEALTHCHECK .*? CMD (.+)$", DOCKERFILE.read_text(), re.MULTILINE)
    assert match, "HEALTHCHECK is missing from the Dockerfile"
    stub = tmp_path / "curl"
    stub.write_text('#!/bin/sh\necho "$*"\n')
    stub.chmod(0o755)

    async def run() -> str:
        process = await asyncio.create_subprocess_exec(
            SHELL,
            "-c",
            match.group(1),
            env={"PATH": f"{tmp_path}:/usr/bin:/bin", **env},
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process.communicate()
        assert process.returncode == 0
        return stdout.decode().strip()

    assert asyncio.run(run()) == f"-f --noproxy * http://{host}:8080/api/v1/about"
