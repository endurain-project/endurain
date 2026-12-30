"""The administrator's read of the deployment configuration: what it says, who may read it, and what it never holds."""

import base64
import dataclasses

import jasil.settings as jasil_settings
import pytest

import core.config as core_config
import modules.server_settings.deployment_service as deployment_service
from tests._factories.users import make_user
from tests.server_settings.conftest import SETTINGS_URL

DEPLOYMENT_URL = f"{SETTINGS_URL}/deployment"

#: Marks every part of a connection address or key that must not leave the server.
_LEAK = "hunter2"

#: A well-formed Ed25519 private key; the platform refuses any other shape.
_SIGNING_KEY = base64.b64encode(b"k" * 32).decode()

_SECRET_ADDRESSES = {
    "STATE_URI": f"rediss://{_LEAK}-user:{_LEAK}-password@{_LEAK}-state:6379/0",
    "REDIS_URL": f"redis://:{_LEAK}-password@{_LEAK}-redis:6379/0",
    "EVENTS_URI": f"unix://:{_LEAK}-password@/{_LEAK}/redis.sock",
    "STORAGE_URI": f"s3://{_LEAK}-bucket/{_LEAK}-prefix",
    "LOCK_URI": "postgres-advisory://",
    "AUDIT_EXTERNAL_SINK_URI": f"s3://{_LEAK}-audit/{_LEAK}-prefix",
}


def _set(monkeypatch, **values: object) -> None:
    """Give the running process these settings."""
    for name, value in values.items():
        monkeypatch.setattr(core_config.settings, name, value)


def _set_audit(*, signing_key: str | None, external_sink_uri: str | None) -> None:
    """Install the audit settings of the platform, as startup does from the environment."""
    installed = jasil_settings.get_settings()
    audit = dataclasses.replace(installed.audit, signing_key=signing_key, external_sink_uri=external_sink_uri)
    jasil_settings.configure(dataclasses.replace(installed, audit=audit))


def _deployment(**values: object) -> dict:
    """The view of a deployment configured with these values and nothing else."""
    settings = core_config.Settings(_env_file=None, **values)
    return deployment_service.get_deployment(settings, jasil_settings.AuditSettings()).model_dump(mode="json")


@pytest.fixture(autouse=True)
def _no_ambient_configuration(monkeypatch) -> None:
    """Keep the variables of the machine running the tests out of the settings a test builds."""
    for name in core_config.Settings.model_fields:
        monkeypatch.delenv(name, raising=False)


class TestReadDeployment:
    def test_an_administrator_reads_what_the_process_runs_with(self, admin_client, monkeypatch):
        _set(
            monkeypatch,
            WEB_WORKERS=3,
            TZ="Europe/Lisbon",
            LOG_LEVEL="debug",
            JOBS_ENABLED=True,
            JOBS_RUN_IN_PROCESS_WORKER=False,
            JOBS_QUEUES=("default", "enrichment"),
            JOBS_MAX_ATTEMPTS=7,
            JOBS_BACKOFF_BASE_SECONDS=6,
            JOBS_BACKOFF_MAX_SECONDS=600,
            JOBS_LEASE_SECONDS=120,
            JOBS_BATCH_SIZE=20,
            JOBS_POLL_INTERVAL_SECONDS=1.5,
            TRUSTED_PROXIES=["caddy", "10.0.0.0/8"],
            ALLOWED_REDIRECT_URIS={"org.example.b:/callback", "org.example.a:/callback"},
            SSRF_ALLOWED_HOSTS=["photon.internal"],
            CSP_ADDITIONAL_CONNECT_SRC=["https://auth.example.com"],
            HSTS_PRELOAD=True,
            RATE_LIMIT_ENABLED=False,
            ALLOW_API_KEY_QUERY_PARAM=True,
        )

        response = admin_client.get(DEPLOYMENT_URL)

        assert response.status_code == 200
        assert response.json() == {
            "profile": "local",
            "web_workers": 3,
            "public_address": core_config.settings.ENDURAIN_HOST,
            "timezone": "Europe/Lisbon",
            "log_level": "debug",
            "jobs": {
                "enabled": True,
                "in_process_worker": False,
                "queues": ["default", "enrichment"],
                "max_attempts": 7,
                "backoff_base_seconds": 6,
                "backoff_max_seconds": 600,
                "lease_seconds": 120,
                "batch_size": 20,
                "poll_interval_seconds": 1.5,
            },
            "network": {
                "trusted_proxies": ["caddy", "10.0.0.0/8"],
                "allowed_redirect_uris": ["org.example.a:/callback", "org.example.b:/callback"],
                "ssrf_allowed_hosts": ["photon.internal"],
                "csp_additional_connect_src": ["https://auth.example.com"],
                "hsts_preload": True,
                "rate_limit_enabled": False,
                "api_key_query_param_allowed": True,
            },
            "backends": {
                "state": {"kind": "memory", "is_set": False},
                "events": {"kind": "memory", "is_set": False},
                "storage": {"kind": "local", "is_set": False},
                "lock": {"kind": "postgres-advisory", "is_set": False},
            },
            "audit": {"checkpoints_signed": False, "external_copy": None},
        }

    def test_a_configuration_full_of_secrets_leaks_none_of_them(self, admin_client, monkeypatch):
        _set(monkeypatch, **_SECRET_ADDRESSES)
        _set_audit(signing_key=_SIGNING_KEY, external_sink_uri=_SECRET_ADDRESSES["AUDIT_EXTERNAL_SINK_URI"])

        response = admin_client.get(DEPLOYMENT_URL)

        assert response.status_code == 200
        assert _LEAK not in response.text
        assert _SIGNING_KEY not in response.text
        for name in ("SECRET_KEY", "FERNET_KEY", "DB_PASSWORD"):
            secret = core_config.read_secret(name)
            assert secret, f"{name} has no value, so the test proves nothing about it"
            assert secret not in response.text
        body = response.json()
        assert body["backends"] == {
            "state": {"kind": "redis", "is_set": True},
            "events": {"kind": "redis", "is_set": True},
            "storage": {"kind": "s3", "is_set": True},
            "lock": {"kind": "postgres-advisory", "is_set": True},
        }
        assert body["audit"] == {"checkpoints_signed": True, "external_copy": "s3"}

    def test_a_regular_user_is_refused(self, sign_in, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()

        response = sign_in(user).client.get(DEPLOYMENT_URL)

        assert response.status_code == 403
        assert "profile" not in response.json()

    def test_an_anonymous_caller_is_refused(self, client):
        assert client.get(DEPLOYMENT_URL).status_code == 401


class TestGetDeployment:
    def test_the_defaults_are_a_single_process_that_serves_every_queue(self):
        view = _deployment()

        assert (view["profile"], view["web_workers"]) == ("local", 1)
        assert view["jobs"]["queues"] is None
        assert view["backends"]["lock"] == {"kind": "noop", "is_set": False}

    def test_the_shared_redis_address_sets_the_state_and_the_events(self):
        backends = _deployment(REDIS_URL="redis://cache:6379/0")["backends"]

        assert backends["state"] == {"kind": "redis", "is_set": True}
        assert backends["events"] == {"kind": "redis", "is_set": True}

    def test_an_explicit_default_reads_as_set(self):
        backends = _deployment(STORAGE_URI="local://", LOCK_URI="noop://")["backends"]

        assert backends["storage"] == {"kind": "local", "is_set": True}
        assert backends["lock"] == {"kind": "noop", "is_set": True}

    def test_a_file_copy_of_the_checkpoints_names_its_kind_and_not_its_directory(self):
        view = deployment_service.get_deployment(
            core_config.Settings(_env_file=None),
            jasil_settings.AuditSettings(external_sink_uri="file:///mnt/worm"),
        )

        assert view.audit.external_copy == "file"
        assert "worm" not in view.model_dump_json()
