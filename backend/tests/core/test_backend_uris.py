"""The addresses of the platform's backends are refused by the settings whenever the platform would refuse them."""

import jasil.container as platform_container
import pytest
from pydantic import ValidationError

import core.config as core_config
from core.platform_settings import build_jasil_settings

#: Marks the part of an address that may hold a password.
_LEAK = "hunter2"

_REFUSED = [
    pytest.param({"STATE_URI": "memcached://cache"}, "STATE_URI has the unsupported scheme 'memcached'", id="state"),
    pytest.param({"STATE_URI": "none://"}, "STATE_URI has the unsupported scheme 'none'", id="state-disabled"),
    pytest.param({"EVENTS_URI": "amqp://bus"}, "EVENTS_URI has the unsupported scheme 'amqp'", id="events"),
    pytest.param({"REDIS_URL": "http://cache"}, "REDIS_URL has the unsupported scheme 'http'", id="redis-url"),
    pytest.param({"REDIS_URL": "REDIS://cache"}, "REDIS_URL has the unsupported scheme 'REDIS'", id="upper-case"),
    pytest.param({"LOCK_URI": "etcd://lock"}, "LOCK_URI has the unsupported scheme 'etcd'", id="lock"),
    pytest.param(
        {"LOCK_URI": f"postgres-advisory://user:{_LEAK}@db/endurain"},
        "LOCK_URI takes nothing after postgres-advisory://",
        id="lock-address",
    ),
    pytest.param({"LOCK_URI": "noop://x"}, "LOCK_URI takes nothing after noop://", id="lock-noop-address"),
    pytest.param({"STORAGE_URI": "gcs://bucket"}, "STORAGE_URI has the unsupported scheme 'gcs'", id="storage"),
    pytest.param({"STORAGE_URI": f"/{_LEAK}"}, "STORAGE_URI is not a scheme://... address", id="no-scheme"),
    pytest.param(
        {"REDIS_URL": f"redis://:{_LEAK}@cache:port/0"}, "REDIS_URL is not a valid Redis address", id="redis-port"
    ),
    pytest.param(
        {"REDIS_URL": f"redis://:{_LEAK}/x@cache/0"}, "REDIS_URL is not a valid Redis address", id="redis-unescaped"
    ),
    pytest.param({"STORAGE_URI": "s3://"}, "STORAGE_URI has no bucket", id="s3-no-bucket"),
    pytest.param(
        {"STORAGE_URI": f"s3://key:{_LEAK}@bucket"}, "STORAGE_URI must not carry credentials", id="s3-credentials"
    ),
    pytest.param(
        {"STORAGE_URI": "s3://bucket?endpoint_url=minio:9000"},
        "STORAGE_URI has an endpoint_url that is not an http(s):// address",
        id="s3-endpoint",
    ),
    pytest.param(
        {"STORAGE_URI": f"s3://bucket?endpoint_url=https://key:{_LEAK}@minio"},
        "STORAGE_URI has an endpoint_url that carries credentials",
        id="s3-endpoint-credentials",
    ),
    pytest.param({"STORAGE_URI": "s3://[bucket"}, "STORAGE_URI is not a valid address", id="s3-malformed"),
    pytest.param(
        {"AUDIT_EXTERNAL_SINK_URI": "ftp://audit"},
        "AUDIT_EXTERNAL_SINK_URI has the unsupported scheme 'ftp'",
        id="audit",
    ),
    pytest.param(
        {"AUDIT_EXTERNAL_SINK_URI": "file://audit"},
        "AUDIT_EXTERNAL_SINK_URI must be file:///absolute/directory",
        id="audit-relative",
    ),
    pytest.param(
        {"AUDIT_EXTERNAL_SINK_URI": "s3://"}, "AUDIT_EXTERNAL_SINK_URI has no bucket", id="audit-s3-no-bucket"
    ),
]


@pytest.fixture(autouse=True)
def _no_ambient_configuration(monkeypatch) -> None:
    """Keep the variables of the machine running the tests out of the settings a test builds."""
    for name in core_config.Settings.model_fields:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("environment", ["production", "development"])
@pytest.mark.parametrize(("values", "message"), _REFUSED)
def test_an_address_no_backend_serves_is_refused_by_its_variable_without_being_repeated(values, message, environment):
    with pytest.raises(ValidationError) as exc_info:
        core_config.Settings(_env_file=None, ENVIRONMENT=environment, **values)

    assert message in str(exc_info.value)
    assert _LEAK not in str(exc_info.value)


@pytest.mark.parametrize(("values", "message"), _REFUSED)
def test_the_platform_refuses_the_same_address(values, message, tmp_path):
    """The rules restate the platform's, so an address it accepts must not be refused here."""
    settings = core_config.Settings(_env_file=None, DATA_DIR=str(tmp_path)).model_copy(update=values)

    with pytest.raises((ValueError, RuntimeError)) as exc_info:
        platform_container.build_platform(
            build_jasil_settings(settings, plain_areas=frozenset(), isolation_preload=())
        ).close()

    assert "Unable to initialize" not in str(exc_info.value) or "malformed" in str(exc_info.value)


@pytest.mark.parametrize(
    "values",
    [
        {"STATE_URI": "", "REDIS_URL": "", "STORAGE_URI": "", "AUDIT_EXTERNAL_SINK_URI": ""},
        {"REDIS_URL": "rediss://user:p%40ss@cache:6380/1"},
        {"REDIS_URL": "unix:///run/redis.sock"},
        {"STORAGE_URI": "s3://bucket/prefix?region=eu-west-1&endpoint_url=https://minio:9000"},
        {"STORAGE_URI": "local://data"},
        {"AUDIT_EXTERNAL_SINK_URI": "file:///var/lib/audit"},
        {"AUDIT_EXTERNAL_SINK_URI": "s3://audit/copies"},
        # Nothing reads REDIS_URL once both capabilities that fall back to it are set.
        {"REDIS_URL": "unused", "STATE_URI": "memory://", "EVENTS_URI": "memory://"},
    ],
    ids=["blank", "rediss", "unix", "s3", "local", "audit-file", "audit-s3", "unused-redis-url"],
)
def test_an_address_a_backend_serves_is_accepted(values):
    core_config.Settings(_env_file=None, **values)


def test_an_audit_copy_on_one_node_s_disk_is_refused_for_a_distributed_deployment():
    with pytest.raises(ValidationError, match="AUDIT_EXTERNAL_SINK_URI resolves to a local directory"):
        core_config.Settings(
            _env_file=None,
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            REDIS_URL="redis://cache:6379/0",
            STORAGE_URI="s3://bucket",
            AUDIT_EXTERNAL_SINK_URI="file:///var/lib/audit",
        )
