"""``python -m cli check-config``: what a deploy pipeline sees, run as the process it runs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

import cli
import config_check
import core.config as core_config

_APP_DIR = Path(__file__).resolve().parents[1] / "app"
_START_SH = Path(__file__).resolve().parents[2] / "docker" / "start.sh"

#: Marks every secret of the configurations below.
_LEAK = "hunter2"

#: A port nothing listens on, so a check that connects fails at once.
_CLOSED = "127.0.0.1:1"

_VALID = {
    "DB_PASSWORD": f"{_LEAK}-database",
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "1",
    "SECRET_KEY": f"{_LEAK}-0123456789abcdef0123456789abcdef",
    "FERNET_KEY": "CDpRchmDIJvecXEB3KTahUnkf8WkLvPXTnrw64JkknQ=",
    "ENDURAIN_HOST": "https://endurain.example.com",
}

_DISTRIBUTED = {
    "DEPLOYMENT_PROFILE": "distributed",
    "JOBS_ENABLED": "true",
    "JOBS_RUN_IN_PROCESS_WORKER": "false",
    "REDIS_URL": f"redis://:{_LEAK}@{_CLOSED}/0",
    "STORAGE_URI": "s3://bucket/prefix",
}


@pytest.fixture
def check(tmp_path):
    """Run the command in a process that has only the given variables, as a container has."""

    def run(*args: str, without: tuple[str, ...] = (), **variables: str) -> subprocess.CompletedProcess[str]:
        directories = {"DATA_DIR": str(tmp_path / "data"), "LOGS_DIR": str(tmp_path / "logs")}
        env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(_APP_DIR), **directories, **_VALID, **variables}
        for name in without:
            del env[name]
        # Run outside the application directory, so a developer's .env there is not read.
        result = subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "cli", "check-config", *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert _LEAK not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        assert list(tmp_path.iterdir()) == [], "the check created files"
        return result

    return run


@pytest.mark.parametrize(
    "variables",
    [
        {},
        _DISTRIBUTED,
        {**_DISTRIBUTED, "APP_ROLE": "worker", "JOBS_QUEUES": "default"},
        {"APP_ROLE": "migrate"},
        {**_DISTRIBUTED, "APP_ROLE": "scheduler"},
        {**_DISTRIBUTED, "MIGRATE_ON_STARTUP": "false", "SCHEDULER_ENABLED": "false"},
    ],
    ids=["local", "distributed", "worker", "migrate", "scheduler", "split api"],
)
def test_a_valid_configuration_passes_without_connecting_to_anything(check, variables):
    result = check(**variables)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "The configuration is valid.\n"


@pytest.mark.parametrize(
    ("variables", "message"),
    [
        ({"WEB_WORKERS": "2"}, "resolves to process-local memory"),
        ({**_DISTRIBUTED, "STORAGE_URI": "local://"}, "STORAGE_URI resolves to"),
        ({**_DISTRIBUTED, "JOBS_ENABLED": "false"}, "JOBS_ENABLED must be true"),
        ({**_DISTRIBUTED, "LOCK_URI": "noop://"}, "LOCK_URI resolves to"),
        ({"DEPLOYMENT_PROFILE": "custom"}, "STATE_URI/REDIS_URL must be set explicitly"),
        ({"DEPLOYMENT_PROFILE": "cluster"}, "DEPLOYMENT_PROFILE: Invalid deployment profile 'cluster'"),
        ({"JOBS_ENABLED": "maybe"}, "JOBS_ENABLED: Input should be a valid boolean"),
        ({"STORAGE_URI": "gcs://bucket"}, "STORAGE_URI has the unsupported scheme 'gcs'"),
        ({"JOBS_QUEUES": "slow"}, "JOBS_QUEUES names unknown queues ['slow']"),
        ({"JOBS_QUEUES": "default"}, "JOBS_QUEUES selects the queues of a dedicated worker"),
        ({"JOBS_LEASE_SECONDS": "10"}, "jobs.lease_seconds (10) must be at least three heartbeat intervals"),
        ({"AUDIT_SIGNING_KEY": _LEAK}, "audit.signing_key must be the base64 of a 32-byte Ed25519 private key"),
        ({"SECRET_KEY": "short"}, "SECRET_KEY must be at least 32 characters"),
        ({"FERNET_KEY": "short"}, "FERNET_KEY validation failed"),
        ({"DB_PASSWORD": ""}, "DB_PASSWORD is not configured"),
        ({"DB_PORT": "abc"}, "invalid literal for int()"),
        ({"SMTP_HOST": "mail"}, "Deprecated environment variable(s) in use: SMTP_HOST"),
        ({"APP_ROLE": "worker"}, "APP_ROLE=worker requires JOBS_ENABLED=true"),
        ({"APP_ROLE": "scheduler"}, "APP_ROLE=scheduler requires JOBS_ENABLED=true"),
        ({"SCHEDULER_ENABLED": "false"}, "SCHEDULER_ENABLED=false requires JOBS_ENABLED=true"),
        ({"APP_ROLE": "cron"}, "Invalid APP_ROLE 'cron'. Supported roles: api, worker, scheduler, migrate."),
        ({"BEHIND_PROXY": "true"}, "BEHIND_PROXY=true requires TRUSTED_PROXIES"),
    ],
)
def test_a_refused_configuration_fails_with_the_message_of_startup(check, variables, message):
    result = check(**variables)

    assert result.returncode == 1
    assert message in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("name", ["DB_PASSWORD", "SECRET_KEY", "FERNET_KEY", "ENDURAIN_HOST"])
def test_a_missing_required_variable_is_named(check, name):
    result = check(without=(name,))

    assert result.returncode == 1
    assert f"Missing required environment variable: {name}" in result.stderr


def test_every_problem_is_reported_in_one_run(check):
    result = check(JOBS_LEASE_SECONDS="10", SMTP_HOST="mail", APP_ROLE="worker", without=("SECRET_KEY",))

    assert result.returncode == 1
    for message in (
        "jobs.lease_seconds",
        "SMTP_HOST",
        "APP_ROLE=worker requires",
        "Missing required environment variable: SECRET_KEY",
    ):
        assert message in result.stderr


def test_several_invalid_settings_are_reported_together_with_the_role(check):
    result = check(JOBS_ENABLED="maybe", ENDURAIN_HOST="nowhere", APP_ROLE="cron")

    assert result.returncode == 1
    for message in ("JOBS_ENABLED: ", "ENDURAIN_HOST: ", "Invalid APP_ROLE"):
        assert message in result.stderr


def test_connect_reports_the_services_that_do_not_answer(check):
    result = check("--connect", REDIS_URL=f"redis://:{_LEAK}@{_CLOSED}/0")

    assert result.returncode == 1
    assert "PostgreSQL did not answer" in result.stderr
    assert "Unable to initialize Redis storage" in result.stderr


def test_connect_does_not_connect_with_a_refused_configuration(check):
    result = check("--connect", JOBS_LEASE_SECONDS="10")

    assert result.returncode == 1
    assert "PostgreSQL" not in result.stderr


@pytest.mark.parametrize(
    ("variables", "problems"),
    [
        ({}, []),
        ({"APP_ROLE": ""}, []),
        ({"BEHIND_PROXY": "true", "TRUSTED_PROXIES": "caddy"}, []),
        ({"BEHIND_PROXY": "true", "FORWARDED_ALLOW_IPS": "10.0.0.1"}, []),
        ({"BEHIND_PROXY": "true", "APP_ROLE": "worker"}, []),
        ({"BEHIND_PROXY": "true", "TRUSTED_PROXIES": " , "}, [config_check.PROXY_PROBLEM]),
        ({"APP_ROLE": "cron"}, ["Invalid APP_ROLE 'cron'. Supported roles: api, worker, scheduler, migrate."]),
    ],
)
def test_the_role_is_held_to_the_rules_of_the_start_script(variables, problems):
    assert config_check.role_problems(variables) == problems


def test_a_variable_the_upgrade_imports_passes_with_a_warning(check):
    result = check(JOBS_RETENTION_DAYS="30")

    assert result.returncode == 0, result.stderr
    assert "JOBS_RETENTION_DAYS" in result.stderr


def test_the_role_messages_are_the_ones_the_start_script_prints():
    script = _START_SH.read_text()

    assert config_check.PROXY_PROBLEM in script
    assert "Invalid APP_ROLE '$APP_ROLE'. Supported roles: api, worker, scheduler, migrate." in script


class TestInProcess:
    """The command inside the test process, whose environment has the secrets of the harness."""

    @pytest.fixture(autouse=True)
    def _public_address(self, monkeypatch):
        monkeypatch.setenv("ENDURAIN_HOST", _VALID["ENDURAIN_HOST"])

    def test_a_valid_environment_passes(self, capsys):
        assert cli.main(["check-config"]) == 0

        assert capsys.readouterr().out == "The configuration is valid.\n"

    def test_a_worker_without_durable_jobs_and_a_retired_variable_are_both_reported(self, monkeypatch, capsys):
        monkeypatch.setenv("APP_ROLE", "worker")
        monkeypatch.setenv("SMTP_HOST", "mail")
        monkeypatch.setattr(core_config.settings, "JOBS_ENABLED", False)

        assert cli.main(["check-config"]) == 1

        err = capsys.readouterr().err
        assert "APP_ROLE=worker requires JOBS_ENABLED=true" in err
        assert "SMTP_HOST" in err

    def test_connect_passes_when_the_database_answers_and_nothing_else_is_configured(self, committed_sessions, capsys):
        assert cli.main(["check-config", "--connect"]) == 0

        assert capsys.readouterr().out == "The configuration is valid and its services answer.\n"

    def test_connect_names_a_redis_that_does_not_answer(self, committed_sessions, monkeypatch, capsys):
        monkeypatch.setattr(core_config.settings, "REDIS_URL", f"redis://{_CLOSED}/0")

        assert cli.main(["check-config", "--connect"]) == 1

        assert capsys.readouterr().err == (
            "The configuration is not valid:\n- Unable to initialize Redis storage for platform state.\n"
        )

    def test_connect_names_an_s3_storage_that_does_not_answer(self, committed_sessions, monkeypatch, capsys):
        for name, value in (("ACCESS_KEY_ID", "key"), ("SECRET_ACCESS_KEY", _LEAK), ("DEFAULT_REGION", "us-east-1")):
            monkeypatch.setenv(f"AWS_{name}", value)
        monkeypatch.setattr(core_config.settings, "STORAGE_URI", f"s3://bucket?endpoint_url=http://{_CLOSED}")

        assert cli.main(["check-config", "--connect"]) == 1

        err = capsys.readouterr().err
        assert "The S3 storage check failed" in err
        assert _LEAK not in err

    def test_every_refused_setting_gets_a_message_led_by_its_variable(self):
        with pytest.raises(ValidationError) as exc_info:
            core_config.Settings(_env_file=None, JOBS_ENABLED="maybe", ENDURAIN_HOST="nowhere")

        problems = config_check.settings_problems(exc_info.value)

        assert [problem.split(": ")[0] for problem in problems] == ["ENDURAIN_HOST", "JOBS_ENABLED"]
