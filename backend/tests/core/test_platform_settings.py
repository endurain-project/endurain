"""Tests for the Endurain settings -> JasilSettings translation."""

import jasil.profile as jasil_profile
import jasil.settings as jasil_settings
import pytest
from pydantic import ValidationError

import core.config as core_config
from core.platform_settings import build_jasil_settings


def _build(settings):
    """Translate settings for the tests that do not exercise the local layout."""
    return build_jasil_settings(settings, plain_areas=frozenset(), isolation_preload=())


def _distributed(**overrides):
    """A minimally valid distributed configuration."""
    return core_config.Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEPLOYMENT_PROFILE="distributed",
        REDIS_URL="redis://shared:6379/0",
        STORAGE_URI="s3://bucket/thumbs",
        JOBS_ENABLED=True,
        **overrides,
    )


class TestDeploymentShape:
    def test_local_defaults_leave_uris_unset(self):
        # Unset URIs must reach JASIL as None so its own profile defaults apply;
        # resolving them here would disable the distributed refuse-to-guess check.
        result = _build(core_config.Settings(_env_file=None))

        assert result.profile is jasil_profile.DeploymentProfile.LOCAL
        assert result.state_uri is None
        assert result.storage_uri is None
        assert result.events_uri is None
        assert result.lock_uri is None

    def test_the_realtime_channel_is_endurain_s_own(self):
        # Pub/Sub channels are server-wide: jasil's shared default would cross hints with
        # any other jasil application on the same Redis server.
        assert _build(core_config.Settings(_env_file=None)).realtime_channel == "endurain:realtime"

    def test_realtime_follows_the_events_uri(self):
        result = _build(_distributed())

        assert result.realtime_uri is None
        assert result.resolved_realtime_uri == result.resolved_events_uri == "redis://shared:6379/0"

    def test_profile_and_worker_count_carried_over(self):
        result = _build(_distributed(WEB_WORKERS=4))

        assert result.profile is jasil_profile.DeploymentProfile.DISTRIBUTED
        assert result.web_workers == 4

    def test_data_dir_carried_over(self):
        result = _build(core_config.Settings(_env_file=None, DATA_DIR="/srv/endurain"))

        assert result.data_dir == "/srv/endurain"

    def test_consistency_enforcement_stays_on(self):
        result = _build(core_config.Settings(_env_file=None))

        assert result.enforce_deployment_consistency is True


class TestCapabilityUris:
    def test_redis_url_feeds_state_and_events(self):
        result = _build(_distributed())

        assert result.state_uri == "redis://shared:6379/0"
        assert result.events_uri == "redis://shared:6379/0"

    def test_explicit_uris_win_over_redis_url(self):
        result = _build(
            _distributed(
                STATE_URI="redis://state:6379/1",
                EVENTS_URI="redis://events:6379/2",
            )
        )

        assert result.state_uri == "redis://state:6379/1"
        assert result.events_uri == "redis://events:6379/2"

    def test_storage_uri_carried_over(self):
        result = _build(_distributed())

        assert result.storage_uri == "s3://bucket/thumbs"


class TestStorageSettings:
    def test_plain_areas_carried_over(self):
        result = build_jasil_settings(
            core_config.Settings(_env_file=None),
            plain_areas=frozenset({"activity_files"}),
            isolation_preload=(),
        )

        assert result.storage.local_plain_areas == frozenset({"activity_files"})


class TestIsolationSettings:
    def test_the_preload_is_carried_over_and_every_profile_runs_isolated_calls_in_a_child_process(self):
        result = build_jasil_settings(
            core_config.Settings(_env_file=None),
            plain_areas=frozenset(),
            isolation_preload=("json",),
        )

        assert result.isolation.preload == ("json",)
        assert result.resolved_isolation_uri == "process://"


class TestLockUri:
    def test_explicit_lock_uri_wins(self):
        result = _build(_distributed(LOCK_URI="postgres-advisory://custom"))

        assert result.lock_uri == "postgres-advisory://custom"

    def test_distributed_defaults_to_advisory_lock(self):
        result = _build(_distributed())

        assert result.lock_uri == "postgres-advisory://"

    def test_multi_worker_local_defaults_to_advisory_lock(self):
        # JASIL would default the whole local profile to noop:// and then reject
        # it for a multi-worker topology; Endurain resolves it instead so a
        # multi-worker deployment needs no extra configuration.
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="production",
            WEB_WORKERS=2,
            REDIS_URL="redis://shared:6379/0",
        )

        result = _build(settings)

        assert result.profile is jasil_profile.DeploymentProfile.LOCAL
        assert result.lock_uri == "postgres-advisory://"

    def test_single_process_local_leaves_lock_to_jasil(self):
        result = _build(core_config.Settings(_env_file=None))

        assert result.lock_uri is None


class TestJobSettings:
    def test_defaults_mapped(self):
        result = _build(core_config.Settings(_env_file=None)).jobs

        assert result.enabled is False
        assert result.lease_seconds == 300
        assert result.batch_size == 10
        assert result.poll_interval_seconds == 2.0
        assert result.max_attempts == 5
        assert result.retention_days == 90

    def test_overrides_mapped(self):
        settings = core_config.Settings(
            _env_file=None,
            JOBS_ENABLED=True,
            JOBS_LEASE_SECONDS=120,
            JOBS_BATCH_SIZE=25,
            JOBS_MAX_ATTEMPTS=8,
            JOBS_POLL_INTERVAL_SECONDS=0.5,
            JOBS_RETENTION_DAYS=14,
        )

        result = _build(settings).jobs

        assert result.enabled is True
        assert result.lease_seconds == 120
        assert result.batch_size == 25
        assert result.max_attempts == 8
        assert result.poll_interval_seconds == 0.5
        assert result.retention_days == 14

    def test_backoff_bounds_mapped_without_coercion(self):
        settings = core_config.Settings(
            _env_file=None,
            JOBS_BACKOFF_BASE_SECONDS=7,
            JOBS_BACKOFF_MAX_SECONDS=1800,
        )

        result = _build(settings).jobs

        assert result.backoff_base_seconds == 7
        assert result.backoff_max_seconds == 1800

    @pytest.mark.parametrize(
        "setting_name",
        ["JOBS_BACKOFF_BASE_SECONDS", "JOBS_BACKOFF_MAX_SECONDS"],
    )
    def test_fractional_backoff_bound_rejected_before_translation(self, setting_name):
        with pytest.raises(ValidationError):
            core_config.Settings(_env_file=None, **{setting_name: 0.5})


class TestEventLogSettings:
    def test_defaults_mapped(self):
        result = _build(core_config.Settings(_env_file=None)).event_log

        assert result.enabled is True
        assert result.retention_days == 90

    def test_overrides_mapped(self):
        settings = core_config.Settings(
            _env_file=None,
            EVENT_LOG_ENABLED=False,
            EVENT_LOG_RETENTION_DAYS=0,
        )

        result = _build(settings).event_log

        assert result.enabled is False
        assert result.retention_days == 0


class TestNetworkSettings:
    def test_ssrf_allowlist_mapped_as_tuple(self):
        settings = core_config.Settings(
            _env_file=None,
            SSRF_ALLOWED_HOSTS="auth.example.com,10.1.0.0/16",
        )

        result = _build(settings).network

        assert result.ssrf_allowed_hosts == tuple(settings.SSRF_ALLOWED_HOSTS)

    def test_empty_allowlist_is_empty_tuple(self):
        result = _build(core_config.Settings(_env_file=None)).network

        assert result.ssrf_allowed_hosts == ()


class TestHostCheckIsStrictlyStronger:
    """Whatever ``Settings`` accepts, the substrate must be able to resolve.

    Both sides validate the deployment, and only one of them can name the
    environment variable at fault. So ``Settings._enforce_deployment_topology``
    has to reject a superset of what JASIL would, or a configuration exists that
    boots past the good error and dies on the substrate's. That is not something
    the two implementations show on their own — it only holds if every capability
    JASIL insists on is one the host insisted on first, which is what this
    asserts.
    """

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({}, id="local-defaults"),
            pytest.param({"WEB_WORKERS": 4, "REDIS_URL": "redis://s:6379/0"}, id="local-multi-worker"),
            pytest.param({"LOCK_URI": "postgres-advisory://"}, id="local-explicit-lock"),
            pytest.param(
                {
                    "DEPLOYMENT_PROFILE": "distributed",
                    "REDIS_URL": "redis://s:6379/0",
                    "STORAGE_URI": "s3://b",
                    "JOBS_ENABLED": True,
                },
                id="distributed-via-redis-url",
            ),
            pytest.param(
                {
                    "DEPLOYMENT_PROFILE": "distributed",
                    "STATE_URI": "redis://s:6379/0",
                    "EVENTS_URI": "redis://e:6379/1",
                    "STORAGE_URI": "s3://b",
                    "LOCK_URI": "postgres-advisory://",
                    "JOBS_ENABLED": True,
                },
                id="distributed-fully-explicit",
            ),
            pytest.param(
                {
                    "DEPLOYMENT_PROFILE": "custom",
                    "STATE_URI": "memory://",
                    "EVENTS_URI": "memory://",
                    "STORAGE_URI": "local://",
                    "LOCK_URI": "noop://",
                },
                id="custom-fully-explicit",
            ),
        ],
    )
    def test_every_accepted_configuration_resolves(self, overrides):
        settings = core_config.Settings(_env_file=None, ENVIRONMENT="production", **overrides)

        result = _build(settings)

        # Each ``resolved_*`` raises when JASIL has neither a value nor a default.
        assert result.resolved_state_uri
        assert result.resolved_storage_uri
        assert result.resolved_events_uri
        assert result.resolved_lock_uri

    @pytest.mark.parametrize(
        "missing",
        ["STATE_URI", "EVENTS_URI", "STORAGE_URI", "LOCK_URI"],
    )
    def test_a_non_local_profile_must_name_every_capability(self, missing):
        # The 'custom' profile is exempt from the consistency rules but not from
        # this one, and it is the profile where the two checks used to disagree.
        explicit = {
            "STATE_URI": "memory://",
            "EVENTS_URI": "memory://",
            "STORAGE_URI": "local://",
            "LOCK_URI": "noop://",
        }
        del explicit[missing]

        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(
                _env_file=None,
                ENVIRONMENT="production",
                DEPLOYMENT_PROFILE="custom",
                **explicit,
            )

        assert missing in str(exc_info.value)
        assert "must be set explicitly" in str(exc_info.value)

    def test_development_keeps_the_host_fallbacks(self):
        # The escape hatch: a developer runs the distributed profile with nothing
        # configured, and gets the local backends rather than a boot failure.
        settings = core_config.Settings(
            _env_file=None,
            ENVIRONMENT="development",
            DEPLOYMENT_PROFILE="distributed",
        )

        result = _build(settings)

        assert result.enforce_deployment_consistency is False
        assert result.resolved_state_uri == "memory://"
        assert result.resolved_storage_uri == "local://"
        assert result.resolved_events_uri == "memory://"
        assert result.resolved_lock_uri == "postgres-advisory://"


class TestAuditSettings:
    def test_defaults_mapped(self, monkeypatch):
        monkeypatch.delenv("AUDIT_SIGNING_KEY", raising=False)
        monkeypatch.delenv("AUDIT_SIGNING_KEY_FILE", raising=False)

        result = _build(core_config.Settings(_env_file=None)).audit

        assert result.enabled is True
        assert result.retention_days == 90
        assert result.retention_floor_days == jasil_settings.AuditSettings().retention_floor_days
        assert result.legal_hold is False
        assert result.signing_key is None
        assert result.external_sink_uri is None
        assert result.app_name == "endurain"
        assert result.app_version == core_config.API_VERSION

    def test_overrides_mapped(self, monkeypatch):
        # A valid Ed25519 private key: base64 of 32 bytes.
        signing_key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
        monkeypatch.setenv("AUDIT_SIGNING_KEY", signing_key)
        settings = core_config.Settings(_env_file=None, AUDIT_EXTERNAL_SINK_URI="file:///var/lib/endurain-audit")

        result = _build(settings).audit

        assert result.signing_key == signing_key
        assert result.external_sink_uri == "file:///var/lib/endurain-audit"

    def test_retention_is_not_read_from_the_environment(self, monkeypatch):
        """``AUDIT_RETENTION_DAYS`` is not mapped: the substrate default stands."""
        monkeypatch.setenv("AUDIT_RETENTION_DAYS", "365")

        result = _build(core_config.Settings(_env_file=None)).audit

        assert result.retention_days == jasil_settings.AuditSettings().retention_days
        assert result.legal_hold is False

    def test_an_invalid_signing_key_fails_at_startup(self, monkeypatch):
        monkeypatch.setenv("AUDIT_SIGNING_KEY", "not-a-key")

        with pytest.raises(ValueError, match="signing_key"):
            _build(core_config.Settings(_env_file=None))
