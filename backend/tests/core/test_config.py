"""Tests for application configuration validation."""

from unittest.mock import patch

import jasil.profile as platform_profile
import pytest
from pydantic import ValidationError

import core.config as core_config
from tests.core._logs import capture


def _config_log():
    """Capture what ``core.config`` logs."""
    return capture(core_config.logger)


class TestDeploymentProfileEnforcement:
    """DEPLOYMENT_PROFILE / WEB_WORKERS parsing, resolved_state_uri, and shared-state fail-fast."""

    def test_defaults_to_local_single_worker(self):
        settings = core_config.Settings(_env_file=None)
        assert settings.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.LOCAL
        assert settings.WEB_WORKERS == 1
        assert settings.resolved_deployment_topology.multi_process is False
        assert settings.resolved_state_uri == "memory://"

    def test_storage_uri_defaults_to_local(self):
        settings = core_config.Settings(_env_file=None)
        assert settings.resolved_storage_uri == "local://"

    def test_storage_uri_explicit_value_used(self):
        settings = core_config.Settings(_env_file=None, STORAGE_URI="s3://bucket/thumbs")
        assert settings.resolved_storage_uri == "s3://bucket/thumbs"

    def test_events_uri_defaults_to_memory(self):
        settings = core_config.Settings(_env_file=None)
        assert settings.resolved_events_uri == "memory://"

    def test_events_uri_prefers_explicit_over_redis_url(self):
        settings = core_config.Settings(
            _env_file=None,
            EVENTS_URI="redis://events:6379/1",
            REDIS_URL="redis://shared:6379/0",
        )
        assert settings.resolved_events_uri == "redis://events:6379/1"

    def test_events_uri_falls_back_to_redis_url(self):
        settings = core_config.Settings(_env_file=None, REDIS_URL="redis://shared:6379/0")
        assert settings.resolved_events_uri == "redis://shared:6379/0"

    def test_event_log_enabled_defaults_true(self):
        settings = core_config.Settings(_env_file=None)
        assert settings.EVENT_LOG_ENABLED is True

    def test_event_log_can_be_disabled(self):
        settings = core_config.Settings(_env_file=None, EVENT_LOG_ENABLED=False)
        assert settings.EVENT_LOG_ENABLED is False

    def test_lock_uri_defaults_to_noop_locally(self):
        settings = core_config.Settings(_env_file=None)
        assert settings.resolved_lock_uri == "noop://"

    def test_lock_uri_defaults_to_pg_for_distributed(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            REDIS_URL="redis://shared:6379/0",
            STORAGE_URI="s3://bucket/thumbs",
        )
        assert settings.resolved_lock_uri == "postgres-advisory://"

    def test_lock_uri_explicit_value_used(self):
        settings = core_config.Settings(_env_file=None, LOCK_URI="postgres-advisory://custom")
        assert settings.resolved_lock_uri == "postgres-advisory://custom"

    def test_lock_uri_defaults_to_pg_for_multi_worker(self):
        # A multi-worker local deployment runs more than one process, so the lock
        # default must coordinate via the shared database, not an in-process noop.
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            WEB_WORKERS=2,
            REDIS_URL="redis://shared:6379/0",
        )
        assert settings.resolved_lock_uri == "postgres-advisory://"

    def test_state_uri_precedence_over_redis_url(self):
        settings = core_config.Settings(
            _env_file=None,
            STATE_URI="memory://",
            REDIS_URL="redis://localhost:6379/0",
        )
        assert settings.resolved_state_uri == "memory://"

    def test_redis_url_used_when_state_uri_unset(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            REDIS_URL="redis://localhost:6379/0",
            STORAGE_URI="s3://bucket/thumbs",
        )
        assert settings.resolved_state_uri == "redis://localhost:6379/0"

    def test_profile_parsed_from_env_value(self):
        # development bypasses the topology fail-fast, isolating profile parsing.
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="development",
            DEPLOYMENT_PROFILE=" Distributed ",
        )
        assert settings.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.DISTRIBUTED

    def test_invalid_profile_rejected(self):
        with pytest.raises(ValidationError):
            core_config.Settings(_env_file=None, DEPLOYMENT_PROFILE="distributd")

    def test_distributed_memory_state_fails_fast(self):
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
                STATE_URI="memory://",
            )
        assert "process-local memory" in str(exc_info.value)

    def test_distributed_without_state_config_fails_fast(self):
        with pytest.raises(ValidationError):
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
            )

    def test_multi_worker_memory_state_fails_fast(self):
        with pytest.raises(ValidationError):
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                WEB_WORKERS=2,
                STATE_URI="memory://",
            )

    def test_unrecognized_state_scheme_fails_fast(self):
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
                STATE_URI="postgres://x",
            )
        assert "unrecognized storage scheme" in str(exc_info.value)

    def test_distributed_all_shared_backends_ok(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            REDIS_URL="redis://localhost:6379/0",
            STORAGE_URI="s3://bucket/thumbs",
        )
        assert settings.resolved_deployment_topology.multi_process is True
        assert settings.resolved_state_uri == "redis://localhost:6379/0"
        assert settings.resolved_events_uri == "redis://localhost:6379/0"
        assert settings.resolved_storage_uri == "s3://bucket/thumbs"

    def test_distributed_memory_events_fails_fast(self):
        # State and storage are shared; the event bus falls back to in-process
        # memory (no EVENTS_URI/REDIS_URL) — fatal under the distributed profile.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
                STATE_URI="redis://localhost:6379/0",
                STORAGE_URI="s3://bucket/thumbs",
            )
        assert "EVENTS_URI" in str(exc_info.value)
        assert "process-local memory" in str(exc_info.value)

    def test_distributed_local_storage_fails_fast(self):
        # State and events are shared via REDIS_URL; storage falls back to the
        # local filesystem (no STORAGE_URI) — fatal under the distributed profile.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
                REDIS_URL="redis://localhost:6379/0",
            )
        assert "STORAGE_URI" in str(exc_info.value)
        assert "local filesystem" in str(exc_info.value)

    def test_distributed_without_durable_jobs_fails_fast(self):
        # The Redis bus is best-effort: a crashed consumer's in-flight events are
        # never recovered, so a distributed deployment must use the outbox.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                REDIS_URL="redis://localhost:6379/0",
                STORAGE_URI="s3://bucket/thumbs",
            )
        assert "JOBS_ENABLED" in str(exc_info.value)

    def test_multi_worker_local_storage_stays_local(self):
        # Multiple workers on one host share the disk, so local storage is fine;
        # only the cross-process backends (state, events) must be shared.
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            WEB_WORKERS=2,
            REDIS_URL="redis://localhost:6379/0",
        )
        assert settings.resolved_storage_uri == "local://"
        assert settings.resolved_state_uri == "redis://localhost:6379/0"
        assert settings.resolved_events_uri == "redis://localhost:6379/0"

    def test_log_viewer_enabled_for_single_local_process(self):
        settings = core_config.Settings(_env_file=None, ENVIRONMENT="production")
        assert settings.single_log_writer is True
        assert settings.logs_viewer_enabled is True

    def test_log_viewer_disabled_in_demo(self):
        assert core_config.Settings(_env_file=None, ENVIRONMENT="demo").logs_viewer_enabled is False

    def test_log_viewer_disabled_with_several_web_workers(self):
        settings = core_config.Settings(
            _env_file=None, ENVIRONMENT="production", WEB_WORKERS=2, REDIS_URL="redis://localhost:6379/0"
        )
        assert settings.single_log_writer is False
        assert settings.logs_viewer_enabled is False

    def test_log_viewer_disabled_for_distributed_profile(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            REDIS_URL="redis://localhost:6379/0",
            STORAGE_URI="s3://bucket/thumbs",
            LOCK_URI="postgres-advisory://",
        )
        assert settings.logs_viewer_enabled is False

    def test_distributed_noop_lock_fails_fast(self):
        # State, events, and storage are all shared; an explicit noop lock is the
        # remaining misconfiguration — fatal because replicas would each run jobs.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
                REDIS_URL="redis://localhost:6379/0",
                STORAGE_URI="s3://bucket/thumbs",
                LOCK_URI="noop://",
            )
        assert "LOCK_URI" in str(exc_info.value)
        assert "no-op lock" in str(exc_info.value)

    def test_multi_worker_noop_lock_fails_fast(self):
        # Multi-worker local shares state/events via Redis, but an explicit noop
        # lock still cannot coordinate the scheduler across the worker processes.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                WEB_WORKERS=2,
                REDIS_URL="redis://localhost:6379/0",
                LOCK_URI="noop://",
            )
        assert "LOCK_URI" in str(exc_info.value)

    def test_local_single_worker_memory_ok_in_production(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            STATE_URI="memory://",
        )
        assert settings.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.LOCAL

    def test_development_distributed_memory_not_fatal(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="development",
            DEPLOYMENT_PROFILE="distributed",
            JOBS_ENABLED=True,
            STATE_URI="memory://",
        )
        assert settings.DEPLOYMENT_PROFILE is platform_profile.DeploymentProfile.DISTRIBUTED

    def test_development_multi_worker_warns(self):
        with _config_log() as mock_logger:
            core_config.Settings(_env_file=None, ENVIRONMENT="development", WEB_WORKERS=3)

        assert "WEB_WORKERS>1 or a non-local deployment profile" in mock_logger.warning_text

    def test_development_distributed_warns(self):
        with _config_log() as mock_logger:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="development",
                DEPLOYMENT_PROFILE="distributed",
                JOBS_ENABLED=True,
            )

        assert "WEB_WORKERS>1 or a non-local deployment profile" in mock_logger.warning_text

    def test_development_custom_warns(self):
        with _config_log() as mock_logger:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="development",
                DEPLOYMENT_PROFILE="custom",
                STATE_URI="memory://",
                EVENTS_URI="memory://",
                STORAGE_URI="local://",
                LOCK_URI="noop://",
            )

        assert "WEB_WORKERS>1 or a non-local deployment profile" in mock_logger.warning_text

    def test_development_local_single_worker_is_silent(self):
        with _config_log() as mock_logger:
            core_config.Settings(_env_file=None, ENVIRONMENT="development")

        assert mock_logger.warnings == []

    def test_custom_profile_single_process_memory_not_fatal(self):
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEPLOYMENT_PROFILE="custom",
            STATE_URI="memory://",
            EVENTS_URI="memory://",
            STORAGE_URI="local://",
            LOCK_URI="noop://",
        )
        assert settings.WEB_WORKERS == 1

    def test_custom_profile_multi_process_memory_is_fatal(self):
        # 'custom' promises no defaults, but process-local backends still contradict the processes it declares.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="custom",
                WEB_WORKERS=4,
                STATE_URI="memory://",
                EVENTS_URI="memory://",
                STORAGE_URI="local://",
                LOCK_URI="noop://",
            )
        message = str(exc_info.value)
        assert "STATE_URI resolves to process-local memory" in message
        assert "EVENTS_URI resolves to process-local memory" in message
        assert "LOCK_URI resolves to an in-process no-op lock" in message

    def test_custom_profile_must_name_every_capability(self):
        # Only 'local' carries capability defaults; the substrate refuses to
        # guess for any other profile, so this has to fail here first.
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="custom",
                STATE_URI="memory://",
            )
        assert "STORAGE_URI must be set explicitly" in str(exc_info.value)

    def test_audit_retention_is_not_read_from_the_environment(self, monkeypatch):
        """Retention is an administrator setting in the database; a leftover variable is ignored, not validated."""
        monkeypatch.setenv("AUDIT_RETENTION_DAYS", "1")

        settings = core_config.Settings(_env_file=None)

        assert "AUDIT_RETENTION_DAYS" not in core_config.Settings.model_fields
        assert not hasattr(settings, "AUDIT_RETENTION_DAYS")

    def test_web_workers_invalid_defaults_to_one(self):
        settings = core_config.Settings(_env_file=None, WEB_WORKERS="not-a-number")
        assert settings.WEB_WORKERS == 1

    def test_web_workers_clamped_to_at_least_one(self):
        settings = core_config.Settings(_env_file=None, WEB_WORKERS=0)
        assert settings.WEB_WORKERS == 1


class TestEndurainHostValidation:
    """ENDURAIN_HOST is the token issuer and the base of every link, so only an origin is accepted."""

    @pytest.mark.parametrize(
        "host",
        [
            "endurain.example.com",
            "localhost:8080",
            "ftp://endurain.example.com",
            "https://",
            "http://",
            "https://user@endurain.example.com",
            "https://user:pass@endurain.example.com",
            "https://endurain.example.com/",
            "https://endurain.example.com/endurain",
            "https://endurain.example.com?x=1",
            "https://endurain.example.com#top",
            "https://endurain.example.com:notaport",
        ],
    )
    def test_refuses_a_value_that_is_not_an_origin(self, host):
        with pytest.raises(ValidationError, match="ENDURAIN_HOST"):
            core_config.Settings(_env_file=None, ENDURAIN_HOST=host)

    @pytest.mark.parametrize(
        "host",
        ["https://endurain.example.com", "https://endurain.example.com:8443", "http://192.168.1.10:8080"],
    )
    def test_accepts_an_origin(self, host):
        assert host == core_config.Settings(_env_file=None, ENDURAIN_HOST=host).ENDURAIN_HOST

    def test_the_default_is_accepted(self):
        assert core_config.Settings(_env_file=None).ENDURAIN_HOST == "http://localhost:8080"

    @pytest.mark.parametrize(
        ("host", "canonical"),
        [
            ("HTTPS://Host:443", "https://host"),
            ("https://host", "https://host"),
            ("https://Endurain.Example.COM:443", "https://endurain.example.com"),
            ("HTTP://Host:80", "http://host"),
            ("http://Host:8080", "http://host:8080"),
            ("https://host:80", "https://host:80"),
            ("http://host:443", "http://host:443"),
            ("https://host:", "https://host"),
            ("http://192.168.1.10:8080", "http://192.168.1.10:8080"),
            ("http://[::1]:8080", "http://[::1]:8080"),
            ("HTTPS://[2001:DB8::1]:443", "https://[2001:db8::1]"),
        ],
    )
    def test_returns_the_origin_in_canonical_form(self, host, canonical):
        """Browsers send ``Origin`` in this form, and the issuer is one stable string."""
        assert canonical == core_config.Settings(_env_file=None, ENDURAIN_HOST=host).ENDURAIN_HOST


class TestStartupWarnings:
    """warn_unsafe_settings logs what is allowed but unwise, or ignored."""

    @staticmethod
    def _messages(host: str, environ: dict[str, str] | None = None) -> list[str]:
        with (
            patch.dict("os.environ", environ or {}, clear=True),
            patch.object(core_config.settings, "ENDURAIN_HOST", host),
            _config_log() as logger,
        ):
            core_config.warn_unsafe_settings()
        return logger.warnings

    def test_plain_http_warns(self):
        messages = self._messages("http://endurain.example.com")
        assert len(messages) == 1
        assert "ENDURAIN_HOST" in messages[0]

    @pytest.mark.parametrize("host", ["http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"])
    def test_plain_http_on_loopback_is_silent(self, host):
        assert self._messages(host) == []

    def test_https_is_silent(self):
        assert self._messages("https://endurain.example.com") == []


#: The settings of a deployment with dedicated workers, which ``JOBS_QUEUES`` needs.
_DEDICATED_WORKERS = {"JOBS_ENABLED": True, "JOBS_RUN_IN_PROCESS_WORKER": False, "REDIS_URL": "redis://redis:6379/0"}


class TestJobQueues:
    """``JOBS_QUEUES`` names the queues a dedicated worker serves; unset, it serves them all."""

    def test_unset_serves_every_queue(self):
        assert core_config.Settings(_env_file=None, **_DEDICATED_WORKERS).JOBS_QUEUES is None

    def test_a_comma_separated_list_names_each_queue_once(self):
        settings = core_config.Settings(
            _env_file=None, **_DEDICATED_WORKERS, JOBS_QUEUES=" default , background,enrichment,default"
        )

        assert settings.JOBS_QUEUES == ("default", "background", "enrichment")

    def test_an_empty_value_serves_every_queue(self):
        assert core_config.Settings(_env_file=None, **_DEDICATED_WORKERS, JOBS_QUEUES=" , ").JOBS_QUEUES is None

    def test_an_unknown_queue_is_refused(self):
        with pytest.raises(ValidationError, match="JOBS_QUEUES"):
            core_config.Settings(_env_file=None, **_DEDICATED_WORKERS, JOBS_QUEUES="default,backgrund")

    def test_queues_without_a_dedicated_worker_are_refused(self):
        with pytest.raises(ValidationError, match="JOBS_RUN_IN_PROCESS_WORKER=false"):
            core_config.Settings(_env_file=None, JOBS_ENABLED=True, JOBS_QUEUES="background")


class TestDedicatedScheduler:
    """``SCHEDULER_ENABLED=false`` leaves the recurring work to a process that shares nothing but the backends."""

    def test_the_api_runs_the_scheduler_and_the_migrations_by_default(self):
        settings = core_config.Settings(_env_file=None)

        assert settings.SCHEDULER_ENABLED is True
        assert settings.MIGRATE_ON_STARTUP is True

    @pytest.mark.parametrize(
        "shape",
        [
            _DEDICATED_WORKERS,
            {"JOBS_ENABLED": True, "WEB_WORKERS": 2, "REDIS_URL": "redis://redis:6379/0"},
            {
                "JOBS_ENABLED": True,
                "DEPLOYMENT_PROFILE": "distributed",
                "REDIS_URL": "redis://redis:6379/0",
                "STORAGE_URI": "s3://bucket",
            },
        ],
        ids=["dedicated workers", "several web workers", "distributed"],
    )
    def test_it_may_be_turned_off_with_durable_jobs_and_shared_state(self, shape):
        assert core_config.Settings(_env_file=None, **shape, SCHEDULER_ENABLED=False).SCHEDULER_ENABLED is False

    @pytest.mark.parametrize(
        "shape",
        [
            {},
            {"JOBS_ENABLED": True},
            {"WEB_WORKERS": 2, "REDIS_URL": "redis://redis:6379/0"},
            {"ENVIRONMENT": "development"},
        ],
        ids=["single process", "durable jobs in one process", "no durable jobs", "development"],
    )
    def test_turning_it_off_is_refused_where_another_process_could_not_take_over(self, shape):
        with pytest.raises(ValidationError, match="SCHEDULER_ENABLED=false requires JOBS_ENABLED=true"):
            core_config.Settings(_env_file=None, **shape, SCHEDULER_ENABLED=False)


class TestShutdownDrain:
    """How long the API keeps serving after SIGTERM, so that a load balancer can stop sending it requests first."""

    def test_a_local_deployment_has_no_load_balancer_to_wait_for(self):
        assert core_config.Settings(_env_file=None).resolved_shutdown_drain_seconds == 0

    @pytest.mark.parametrize("profile", ["distributed", "custom"])
    def test_any_other_profile_drains_for_ten_seconds(self, profile):
        settings = core_config.Settings(
            _env_file=None,
            DEPLOYMENT_PROFILE=profile,
            JOBS_ENABLED=True,
            REDIS_URL="redis://redis:6379/0",
            STORAGE_URI="s3://bucket",
            LOCK_URI="postgres-advisory://",
        )

        assert settings.resolved_shutdown_drain_seconds == 10

    @pytest.mark.parametrize("seconds", [0, 25])
    def test_a_set_value_wins(self, seconds):
        settings = core_config.Settings(_env_file=None, SHUTDOWN_DRAIN_SECONDS=seconds)

        assert settings.resolved_shutdown_drain_seconds == seconds

    def test_a_negative_value_is_refused(self):
        with pytest.raises(ValidationError, match="SHUTDOWN_DRAIN_SECONDS"):
            core_config.Settings(_env_file=None, SHUTDOWN_DRAIN_SECONDS=-1)


class TestHealthPort:
    def test_it_defaults_to_8081(self):
        assert core_config.Settings(_env_file=None).HEALTH_PORT == 8081

    @pytest.mark.parametrize("port", [0, 65536])
    def test_a_value_that_is_no_port_is_refused(self, port):
        with pytest.raises(ValidationError, match="HEALTH_PORT"):
            core_config.Settings(_env_file=None, HEALTH_PORT=port)
