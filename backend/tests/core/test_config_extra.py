"""Extra tests for core configuration module."""

import base64
import os
import uuid
from pathlib import Path
from tempfile import gettempdir
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

import core.config as core_config
from core.config import Settings
from tests._helpers.auth import MOCK_USER_ID, OTHER_USER_ID
from tests.core._logs import capture


def _config_log():
    """Capture what ``core.config`` logs."""
    return capture(core_config.logger)


class TestLookLikeIp:
    """_looks_like_ip: best-effort IP literal detection."""

    def test_valid_ipv4(self):
        from core.network import _looks_like_ip

        assert _looks_like_ip("192.168.1.1") is True

    def test_valid_ipv6(self):
        from core.network import _looks_like_ip

        assert _looks_like_ip("::1") is True

    def test_hostname(self):
        from core.network import _looks_like_ip

        assert _looks_like_ip("example.com") is False

    def test_hostname_with_digits(self):
        from core.network import _looks_like_ip

        assert _looks_like_ip("host123") is False


@patch.dict(os.environ, {}, clear=True)
class TestSettings:
    """Settings pydantic model construction and validation."""

    def test_defaults(self):
        from core.config import Settings

        s = Settings(_env_file=None)
        assert s.LOG_LEVEL == "info"
        assert s.LOG_WEBSOCKET_FRAMES is False
        assert s.ENVIRONMENT == "production"
        assert s.TZ == "UTC"
        assert s.ENDURAIN_HOST == "http://localhost:8080"

    def test_log_level_lowercased(self):
        from core.config import Settings

        s = Settings(_env_file=None, LOG_LEVEL="DEBUG")
        assert s.LOG_LEVEL == "debug"

    def test_environment_lowercased(self):
        from core.config import Settings

        s = Settings(_env_file=None, ENVIRONMENT="PRODUCTION")
        assert s.ENVIRONMENT == "production"

    def test_allowed_redirect_uris_default_is_the_mobile_app_callback(self):
        s = Settings(_env_file=None)
        assert {"com.endurain.endurain:/auth/sso/callback"} == s.ALLOWED_REDIRECT_URIS

    def test_allowed_redirect_uris_comma_separated_with_lowercased_scheme(self):
        s = Settings(_env_file=None, ALLOWED_REDIRECT_URIS="Endurain://oauth/Callback, gadgetbridge://auth ,")
        assert {"endurain://oauth/Callback", "gadgetbridge://auth"} == s.ALLOWED_REDIRECT_URIS

    def test_allowed_redirect_uris_accepts_an_address_without_an_authority(self):
        """RFC 3986 ends the scheme at the first ':'; only the scheme is lower-cased (RFC 8252 7.1 callbacks)."""
        s = Settings(_env_file=None, ALLOWED_REDIRECT_URIS="Com.Example.App:/OAuth2Redirect,endurain:Callback")
        assert {"com.example.app:/OAuth2Redirect", "endurain:Callback"} == s.ALLOWED_REDIRECT_URIS

    @pytest.mark.parametrize("value", ["", None])
    def test_allowed_redirect_uris_empty(self, value):
        s = Settings(_env_file=None, ALLOWED_REDIRECT_URIS=value)
        assert set() == s.ALLOWED_REDIRECT_URIS

    @pytest.mark.parametrize(
        "uri",
        [
            "HTTP://evil.example/cb",
            "javascript://x",
            "data://x",
            "file://etc/passwd",
            "vbscript://x",
            "blob://x",
            "javascript:alert(1)",
            "data:text/html,x",
            "http:evil.example",
        ],
    )
    def test_allowed_redirect_uris_refuses_unsafe_scheme(self, uri):
        with pytest.raises(ValidationError, match="unsafe scheme"):
            Settings(_env_file=None, ALLOWED_REDIRECT_URIS=f"endurain://cb,{uri}")

    def test_allowed_redirect_uris_accepts_an_exact_https_address(self):
        s = Settings(
            _env_file=None,
            ALLOWED_REDIRECT_URIS="HTTPS://app.example.org/auth/sso/callback, https://app.example.org:8443/cb?x=1#f",
        )
        assert {
            "https://app.example.org/auth/sso/callback",
            "https://app.example.org:8443/cb?x=1#f",
        } == s.ALLOWED_REDIRECT_URIS

    @pytest.mark.parametrize(
        "uri",
        [
            "https://",
            "https:///callback",
            "https:host/callback",
            "https:/callback",
            "https://user@app.example.org/cb",
            "https://user:pw@app.example.org/cb",
            "https://@app.example.org/cb",
            "https://app.example.org:abc/cb",
            "https://app.example.org:99999/cb",
            "https://[::1/cb",
            "https://app example.org/cb",
            "https://app.example.org\\cb",
        ],
    )
    def test_allowed_redirect_uris_refuses_a_malformed_https_address(self, uri):
        with pytest.raises(ValidationError, match="ALLOWED_REDIRECT_URIS"):
            Settings(_env_file=None, ALLOWED_REDIRECT_URIS=f"endurain://cb,{uri}")

    @pytest.mark.parametrize(
        "uri", ["/relative", "cb", "endurain:", "1app://cb", "my app://cb", "my_app:/cb", "endurain://"]
    )
    def test_allowed_redirect_uris_refuses_an_address_that_is_not_scheme_and_target(self, uri):
        with pytest.raises(ValidationError, match="ALLOWED_REDIRECT_URIS"):
            Settings(_env_file=None, ALLOWED_REDIRECT_URIS=uri)

    @pytest.mark.parametrize("char", ["\n", "\t", "\x00", "\x7f"])
    def test_allowed_redirect_uris_refuses_control_characters(self, char):
        with pytest.raises(ValidationError, match="control characters"):
            Settings(_env_file=None, ALLOWED_REDIRECT_URIS=f"endurain://cb{char}x")

    def test_trusted_proxies_comma_separated(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="192.168.1.1,10.0.0.1")
        assert s.TRUSTED_PROXIES == ["192.168.1.1", "10.0.0.1"]

    def test_trusted_proxies_empty(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="")
        assert s.TRUSTED_PROXIES == []

    def test_trusted_proxies_none(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES=None)
        assert s.TRUSTED_PROXIES == []

    def test_filesystem_defaults(self):
        from core.config import Settings

        s = Settings(_env_file=None, BACKEND_DIR="/custom/backend")
        assert s.DATA_DIR == "/custom/backend/data"
        assert s.LOGS_DIR == "/custom/backend/logs"
        assert s.FILES_DIR == "/custom/backend/data/activity_files"

    def test_no_blob_directory_settings(self):
        """Blob directories are owned by the StorageProvider area convention.

        A settable directory for media/thumbnails would be a second source of
        truth for a path the local storage backend already derives, and would be
        meaningless on object storage.
        """
        from core.config import Settings

        assert "ACTIVITY_MEDIA_DIR" not in Settings.model_fields
        assert "ACTIVITY_THUMBNAILS_DIR" not in Settings.model_fields

    def test_data_dir_custom(self):
        from core.config import Settings

        s = Settings(_env_file=None, DATA_DIR="/custom/data")
        assert s.DATA_DIR == "/custom/data"
        assert s.FILES_DIR == "/custom/data/activity_files"

    def test_development_trusts_no_proxy_by_default(self, monkeypatch):
        from core.config import Settings

        monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
        s = Settings(_env_file=None, ENVIRONMENT="development")
        assert s.TRUSTED_PROXIES == []

    def test_development_trusted_proxies_can_be_set_explicitly(self, monkeypatch):
        from core.config import Settings

        monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.0/8")
        s = Settings(_env_file=None, ENVIRONMENT="development")
        assert s.TRUSTED_PROXIES == ["10.0.0.0/8"]

    def test_trusted_proxies_with_hostname(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="proxy.internal,192.168.1.1")
        assert s.TRUSTED_PROXIES == ["proxy.internal", "192.168.1.1"]

    def test_trusted_proxies_with_cidr(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="10.0.0.0/8,proxy.internal")
        assert s.TRUSTED_PROXIES == ["10.0.0.0/8", "proxy.internal"]

    def test_trusted_proxies_with_wildcard(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="*")
        assert s.TRUSTED_PROXIES == ["*"]

    def test_trusted_proxies_mixed_formats(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="192.168.1.1,10.0.0.0/8,proxy.local,*")
        assert len(s.TRUSTED_PROXIES) == 4
        assert "192.168.1.1" in s.TRUSTED_PROXIES
        assert "10.0.0.0/8" in s.TRUSTED_PROXIES
        assert "proxy.local" in s.TRUSTED_PROXIES
        assert "*" in s.TRUSTED_PROXIES

    def test_trusted_proxies_invalid_cidr_rejected(self):
        from pydantic import ValidationError

        from core.config import Settings

        with pytest.raises(ValidationError):
            Settings(_env_file=None, TRUSTED_PROXIES="999.999.999.999/32")

    def test_trusted_proxies_invalid_hostname_rejected(self):
        from pydantic import ValidationError

        from core.config import Settings

        with pytest.raises(ValidationError):
            Settings(_env_file=None, TRUSTED_PROXIES="caddy:8080")

        with pytest.raises(ValidationError):
            Settings(_env_file=None, TRUSTED_PROXIES="http://caddy")

    def test_trusted_proxies_resolved_ips_cache_initialized(self):
        from core.config import Settings

        s = Settings(_env_file=None, TRUSTED_PROXIES="proxy.internal")
        # Cache should be initialized as empty set
        assert s._resolved_trusted_proxy_ips == set()

    def test_csp_additional_connect_src_default_empty(self):
        from core.config import Settings

        s = Settings(_env_file=None)
        assert s.CSP_ADDITIONAL_CONNECT_SRC == []

    def test_csp_additional_connect_src_comma_separated(self):
        from core.config import Settings

        s = Settings(
            _env_file=None,
            CSP_ADDITIONAL_CONNECT_SRC="https://auth.example.com,https://proxy.example.com",
        )
        assert s.CSP_ADDITIONAL_CONNECT_SRC == [
            "https://auth.example.com",
            "https://proxy.example.com",
        ]

    def test_csp_additional_connect_src_empty_string(self):
        from core.config import Settings

        s = Settings(_env_file=None, CSP_ADDITIONAL_CONNECT_SRC="")
        assert s.CSP_ADDITIONAL_CONNECT_SRC == []

    def test_csp_additional_connect_src_none(self):
        from core.config import Settings

        s = Settings(_env_file=None, CSP_ADDITIONAL_CONNECT_SRC=None)
        assert s.CSP_ADDITIONAL_CONNECT_SRC == []

    def test_csp_additional_connect_src_rejects_injection_entries(self):
        from core.config import Settings

        with _config_log():
            s = Settings(
                _env_file=None,
                CSP_ADDITIONAL_CONNECT_SRC="https://ok.example.com,bad; script-src *,has space",
            )
        # Entries with ';' or whitespace are dropped; the valid one survives.
        assert s.CSP_ADDITIONAL_CONNECT_SRC == ["https://ok.example.com"]

    def test_csp_additional_connect_src_drops_bare_wildcard_keeps_host_wildcard(self):
        from core.config import Settings

        with _config_log():
            s = Settings(
                _env_file=None,
                CSP_ADDITIONAL_CONNECT_SRC="*,https://*.example.com,https://auth.example.com",
            )
        # Bare '*' is dropped; host wildcards and exact origins are preserved.
        assert s.CSP_ADDITIONAL_CONNECT_SRC == [
            "https://*.example.com",
            "https://auth.example.com",
        ]

    def test_csp_additional_connect_src_drops_scheme_only_sources(self):
        from core.config import Settings

        with _config_log():
            s = Settings(
                _env_file=None,
                CSP_ADDITIONAL_CONNECT_SRC="https:,ws:,https://auth.example.com",
            )
        # Scheme-only sources are dropped; the exact origin survives.
        assert s.CSP_ADDITIONAL_CONNECT_SRC == ["https://auth.example.com"]


@patch.dict(os.environ, {}, clear=True)
class TestSettingsSsrfAllowedHosts:
    """SSRF_ALLOWED_HOSTS validator."""

    def test_empty(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_none(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS=None)
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_valid_hostname(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="auth.example.com")
        assert s.SSRF_ALLOWED_HOSTS == ["auth.example.com"]

    def test_hostname_with_scheme_stripped_via_port(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="https://oidc.example.com")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_hostname_with_port(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="auth.example.com:8443")
        assert s.SSRF_ALLOWED_HOSTS == ["auth.example.com"]

    def test_ipv4_cidr(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="10.10.0.0/24")
        assert s.SSRF_ALLOWED_HOSTS == ["10.10.0.0/24"]

    def test_ipv6_cidr(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="fd00::/32")
        assert "fd00::/32" in s.SSRF_ALLOWED_HOSTS

    def test_single_ip(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="10.10.0.5")
        assert s.SSRF_ALLOWED_HOSTS == ["10.10.0.5/32"]

    def test_wildcard_rejected(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="*")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_broad_ipv4_range_rejected(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="0.0.0.0/0")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_broad_ipv6_range_rejected(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="::/0")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_invalid_cidr_rejected(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="not-a-cidr/abc")
        assert s.SSRF_ALLOWED_HOSTS == []

    def test_mixed_valid_and_invalid(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="valid.example.com,*,10.10.0.0/24")
        assert "valid.example.com" in s.SSRF_ALLOWED_HOSTS
        assert "10.10.0.0/24" in s.SSRF_ALLOWED_HOSTS
        assert len(s.SSRF_ALLOWED_HOSTS) == 2

    def test_ipv6_literal_hostname(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="[::1]:8080")
        assert "::1" in s.SSRF_ALLOWED_HOSTS

    def test_lowercased_hostname(self):
        from core.config import Settings

        s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="AUTH.EXAMPLE.COM")
        assert s.SSRF_ALLOWED_HOSTS == ["auth.example.com"]

    def test_bracket_only_hostname_empty_after_strip(self):
        from core.config import Settings

        with _config_log():
            s = Settings(_env_file=None, SSRF_ALLOWED_HOSTS="[]")
        assert s.SSRF_ALLOWED_HOSTS == []


class TestReadSecret:
    """read_secret: env var and Docker secrets file loading."""

    def test_from_env_var(self):
        from core.config import read_secret

        with patch.dict(os.environ, {"MY_SECRET": "direct_value"}):
            result = read_secret("MY_SECRET")

        assert result == "direct_value"

    def test_from_file(self, tmp_path):
        from core.config import read_secret

        secret_file = tmp_path / "my_secret.txt"
        secret_file.write_text("file_value\n")
        secret_file.chmod(0o600)

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(secret_file)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
        ):
            result = read_secret("MY_SECRET")

        assert result == "file_value"

    def test_default_when_not_found(self):
        from core.config import read_secret

        with patch.dict(os.environ, {}):
            result = read_secret("NONEXISTENT", default_value="default_value")

        assert result == "default_value"

    def test_none_when_not_found_no_default(self):
        from core.config import read_secret

        with patch.dict(os.environ, {"SOME_OTHER_VAR": "x"}):
            result = read_secret("NONEXISTENT")

        assert result is None

    def test_file_not_found_raises(self):
        from core.config import read_secret

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": "/secrets/secret.txt"}),
            pytest.raises(OSError, match="Error reading secret file"),
        ):
            read_secret("MY_SECRET")

    def test_file_is_directory_raises(self, tmp_path):
        from core.config import read_secret

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(tmp_path)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            pytest.raises(OSError, match="Error reading secret file"),
        ):
            read_secret("MY_SECRET")

    def test_file_too_large_raises(self, tmp_path):
        from core.config import read_secret

        large_file = tmp_path / "large_secret.txt"
        large_file.write_text("x" * 65537)
        large_file.chmod(0o600)

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(large_file)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            pytest.raises(OSError, match="Error reading secret file"),
        ):
            read_secret("MY_SECRET")

    def test_world_readable_warning(self, tmp_path):
        from core.config import read_secret

        secret_file = tmp_path / "world_readable.txt"
        secret_file.write_text("secret_value\n")
        secret_file.chmod(0o644)

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(secret_file)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            _config_log() as mock_log,
        ):
            result = read_secret("MY_SECRET")

        assert result == "secret_value"
        warning_calls = [m for m in mock_log.messages if "world-readable" in m]
        assert len(warning_calls) >= 1

    def test_empty_file_warning(self, tmp_path):
        from core.config import read_secret

        empty_file = tmp_path / "empty_secret.txt"
        empty_file.write_text("")
        empty_file.chmod(0o600)

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(empty_file)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            _config_log() as mock_log,
        ):
            result = read_secret("MY_SECRET")

        assert result is None
        warning_calls = [m for m in mock_log.messages if "empty" in m]
        assert len(warning_calls) >= 1

    def test_unsafe_path_raises(self):
        from core.config import read_secret

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": "/etc/passwd"}),
            patch.object(core_config.settings, "ENVIRONMENT", "production"),
            pytest.raises(OSError, match="Error reading secret file"),
        ):
            read_secret("MY_SECRET")

    def test_unexpected_exception_during_read_raises(self, tmp_path):
        from core.config import read_secret

        secret_file = tmp_path / "secret.txt"
        secret_file.write_text("value")
        secret_file.chmod(0o600)

        with (
            patch.dict(os.environ, {"MY_SECRET_FILE": str(secret_file)}),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            patch("pathlib.Path.open", side_effect=TypeError("unexpected type")),
            pytest.raises(OSError, match="Unexpected error reading secret"),
        ):
            read_secret("MY_SECRET")


class TestIsSafePath:
    """_is_safe_path: path traversal protection."""

    def test_docker_secrets_path(self):
        from core.config import _is_safe_path

        assert _is_safe_path(Path("/run/secrets/db_password")) is True

    def test_alternative_secrets_path(self):
        from core.config import _is_safe_path

        assert _is_safe_path(Path("/var/run/secrets/db_password")) is True

    def test_custom_secrets_path(self):
        from core.config import _is_safe_path

        assert _is_safe_path(Path("/secrets/my_secret")) is True

    def test_arbitrary_path(self):
        from core.config import _is_safe_path

        assert _is_safe_path(Path("/etc/passwd")) is False

    def test_development_tmp_path(self):
        from core.config import _is_safe_path

        with patch("core.config.settings.ENVIRONMENT", "development"):
            tmp = Path(gettempdir()) / "test_secret"
            result = _is_safe_path(tmp)
        assert result is True

    def test_development_cwd(self):
        from core.config import _is_safe_path

        with patch("core.config.settings.ENVIRONMENT", "development"):
            cwd = Path.cwd().resolve()
            result = _is_safe_path(cwd / "some_file.txt")
        assert result is True

    def test_exception_during_safe_path_check_returns_false(self):
        from core.config import _is_safe_path

        class _EvilPath:
            def __str__(self):
                raise TypeError("evil")

        assert _is_safe_path(_EvilPath()) is False


# A key in standard base64, which spells two of its characters "+" and "/" where URL-safe base64 has "-" and "_".
_STANDARD_BASE64_FERNET_KEY = base64.b64encode(bytes(30) + b"\xfb\xff").decode()


class TestValidateFernetKey:
    """validate_fernet_key: Fernet format validation."""

    def test_valid_key(self):
        from core.config import validate_fernet_key

        key = Fernet.generate_key().decode()
        assert validate_fernet_key(key) is True

    def test_none_key(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key(None) is False

    def test_empty_key(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key("") is False

    def test_invalid_format(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key("not-a-valid-fernet-key") is False

    def test_key_list(self):
        from core.config import validate_fernet_key

        keys = [Fernet.generate_key().decode(), Fernet.generate_key().decode()]
        assert validate_fernet_key(f"{keys[0]}, {keys[1]}") is True

    def test_key_list_with_invalid_entry(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key(f"{Fernet.generate_key().decode()},not-a-valid-fernet-key") is False

    def test_key_list_with_empty_entry(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key(f"{Fernet.generate_key().decode()},") is False

    def test_standard_base64_key(self):
        from core.config import validate_fernet_key

        assert validate_fernet_key(_STANDARD_BASE64_FERNET_KEY) is True

    def test_standard_base64_key_warns_to_rotate(self):
        from core.config import validate_fernet_key

        with _config_log() as log:
            validate_fernet_key(f"{Fernet.generate_key().decode()},{_STANDARD_BASE64_FERNET_KEY}")

        assert "https://docs.endurain.com/tools/#secret-generators" in log.warning_text
        assert "https://docs.endurain.com/getting-started/storage-and-backups/#rotating-the-encryption-key" in (
            log.warning_text
        )

    def test_url_safe_key_does_not_warn(self):
        from core.config import validate_fernet_key

        with _config_log() as log:
            validate_fernet_key(Fernet.generate_key().decode())

        assert log.warnings == []

    def test_invalid_format_logs_the_reason(self):
        from core.config import validate_fernet_key

        with _config_log() as log:
            validate_fernet_key("not-a-valid-fernet-key")

        assert "Fernet key must be 32 url-safe base64-encoded bytes" in log.text


class TestValidateLogLevel:
    """validate_log_level: log level string validation."""

    def test_valid_levels(self):
        from core.config import validate_log_level

        for level in ("critical", "error", "warning", "info", "debug", "trace"):
            assert validate_log_level(level) is True

    def test_case_insensitive(self):
        from core.config import validate_log_level

        assert validate_log_level("INFO") is True
        assert validate_log_level("Debug") is True

    def test_invalid_level(self):
        from core.config import validate_log_level

        assert validate_log_level("invalid") is False


# Keys of 32 characters that use 16 distinct ones.
_VARIED_KEY = "3f9a1c7e5b2d8046a1e3c9f7b5d20846"
_VARIED_KEY_2 = "c81d4f6a2e90b753d1a8f4c6e2b09753"


class TestCheckRequiredEnvVars:
    """check_required_env_vars: startup validation."""

    def _minimal_env(self, **overrides):
        env = {
            "DB_PASSWORD": "dbpass",
            "SECRET_KEY": _VARIED_KEY,
            "FERNET_KEY": Fernet.generate_key().decode(),
            "ENDURAIN_HOST": "http://localhost:8080",
        }
        env.update(overrides)
        return env

    def test_all_required_present(self):
        from core.config import check_required_env_vars

        with (
            patch.dict(os.environ, self._minimal_env(), clear=True),
            _config_log(),
        ):
            check_required_env_vars()

    def test_missing_db_password_raises(self):
        from core.config import check_required_env_vars

        env = self._minimal_env()
        env.pop("DB_PASSWORD", None)
        with (
            patch.dict(os.environ, env, clear=True),
            pytest.raises(OSError, match="Missing required environment variable: DB_PASSWORD"),
        ):
            check_required_env_vars()

    def test_missing_enduraint_host_raises(self):
        from core.config import check_required_env_vars

        env = self._minimal_env()
        env.pop("ENDURAIN_HOST", None)
        with (
            patch.dict(os.environ, env, clear=True),
            pytest.raises(OSError, match="Missing required environment variable: ENDURAIN_HOST"),
        ):
            check_required_env_vars()

    def test_invalid_fernet_key_warns(self):
        from core.config import check_required_env_vars

        with (
            patch.dict(os.environ, self._minimal_env(FERNET_KEY="invalid-key"), clear=True),
            pytest.raises(ValueError, match="FERNET_KEY validation failed"),
        ):
            check_required_env_vars()

    def test_secret_via_file_variant(self):
        from core.config import check_required_env_vars

        with (
            patch.dict(
                os.environ,
                self._minimal_env(
                    DB_PASSWORD_FILE="/run/secrets/db_password", SECRET_KEY_FILE="/run/secrets/secret_key"
                ),
                clear=True,
            ),
            _config_log(),
        ):
            check_required_env_vars()


class TestCheckRequiredDirs:
    """check_required_dirs: directory creation and validation."""

    def test_creates_missing_dirs(self, tmp_path):
        from core.config import check_required_dirs

        test_data = tmp_path / "data"
        with (
            patch("core.config.settings.DATA_DIR", str(test_data)),
            patch("core.config.settings.LOGS_DIR", str(tmp_path / "logs")),
            patch("core.config.settings.FILES_DIR", str(test_data / "activity_files")),
            patch("core.config.SERVER_IMAGES_DIR", str(test_data / "server_images")),
            patch("core.config.FILES_BULK_IMPORT_DIR", str(test_data / "activity_files" / "bulk_import")),
            patch(
                "core.config.FILES_UPLOAD_INCOMING_DIR",
                str(test_data / "activity_files" / "upload_incoming"),
            ),
        ):
            check_required_dirs()

        assert test_data.exists()

    def test_a_directory_another_replica_creates_at_the_same_moment_is_accepted(self, tmp_path, monkeypatch):
        """Replicas sharing a data volume start together: each directory may appear between a check and a create."""
        from pathlib import Path

        from core.config import check_required_dirs

        test_data = tmp_path / "data"
        dirs = {
            "core.config.settings.DATA_DIR": test_data,
            "core.config.settings.LOGS_DIR": tmp_path / "logs",
            "core.config.settings.FILES_DIR": test_data / "files",
            "core.config.SERVER_IMAGES_DIR": test_data / "server_images",
            "core.config.FILES_BULK_IMPORT_DIR": test_data / "files" / "bulk_import",
            "core.config.FILES_UPLOAD_INCOMING_DIR": test_data / "files" / "upload_incoming",
        }
        for path in dirs.values():
            path.mkdir(parents=True, exist_ok=True)
        # Every directory looked missing when checked, and another replica created it right after.
        monkeypatch.setattr(Path, "exists", lambda self: False)
        for target, path in dirs.items():
            monkeypatch.setattr(target, str(path))

        check_required_dirs()

    def test_file_path_where_dir_expected_raises(self, tmp_path):
        from core.config import check_required_dirs

        file_path = tmp_path / "not_a_dir"
        file_path.write_text("this is a file, not a directory")

        with (
            patch("core.config.settings.DATA_DIR", str(file_path)),
            patch("core.config.settings.LOGS_DIR", str(tmp_path / "logs")),
            patch("core.config.settings.FILES_DIR", str(tmp_path / "files")),
            patch("core.config.SERVER_IMAGES_DIR", str(tmp_path / "server_images")),
            patch("core.config.FILES_BULK_IMPORT_DIR", str(tmp_path / "bulk_import")),
            pytest.raises(OSError, match="Required directory is not a directory"),
        ):
            check_required_dirs()


class TestModuleLevelConstants:
    """Module-level derived constants."""

    def test_api_version(self):
        from core.config import API_VERSION

        assert API_VERSION == "v2027.1.0-beta1"

    def test_license_constants(self):
        from core.config import LICENSE_IDENTIFIER, LICENSE_NAME, LICENSE_URL

        assert "AGPL" in LICENSE_IDENTIFIER
        assert LICENSE_NAME == "GNU Affero General Public License v3.0 or later"
        assert "spdx.org" in LICENSE_URL

    def test_root_path(self):
        from core.config import ROOT_PATH

        assert ROOT_PATH == "/api/v1"

    def test_image_dirs(self):
        from core.config import SERVER_IMAGES_DIR, settings

        assert f"{settings.DATA_DIR}/server_images" == SERVER_IMAGES_DIR

    def test_no_user_images_dir(self):
        """User photos live behind the StorageProvider, not a config path."""
        import core.config as core_config

        assert not hasattr(core_config, "USER_IMAGES_DIR")

    def test_supported_file_formats(self):
        from core.config import SUPPORTED_FILE_FORMATS

        assert ".fit" in SUPPORTED_FILE_FORMATS
        assert ".gpx" in SUPPORTED_FILE_FORMATS


#: Variables whose settings moved to the admin UI and are no longer read from the environment.
RETIRED_IN_V0_22_ADMIN_UI = frozenset(
    {
        "READ_NOTIFICATION_RETENTION_DAYS",
        "ACCESS_TOKEN_EXPIRE_MINUTES",
        "REFRESH_TOKEN_EXPIRE_DAYS",
        "SESSION_IDLE_TIMEOUT_ENABLED",
        "SESSION_IDLE_TIMEOUT_HOURS",
        "SESSION_ABSOLUTE_TIMEOUT_HOURS",
        "REVERSE_GEO_PROVIDER",
        "PHOTON_API_HOST",
        "NOMINATIM_API_HOST",
        "PHOTON_API_USE_HTTPS",
        "NOMINATIM_API_USE_HTTPS",
        "GEOCODES_MAPS_API",
        "REVERSE_GEO_RATE_LIMIT",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USERNAME",
        "SMTP_FROM",
        "SMTP_SECURE",
        "SMTP_SECURE_TYPE",
        "SMTP_PASSWORD",
        "SMTP_PASSWORD_FILE",
    }
)


class TestCheckDeprecatedEnvVars:
    """check_deprecated_env_vars: fail-fast on variables retired in v0.19.x to v0.22.0."""

    @patch.dict(os.environ, {}, clear=True)
    def test_no_deprecated_vars_passes_silently(self):
        from core.config import check_deprecated_env_vars

        with _config_log() as mock_log:
            check_deprecated_env_vars()

        assert mock_log.records == []

    @patch.dict(os.environ, {"SOME_CURRENT_VAR": "value"}, clear=True)
    def test_unrelated_var_passes_silently(self):
        from core.config import check_deprecated_env_vars

        with _config_log() as mock_log:
            check_deprecated_env_vars()

        assert mock_log.records == []

    @patch.dict(os.environ, {"FRONTEND_PROTOCOL": "https"}, clear=True)
    def test_frontend_protocol_aborts_with_replacement_hint(self):
        from core.config import check_deprecated_env_vars

        with (
            _config_log() as mock_log,
            pytest.raises(OSError, match="FRONTEND_PROTOCOL"),
        ):
            check_deprecated_env_vars()

        logged = mock_log.text
        assert "FRONTEND_PROTOCOL" in logged
        # Remediation points operators at the replacement variable.
        assert "ENVIRONMENT" in logged

    @patch.dict(os.environ, {"UID": "1000"}, clear=True)
    def test_uid_aborts_with_compose_guidance(self):
        from core.config import check_deprecated_env_vars

        with (
            _config_log() as mock_log,
            pytest.raises(OSError, match="UID"),
        ):
            check_deprecated_env_vars()

        logged = mock_log.text
        assert "docker-compose" in logged

    @patch.dict(
        os.environ,
        {"UID": "1000", "GID": "1000", "FRONTEND_PROTOCOL": "http"},
        clear=True,
    )
    def test_multiple_deprecated_vars_reported_together(self):
        from core.config import check_deprecated_env_vars

        with (
            _config_log() as mock_log,
            pytest.raises(OSError) as exc_info,
        ):
            check_deprecated_env_vars()

        # A single abort lists every offending variable at once so the
        # operator can fix the deployment in one pass.
        message = str(exc_info.value)
        assert "UID" in message
        assert "GID" in message
        assert "FRONTEND_PROTOCOL" in message

        # One header line plus one line per offending variable.
        assert len(mock_log.records) == 4

    @patch.dict(os.environ, {"ALLOWED_REDIRECT_SCHEMES": "endurain"}, clear=True)
    def test_allowed_redirect_schemes_aborts_pointing_to_allowed_redirect_uris(self):
        from core.config import check_deprecated_env_vars

        with (
            _config_log() as mock_log,
            pytest.raises(OSError, match="ALLOWED_REDIRECT_SCHEMES"),
        ):
            check_deprecated_env_vars()

        logged = mock_log.text
        assert "ALLOWED_REDIRECT_URIS" in logged

    @pytest.mark.parametrize("name", sorted(RETIRED_IN_V0_22_ADMIN_UI))
    def test_variable_moved_to_the_admin_ui_aborts_naming_server_settings(self, name):
        from core.config import check_deprecated_env_vars

        with (
            patch.dict(os.environ, {name: "value"}, clear=True),
            _config_log() as mock_log,
            pytest.raises(OSError, match=name),
        ):
            check_deprecated_env_vars()

        logged = mock_log.text
        assert "Server settings" in logged

    @pytest.mark.parametrize("name", ["ALGORITHM", "ALGORITHM_FILE"])
    def test_algorithm_variable_aborts_saying_the_algorithm_is_fixed(self, name):
        from core.config import check_deprecated_env_vars

        with (
            patch.dict(os.environ, {name: "HS256"}, clear=True),
            _config_log() as mock_log,
            pytest.raises(OSError, match=name),
        ):
            check_deprecated_env_vars()

        assert "HS256" in mock_log.text

    def test_mapping_contains_expected_keys(self):
        from core.config import DEPRECATED_ENV_VARS

        assert set(DEPRECATED_ENV_VARS) == {
            "UID",
            "GID",
            "FRONTEND_PROTOCOL",
            "RATE_LIMIT_STORAGE_URI",
            "AUTH_SECURITY_STORAGE_URI",
            "ALLOWED_REDIRECT_SCHEMES",
            "ALGORITHM",
            "ALGORITHM_FILE",
            *RETIRED_IN_V0_22_ADMIN_UI,
        }
        assert all(isinstance(hint, str) and hint for hint in DEPRECATED_ENV_VARS.values())

    def test_the_retired_state_uris_name_their_replacement(self):
        """Silently ignoring these downgrades rate limiting and lockout to per-process memory.

        Both used to point shared ephemeral state at Redis. ``Settings`` sets
        ``extra="ignore"``, so an operator who upgrades without editing their
        ``.env`` would keep the old keys, get no warning, and lose the shared
        buckets that make brute-force protection work across workers.
        """
        from core.config import DEPRECATED_ENV_VARS

        for retired in ("RATE_LIMIT_STORAGE_URI", "AUTH_SECURITY_STORAGE_URI"):
            assert "REDIS_URL" in DEPRECATED_ENV_VARS[retired]


class TestWarnImportedEnvVars:
    """warn_imported_env_vars: a variable the v2027.1 upgrade moved to the server settings warns while it is set."""

    @patch.dict(os.environ, {"SOME_CURRENT_VAR": "value"}, clear=True)
    def test_is_silent_when_none_is_set(self):
        with _config_log() as mock_log:
            core_config.warn_imported_env_vars()

        assert mock_log.records == []

    @pytest.mark.parametrize("name", ["EVENT_LOG_RETENTION_DAYS", "JOBS_RETENTION_DAYS"])
    def test_a_leftover_variable_starts_with_a_warning_naming_its_setting(self, name):
        with patch.dict(os.environ, {name: "30"}, clear=True), _config_log() as mock_log:
            core_config.check_deprecated_env_vars()
            core_config.warn_imported_env_vars()

        (record,) = mock_log.records
        assert record.levelname == "WARNING"
        assert name in record.getMessage()
        assert name.lower() in record.getMessage()

    def test_the_settings_no_longer_read_them(self):
        assert not {"EVENT_LOG_RETENTION_DAYS", "JOBS_RETENTION_DAYS"} & set(core_config.Settings.model_fields)


class TestBulkImportDirectoriesArePerUser:
    def test_each_user_gets_their_own_directory_under_the_base(self):
        with patch("core.config.FILES_BULK_IMPORT_DIR", "/data/bulk_import"):
            assert core_config.bulk_import_dir_for(MOCK_USER_ID) == f"/data/bulk_import/{MOCK_USER_ID}"
            assert core_config.bulk_import_dir_for(OTHER_USER_ID) == f"/data/bulk_import/{OTHER_USER_ID}"

    def test_the_id_is_a_single_path_segment(self):
        with patch("core.config.FILES_BULK_IMPORT_DIR", "/data/bulk_import"):
            directory = core_config.bulk_import_dir_for(uuid.uuid4())
        assert directory.count("/") == "/data/bulk_import".count("/") + 1


class TestEnvironmentValidation:
    """ENVIRONMENT is one of the documented values; a typo must not silently disable production hardening."""

    def test_a_typo_is_rejected_at_settings_load(self):
        from pydantic import ValidationError

        from core.config import Settings

        with pytest.raises(ValidationError, match="ENVIRONMENT"):
            Settings(_env_file=None, ENVIRONMENT="prod")

    @pytest.mark.parametrize("value", ["production", "demo", "development"])
    def test_documented_values_are_accepted(self, value):
        from core.config import Settings

        assert value == Settings(_env_file=None, ENVIRONMENT=value).ENVIRONMENT

    @pytest.mark.parametrize(("value", "deployed"), [("production", True), ("demo", True), ("development", False)])
    def test_the_deployed_check_is_defined_once(self, value, deployed):
        from core.environment import is_deployed_environment

        assert is_deployed_environment(value) is deployed


class TestSecretKeyLength:
    """SECRET_KEY must be at least 32 characters, as the docs require."""

    def test_the_distinct_character_floor_is_ten(self):
        from core.config import MIN_SECRET_KEY_DISTINCT_CHARACTERS

        assert MIN_SECRET_KEY_DISTINCT_CHARACTERS == 10

    def test_a_short_key_stops_startup(self):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(SECRET_KEY="short")
        with (
            patch.dict(os.environ, env, clear=True),
            _config_log(),
            pytest.raises(ValueError, match="SECRET_KEY must be at least 32 characters"),
        ):
            check_required_env_vars()

    def test_every_key_of_a_list_must_be_long_enough(self):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(SECRET_KEY=f"{_VARIED_KEY},short")
        with (
            patch.dict(os.environ, env, clear=True),
            _config_log(),
            pytest.raises(ValueError, match="SECRET_KEY must be at least 32 characters"),
        ):
            check_required_env_vars()

    def test_a_list_of_long_keys_starts(self):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(SECRET_KEY=f"{_VARIED_KEY}, {_VARIED_KEY_2}")
        with patch.dict(os.environ, env, clear=True), _config_log():
            check_required_env_vars()

    def test_an_empty_entry_stops_startup(self):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(SECRET_KEY=f"{_VARIED_KEY},")
        with (
            patch.dict(os.environ, env, clear=True),
            _config_log(),
            pytest.raises(ValueError, match="SECRET_KEY contains an empty entry"),
        ):
            check_required_env_vars()


class TestSecretKeyVariety:
    """SECRET_KEY must use at least 10 distinct characters, so a repeated or patterned key does not start."""

    @staticmethod
    def _start(secret_key):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(SECRET_KEY=secret_key)
        with patch.dict(os.environ, env, clear=True), _config_log():
            check_required_env_vars()

    @pytest.mark.parametrize(
        "key",
        ["x" * 32, "ab" * 16, "012345678" * 4, "abcdefghi" * 4],
        ids=["one-character", "two-characters", "nine-digits", "nine-letters"],
    )
    def test_a_long_key_with_fewer_than_ten_distinct_characters_stops_startup(self, key):
        assert len(key) >= 32
        with pytest.raises(ValueError, match="at least 10 distinct characters"):
            self._start(key)

    def test_the_error_says_why_and_shows_the_generator(self):
        with pytest.raises(ValueError) as error:
            self._start("x" * 32)

        assert "SECRET_KEY" in str(error.value)
        assert "distinct characters" in str(error.value)
        assert "openssl rand -hex 32" in str(error.value)

    def test_every_key_of_a_list_needs_the_variety(self):
        with pytest.raises(ValueError, match="at least 10 distinct characters"):
            self._start(f"{_VARIED_KEY}, {'x' * 32}")

    def test_ten_distinct_characters_start(self):
        self._start("0123456789" * 4)

    def test_a_generated_hex_key_starts(self):
        import secrets

        self._start(secrets.token_hex(32))


class TestPublishedExampleSecrets:
    """The secrets shipped in .env.example are public, so a deployment that keeps one must not start."""

    _SECRET_KEY = "69b85208190c96821050d4ba980a8a95d928ab7e0ebf1a40b8ef6d09fd8367d3"
    _FERNET_KEY = "7NfMMRSCWcoNDSjqBX8WoYH9nTFk1VdQOdZY13po53Y="
    # Fixed, not generated: it is part of a parametrized test id, which every xdist worker must collect alike.
    _OTHER_FERNET_KEY = "2-uSFktqm35FhVLqN-Gx54HPJWu51k4H347Hlb1tERg="
    _DB_PASSWORD = "aee5c0d342f5a88dfe657bff3d21ddb31643cdbedd21177e20ec8524b15e3648"

    @pytest.mark.parametrize(
        ("name", "value", "hint"),
        [
            ("SECRET_KEY", _SECRET_KEY, "openssl rand -hex 32"),
            ("SECRET_KEY", f"{'x' * 32}, {_SECRET_KEY}", "openssl rand -hex 32"),
            ("FERNET_KEY", _FERNET_KEY, "openssl rand -base64 32 | tr '+/' '-_'"),
            ("FERNET_KEY", f"{_OTHER_FERNET_KEY},{_FERNET_KEY}", "openssl rand -base64 32 | tr '+/' '-_'"),
            ("DB_PASSWORD", _DB_PASSWORD, "openssl rand -hex 32"),
        ],
    )
    def test_a_published_value_stops_startup(self, name, value, hint):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env(**{name: value})
        with (
            patch.dict(os.environ, env, clear=True),
            _config_log(),
            pytest.raises(ValueError, match=name) as raised,
        ):
            check_required_env_vars()
        assert hint in str(raised.value)

    def test_a_published_value_read_from_a_file_stops_startup(self, tmp_path):
        from core.config import check_required_env_vars

        secret_file = tmp_path / "db_password"
        secret_file.write_text(self._DB_PASSWORD)
        secret_file.chmod(0o400)
        env = TestCheckRequiredEnvVars()._minimal_env()
        del env["DB_PASSWORD"]
        env["DB_PASSWORD_FILE"] = str(secret_file)
        with (
            patch.dict(os.environ, env, clear=True),
            _config_log(),
            patch.object(core_config.settings, "ENVIRONMENT", "development"),
            pytest.raises(ValueError, match="DB_PASSWORD"),
        ):
            check_required_env_vars()

    def test_other_values_start(self):
        from core.config import check_required_env_vars

        env = TestCheckRequiredEnvVars()._minimal_env()
        with patch.dict(os.environ, env, clear=True), _config_log():
            check_required_env_vars()
