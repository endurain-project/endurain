"""The script of the ``endurain-web`` image that turns environment variables into parts of its security headers."""

import asyncio
import shutil
from pathlib import Path

import pytest

import core.config as core_config
import modules.server_settings.constants as server_settings_constants

WEB_IMAGE = Path(__file__).resolve().parents[3] / "docker" / "web"
HEADERS_SH = WEB_IMAGE / "15-endurain-headers.envsh"

SHELL = shutil.which("sh")

pytestmark = pytest.mark.skipif(SHELL is None, reason="needs a POSIX shell")


def _exported(**env: str) -> tuple[str, str, str]:
    """Source the script the way the image does.

    Args:
        **env: The environment of the container.

    Returns:
        The extra ``connect-src`` sources, the end of the HSTS header and standard error.
    """

    async def run() -> tuple[str, str, str]:
        process = await asyncio.create_subprocess_exec(
            SHELL,
            "-ec",
            '. "$0"; env | grep "^ENDURAIN_"',
            str(HEADERS_SH),
            env={"PATH": "/usr/bin:/bin", **env},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        assert process.returncode == 0
        values = dict(line.split("=", 1) for line in stdout.decode().splitlines())
        return values["ENDURAIN_CSP_CONNECT_SRC"], values["ENDURAIN_HSTS_PRELOAD"], stderr.decode()

    return asyncio.run(run())


def test_a_page_may_fetch_from_the_built_in_tile_servers() -> None:
    """The browser fetches map tiles, so the image allows the servers the API always allows."""
    template = (WEB_IMAGE / "default.conf.template").read_text()
    connect_src = template.split("connect-src ")[1].split("${")[0].split()

    assert connect_src == [
        "'self'",
        "https://api.github.com",
        *server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS,
    ]


def test_nothing_is_added_by_default() -> None:
    """The headers of an unconfigured image are the ones an unconfigured API sends."""
    assert _exported() == ("", "", "")


@pytest.mark.parametrize(
    "value",
    [
        "https://auth.example.com",
        " https://auth.example.com , https://proxy.example.com:8443,",
        "https://*.example.com,wss://live.example.com/ws",
        "*",
        "https:,wss:,https://auth.example.com",
        "https://a.example.com; script-src *,https://auth.example.com",
    ],
)
def test_the_extra_origins_are_the_ones_the_api_accepts(value: str) -> None:
    """The same variable yields the same ``connect-src`` sources on both servers."""
    settings = core_config.Settings(_env_file=None, CSP_ADDITIONAL_CONNECT_SRC=value)

    sources, _, _ = _exported(CSP_ADDITIONAL_CONNECT_SRC=value)

    assert sources.split() == settings.CSP_ADDITIONAL_CONNECT_SRC


@pytest.mark.parametrize("value", ['https://a.example.com"', "https://$host", "https://a.example.com{}", "'none'"])
def test_an_entry_that_could_break_out_of_the_nginx_configuration_is_dropped(value: str) -> None:
    """The value ends up in a quoted nginx string, where these characters mean something."""
    sources, _, err = _exported(CSP_ADDITIONAL_CONNECT_SRC=value)

    assert sources == ""
    assert "Ignoring CSP_ADDITIONAL_CONNECT_SRC entry" in err


@pytest.mark.parametrize("value", ["true", "True", "1", "on", "false", "0", "off"])
def test_preload_follows_the_same_values_as_the_api(value: str) -> None:
    """An operator sets the variable once for both servers."""
    expected = core_config.Settings(_env_file=None, HSTS_PRELOAD=value).HSTS_PRELOAD

    assert _exported(HSTS_PRELOAD=value)[1] == ("; preload" if expected else "")
