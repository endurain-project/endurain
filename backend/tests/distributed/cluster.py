"""A disposable deployment: API replicas and job workers as real OS processes."""

import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import boto3
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

import migrations.activity_reprocess as activity_reprocess
import modules.activities.activity_thumbnail.subscribers as thumbnail_subscribers
from tests._helpers.stand_ins import GeocodingServer, TileServer

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_APP_DIR = _BACKEND_DIR / "app"
_SUPPORT_DIR = Path(__file__).resolve().parent / "support"

#: Short enough to see a reclaim in a test, long enough to satisfy JASIL's
#: ``lease_seconds >= 3 * heartbeat_interval_seconds`` rule (15 s heartbeat).
LEASE_SECONDS = 60

#: The durable jobs an API process queues by itself when it starts (the thumbnail backfill and activity reprocess
#: requests, one each per hour). How many exist depends on how many processes started and in which hour,
#: not on what a test did, so the counts of a test's jobs leave them out; they must still complete.
STARTUP_SUBSCRIBERS = [
    thumbnail_subscribers.THUMBNAIL_BACKFILL_SUBSCRIBER_ID,
    activity_reprocess.REPROCESS_SUBSCRIBER_ID,
]

#: The durable subscribers of ``activity.created``: the jobs each uploaded activity adds to that of its import.
ACTIVITY_CREATED_SUBSCRIBERS = {
    "activity.notify_created",
    "activity_best_efforts.notify_personal_record",
    "activity_calories.settle_created",
    "activity_geocoding.reverse_geocode",
    "activity_thumbnail.generate",
    "training_load.settle_effort_created",
    "training_threshold_detection.settle_created",
}

_STARTUP_MARKER = "Application startup complete"
_SCHEDULER_MARKER = "Scheduler started"


@dataclass(frozen=True)
class ClusterConfig:
    """The shared infrastructure a deployment runs against."""

    database_url: str
    redis_url: str
    s3_endpoint_url: str
    s3_bucket: str


@dataclass
class _Process:
    label: str
    popen: subprocess.Popen
    log_path: Path
    #: Where it answers HTTP: the API, or the probes of a worker or a scheduler.
    port: int | None = None


#: The public address of the deployment, behind which its replicas listen on their own ports.
PUBLIC_HOST = "http://localhost:8080"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Cluster:
    """API replicas and workers sharing one database, Redis and bucket.

    The database is created fresh (the API migrates it on startup, as in
    production) and dropped on :meth:`close`; every process is killed then too.

    With ``split_roles`` the API neither migrates nor schedules: the first replicas start beside a migration step and
    a scheduler, which do it in processes of their own.
    """

    def __init__(self, config: ClusterConfig, tmp_path: Path, *, name: str, split_roles: bool = False) -> None:
        url = make_url(config.database_url)
        if "test" not in (url.database or ""):
            raise RuntimeError("TEST_DATABASE_URL must name a disposable database whose name contains 'test'")
        self._config = config
        self._url = url
        self._db_name = f"{url.database}_{re.sub(r'\W+', '_', name).lower()}"[:60]
        self._dir = tmp_path
        self._processes: list[_Process] = []
        self._apis = 0
        self._workers = 0
        self._split_roles = split_roles
        #: The latest migration step and the first scheduler of a deployment with split roles.
        self.migration: _Process | None = None
        self.scheduler: _Process | None = None
        self._schedulers = 0
        self._migrations = 0
        self._admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with self._admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{self._db_name}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{self._db_name}"'))
        self.engine: Engine = create_engine(url.set(database=self._db_name))
        self._reset_shared_services()
        #: What the deployment's thumbnails and reverse geocoding call instead of the public OpenStreetMap services.
        self.tiles = TileServer()
        self.tiles.start()
        self.geocoder = GeocodingServer()

    @property
    def redis_url(self) -> str:
        """The Redis every process of the deployment shares."""
        return self._config.redis_url

    # -- environment ---------------------------------------------------------

    def _reset_shared_services(self) -> None:
        import redis

        redis.Redis.from_url(self._config.redis_url).flushdb()
        self._aws_config = self._dir / "aws_config"
        self._aws_config.write_text("[default]\ns3 =\n    addressing_style = path\n")
        self._s3_env = {
            "AWS_ENDPOINT_URL": self._config.s3_endpoint_url,
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "AWS_DEFAULT_REGION": "us-east-1",
            "AWS_CONFIG_FILE": str(self._aws_config),
        }
        with _PatchedEnviron(self._s3_env):
            client = boto3.client("s3")
            if self._config.s3_bucket not in {bucket["Name"] for bucket in client.list_buckets()["Buckets"]}:
                client.create_bucket(Bucket=self._config.s3_bucket)
            for page in client.get_paginator("list_objects_v2").paginate(Bucket=self._config.s3_bucket):
                for obj in page.get("Contents", []):
                    client.delete_object(Bucket=self._config.s3_bucket, Key=obj["Key"])

    def env(self, *, distributed: bool) -> dict[str, str]:
        """The environment of one process of this deployment.

        Every process names the one public address a deployment has, so a token one replica signs carries the
        audience the others check, and enforces the rate limits, as production does (``.env.test`` turns them off
        for the in-process tests).
        """
        env = dict(os.environ)
        for var in ("TEST_DATABASE_URL", "DATABASE_URL"):
            env.pop(var, None)
        data = self._dir / "data"
        for sub in ("files", "logs"):
            (data / sub).mkdir(parents=True, exist_ok=True)
        frontend = self._dir / "frontend"
        frontend.mkdir(exist_ok=True)
        (frontend / "index.html").write_text("<html></html>")
        env.update(
            DB_HOST=self._url.host or "localhost",
            DB_PORT=str(self._url.port or 5432),
            DB_USER=self._url.username or "",
            DB_PASSWORD=self._url.password or "",
            DB_DATABASE=self._db_name,
            SECRET_KEY="test-secret-key-for-testing-purposes-minimum-32-characters-long",
            FERNET_KEY="CDpRchmDIJvecXEB3KTahUnkf8WkLvPXTnrw64JkknQ=",
            DATA_DIR=str(data),
            FILES_DIR=str(data / "files"),
            LOGS_DIR=str(data / "logs"),
            FRONTEND_DIR=str(frontend),
            BACKEND_DIR=str(_BACKEND_DIR),
            ENVIRONMENT="production",
            ENDURAIN_HOST=PUBLIC_HOST,
            RATE_LIMIT_ENABLED="true",
            PYTHONUNBUFFERED="1",
            REDIS_URL=self._config.redis_url,
            JOBS_ENABLED="true",
            JOBS_RUN_IN_PROCESS_WORKER="false",
            JOBS_POLL_INTERVAL_SECONDS="1",
            JOBS_LEASE_SECONDS=str(LEASE_SECONDS),
            DEPLOYMENT_PROFILE="distributed" if distributed else "local",
            SSRF_ALLOWED_HOSTS="127.0.0.1/32",
            # No load balancer sends these replicas requests, so a stop does not wait for one.
            SHUTDOWN_DRAIN_SECONDS="0",
        )
        if self._split_roles:
            env.update(MIGRATE_ON_STARTUP="false", SCHEDULER_ENABLED="false")
        if distributed:
            env.update(STORAGE_URI=f"s3://{self._config.s3_bucket}", **self._s3_env)
        return env

    # -- processes -----------------------------------------------------------

    def _spawn(self, label: str, argv: list[str], env: dict[str, str], *, port: int | None = None) -> _Process:
        log_path = self._dir / f"{label}.log"
        popen = subprocess.Popen(  # noqa: S603 - fixed argv built from this repo's own entry points
            argv,
            cwd=_APP_DIR,
            env=env,
            stdout=log_path.open("w"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        process = _Process(label, popen, log_path, port)
        self._processes.append(process)
        return process

    def _spawn_with_probes(self, label: str, script: str, env: dict[str, str]) -> _Process:
        """Start a process without a web server, its probes on a port of its own: all of them share one host."""
        port = _free_port()
        return self._spawn(label, [sys.executable, script], env | {"HEALTH_PORT": str(port)}, port=port)

    def start_api(self, *, distributed: bool, drain_seconds: int = 0, timeout: float = 150) -> _Process:
        """Start an API replica and wait until it has finished starting up."""
        (process,) = self.start_apis(1, distributed=distributed, drain_seconds=drain_seconds, timeout=timeout)
        return process

    def start_apis(
        self,
        count: int,
        *,
        distributed: bool,
        slow_seconds: float | None = None,
        drain_seconds: int = 0,
        timeout: float = 150,
    ) -> list[_Process]:
        """Start API replicas at the same moment, as a deployment's replicas start, and wait until all are up.

        With ``slow_seconds``, each replica holds a health-poop create in flight that long. With ``drain_seconds``, a
        stopped replica keeps serving that long.
        """
        env = self.env(distributed=distributed) | {"SHUTDOWN_DRAIN_SECONDS": str(drain_seconds)}
        argv = [sys.executable, "-m", "uvicorn", "main:app", "--port"]
        if slow_seconds is not None:
            env["SLOW_SECONDS"] = str(slow_seconds)
            argv = [sys.executable, str(_SUPPORT_DIR / "slow_api.py")]
        processes = []
        for _ in range(count):
            port = _free_port()
            processes.append(self._spawn(f"api{self._apis}", [*argv, str(port)], env, port=port))
            self._apis += 1
        if self._split_roles and self.scheduler is None:
            # Started first, so the replicas find the database empty and wait for the migration step.
            for process in processes:
                self._wait_for_log(process, "waiting for another process to migrate it", timeout)
            self.run_migration(distributed=distributed)
            self.start_scheduler(distributed=distributed)
        for process in processes:
            self._wait_for_log(process, _STARTUP_MARKER, timeout)
        self._use_stand_ins()
        return processes

    def _wait_for_log(self, process: _Process, marker: str, timeout: float) -> None:
        assert self.wait_for(lambda: marker in process.log_path.read_text(), timeout), (
            f"{process.label} never logged {marker!r}:\n{process.log_path.read_text()[-2000:]}"
        )

    def run_migration(self, *, distributed: bool, timeout: float = 150) -> _Process:
        """Run the migration step (``APP_ROLE=migrate``) until it exits."""
        process = self._spawn(
            f"migrate{self._migrations}", [sys.executable, "migrate.py"], self.env(distributed=distributed)
        )
        self._migrations += 1
        process.popen.wait(timeout=timeout)
        self.migration = process
        return process

    def start_scheduler(self, *, distributed: bool, eager: bool = False, timeout: float = 150) -> _Process:
        """Start a dedicated scheduler and wait until it runs, optionally one whose locked jobs are due at once."""
        env = self.env(distributed=distributed)
        script = "scheduler.py"
        if eager:
            env["LOG_LEVEL"] = "debug"
            script = str(_SUPPORT_DIR / "eager_scheduler.py")
        process = self._spawn_with_probes(f"scheduler{self._schedulers}", script, env)
        self._schedulers += 1
        self.scheduler = self.scheduler or process
        self._wait_for_log(process, _SCHEDULER_MARKER, timeout)
        return process

    def startup_log(self, api: _Process) -> str:
        """The log of the process that ran the startup tasks: the API replica, or the scheduler with split roles."""
        return self.log(self.scheduler or api)

    def _use_stand_ins(self) -> None:
        """Point the migrated server settings at the loopback tile and geocoding stand-ins.

        The geocoding rate limit stays at its default of one lookup a second. Processes read these settings per job
        (geocoding reuses them for a few seconds), and no upload exists before a test drives one.
        """
        with self.engine.begin() as connection:
            updated = connection.execute(
                text(
                    "UPDATE server_settings SET tileserver_url = :tiles, geocoding_host = :geocoder, "
                    "geocoding_use_https = false"
                ),
                {"tiles": self.tiles.url(), "geocoder": f"127.0.0.1:{self.geocoder.port}"},
            )
        assert updated.rowcount == 1, "the migrated database holds one server_settings row"

    def start_worker(
        self, *, distributed: bool, slow_seconds: float | None = None, queues: str | None = None
    ) -> _Process:
        """Start a durable-job worker, optionally one whose upload processing is delayed or that serves some queues."""
        env = self.env(distributed=distributed)
        if queues is not None:
            env["JOBS_QUEUES"] = queues
        script = "worker.py"
        if slow_seconds is not None:
            env["SLOW_SECONDS"] = str(slow_seconds)
            script = str(_SUPPORT_DIR / "slow_worker.py")
        process = self._spawn_with_probes(f"worker{self._workers}", script, env)
        self._workers += 1
        return process

    @staticmethod
    def kill(process: _Process) -> None:
        """SIGKILL a process and everything it started, with no chance to clean up."""
        os.killpg(process.popen.pid, signal.SIGKILL)
        process.popen.wait(timeout=10)

    def log(self, process: _Process) -> str:
        return process.log_path.read_text()

    def error_lines(self) -> list[str]:
        """Every error-level or traceback line any process has logged."""
        return [
            f"{process.label}: {line[:200]}"
            for process in self._processes
            for line in process.log_path.read_text().splitlines()
            if '"level": "ERROR"' in line or "Traceback" in line
        ]

    # -- driving and observing ----------------------------------------------

    def accept_uploads(self, count: int, tag: str, *, distributed: bool) -> list[str]:
        """Accept GPX uploads the way an API replica does and return their job ids."""
        result = subprocess.run(  # noqa: S603 - fixed argv built from this repo's own entry points
            [sys.executable, str(_SUPPORT_DIR / "accept_uploads.py"), str(count), tag],
            cwd=_APP_DIR,
            env=self.env(distributed=distributed),
            capture_output=True,
            text=True,
            timeout=120,
        )
        line = next((line for line in result.stdout.splitlines() if line.startswith("JOBS ")), None)
        assert line is not None, f"upload driver failed:\n{result.stderr[-2000:]}"
        return json.loads(line.removeprefix("JOBS "))

    def query(self, sql: str, **params) -> list[tuple]:
        with self.engine.connect() as connection:
            return [tuple(row) for row in connection.execute(text(sql), params)]

    def scalar(self, sql: str, **params):
        return self.query(sql, **params)[0][0]

    def job_status(self, job_id: str) -> str:
        return self.scalar("SELECT status FROM activity_ingestion_jobs WHERE id = :id", id=job_id)

    @staticmethod
    def wait_for(condition: Callable[[], object], timeout: float, interval: float = 0.5) -> bool:
        """Poll ``condition`` until it is truthy or ``timeout`` seconds pass."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(interval)
        return bool(condition())

    def wait_for_uploads(self, job_ids: list[str], timeout: float = 120) -> bool:
        """Wait until every upload job is terminal; returns whether they all got there."""
        return self.wait_for(lambda: all(self.job_status(job) in ("completed", "failed") for job in job_ids), timeout)

    def wait_for_durable_jobs(self, expected: int, timeout: float = 90) -> bool:
        """Wait until exactly ``expected`` durable jobs exist besides the startup ones, and every job has completed.

        The count matters: the upload job completes before the outbox relay has
        turned its ``activity.created`` into the derived jobs, so "nothing is open"
        is also true in that gap. The startup jobs (:data:`STARTUP_SUBSCRIBERS`)
        are not counted but must complete as well.
        """
        return self.wait_for(
            lambda: (
                self.scalar(
                    "SELECT count(*) FROM jasil_processing_jobs WHERE subscriber_id <> ALL(:startup)",
                    startup=STARTUP_SUBSCRIBERS,
                )
                == expected
                and self.scalar("SELECT count(*) FROM jasil_processing_jobs WHERE status <> 'completed'") == 0
            ),
            timeout,
        )

    # -- teardown ------------------------------------------------------------

    def close(self) -> None:
        for process in self._processes:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.popen.pid, signal.SIGTERM)
        for process in self._processes:
            try:
                process.popen.wait(timeout=20)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.popen.pid, signal.SIGKILL)
        self.tiles.stop()
        self.geocoder.stop()
        self.engine.dispose()
        with self._admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{self._db_name}" WITH (FORCE)'))
        self._admin.dispose()


class _PatchedEnviron:
    """Set environment variables for a block, then restore them."""

    def __init__(self, values: dict[str, str]) -> None:
        self._values = values
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> None:
        for key, value in self._values.items():
            self._saved[key] = os.environ.get(key)
            os.environ[key] = value

    def __exit__(self, *_exc) -> None:
        for key, old in self._saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
