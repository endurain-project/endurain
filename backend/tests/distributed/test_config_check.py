"""``python -m cli check-config --connect`` against the services of a distributed deployment."""

import subprocess
import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parents[2] / "app"


def _check(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "cli", "check-config", "--connect"],
        cwd=_APP_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_deployment_whose_services_answer_passes_before_its_first_start(cluster):
    result = _check(cluster.env(distributed=True))

    assert result.returncode == 0, result.stderr
    assert result.stdout == "The configuration is valid and its services answer.\n"
    assert cluster.scalar("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == 0


def test_a_missing_bucket_is_refused(cluster):
    result = _check({**cluster.env(distributed=True), "STORAGE_URI": "s3://no-such-bucket"})

    assert result.returncode == 1
    assert "The S3 storage check failed" in result.stderr


def test_a_missing_database_is_refused(cluster):
    result = _check({**cluster.env(distributed=True), "DB_DATABASE": "no_such_database"})

    assert result.returncode == 1
    assert "PostgreSQL did not answer" in result.stderr
    assert "no_such_database" in result.stderr
