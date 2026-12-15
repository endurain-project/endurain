"""Check the database against the invariants a distributed Endurain must keep under load.

Read-only: the connection is opened read-only and nothing is written but ``results/<run>/invariants.json``. Exits
non-zero when an invariant is violated.

    uv run python invariants.py --run smoke

The idempotency records themselves live in the platform state (Redis), not in a table, so the check reads their
effect: the records the run created under a key must number exactly one per key. The expected counts come from
``results/<run>/ledger.json``, which the Locust run wrote (with the counters of the stub providers). A missing ledger,
or one that records nothing created, is a violation: the counts would then match a run that exercised nothing.

A dead-lettered job is a violation: the stub providers answer thumbnails, geocoding and Strava, so nothing should
give up. ``--fault`` is for a run that injected a fault on purpose; it reports dead-letters and failed refresh
attempts instead of failing on them.

``--since`` is the database time the run started: a stack that several runs share (the ``scale`` profile's steps, the
fault scenarios) keeps the earlier runs' rows, so every check of what was done looks at the work since then only.

What a foreign key or a unique index already guarantees is not checked again: the checks look at what the database
cannot enforce, the answers the clients saw and the blobs in storage.
"""

import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

HERE = Path(__file__).resolve().parent
#: The lists of the ledger that hold what a run created; a run that fills none of them exercised nothing.
LEDGER_RECORDS = ("gears", "weights", "steps", "uploads", "refreshes", "lifecycles")
#: The secrets ``run.sh`` makes for the stack, among them the database password.
SECRETS_FILE = HERE / ".env.secrets"


def database_url() -> str:
    """Return the stack's database URL: ``LOADTEST_DATABASE_URL``, or the published port with the stack's password."""
    if url := os.environ.get("LOADTEST_DATABASE_URL"):
        return url
    secrets = dict(
        line.split("=", 1) for line in SECRETS_FILE.read_text().splitlines() if "=" in line and not line.startswith("#")
    )
    return f"postgresql://endurain:{secrets['POSTGRES_PASSWORD']}@127.0.0.1:15432/endurain"


#: The server refuses an upload past this many open ones per user.
UPLOAD_CAP = 10
#: Seconds past its lease (or past becoming due) after which a job counts as stuck; the reaper runs every minute.
STUCK_GRACE_SECONDS = 180
#: Seconds without progress after which the drain wait gives up. A killed worker's jobs wait for the lease (45 s) and the
#: reaper (every minute) before anyone finishes one, about 105 s; 180 s covers that with margin and equals the stuck grace.
#: It is also the look-ahead: a job that becomes available within it is waited for, a later one is only reported.
STALL_SECONDS = 180.0

#: The stack's compose command, for what the database does not show (the S3 container's files).
COMPOSE = ["docker", "compose", "-p", "endurain-load", "--env-file", ".env.loadtest", "-f", "compose.yaml"]
#: Where the S3 gateway keeps the activity-files storage area: the bucket and prefix of ``STORAGE_URI``
#: (``.env.loadtest``), then the area. A retained file is at ``files/<file id><ext>`` and its ``activity_files`` row
#: names that key; a staged upload is at ``upload_staging/<key>`` and an open ingestion job names ``<key>``.
ACTIVITY_FILES_DIR = "/data/endurain-loadtest/files/activity_files"
RETAINED_PREFIX = "files/"
STAGED_PREFIX = "upload_staging/"


#: The durable events of the jobs the lifecycle scenario starts: a profile export, a gear deletion, an account deletion.
LIFECYCLE_EVENTS = ("users.profile_export_requested", "gears.deletion_requested", "users.deletion_requested")


class Report:
    """The rows of the result table."""

    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []

    def add(self, name: str, ok: bool | None, detail: str) -> None:
        """Record a check: ``ok`` True passes, False violates, None is information only."""
        self.rows.append(
            {"check": name, "result": "INFO" if ok is None else ("OK" if ok else "FAIL"), "detail": detail}
        )

    @property
    def failed(self) -> bool:
        return any(row["result"] == "FAIL" for row in self.rows)

    def print(self) -> None:
        width = max(len(row["check"]) for row in self.rows)
        print(f"\n{'invariant'.ljust(width)}  result  detail")
        print(f"{'-' * width}  ------  ------")
        for row in self.rows:
            print(f"{row['check'].ljust(width)}  {row['result']:<6}  {row['detail']}")


def scalar(cur: psycopg.Cursor, sql: str, *params):
    cur.execute(sql, params)
    return cur.fetchone()[0]


def activity_file_blobs(minutes: int | None) -> list[str] | None:
    """Return the keys of the blobs in the activity-files area, from the S3 container's directory.

    Args:
        minutes: Only blobs written within this many minutes; None for all.

    Returns:
        The keys relative to the area, or None when the container could not be listed.
    """
    command = ["find", ACTIVITY_FILES_DIR, "-type", "f"] + (["-mmin", f"-{minutes}"] if minutes else [])
    listed = subprocess.run([*COMPOSE, "exec", "-T", "s3", *command], cwd=HERE, capture_output=True, text=True)
    if listed.returncode != 0:
        return None
    root = ACTIVITY_FILES_DIR + "/"
    return [line.removeprefix(root) for line in listed.stdout.splitlines() if line.startswith(root)]


def check_storage(cur: psycopg.Cursor, report: Report, since: datetime | None, allow_stranded_uploads: bool) -> None:
    """Check that the run left no activity file in storage that nothing in the database names.

    A deleted account, activity or gear removes its retained file's blob first and its row second, so a retained
    blob without its ``activity_files`` row is a leak. A staged upload is removed once its job has committed its
    outcome; a crash in between leaves the blob to the staged-upload sweep, so with ``allow_stranded_uploads`` a
    staged blob with no open job is reported, not failed.

    Args:
        cur: A cursor on the stack's database.
        report: Where the check goes.
        since: The run's start, so blobs of earlier runs are not counted; None for all.
        allow_stranded_uploads: Whether the run killed processes or stopped dependencies, so a crash may have struck.
    """
    minutes = None
    if since is not None:
        minutes = math.ceil((scalar(cur, "SELECT now()") - since).total_seconds() / 60) + 1
    blobs = activity_file_blobs(minutes)
    if blobs is None:
        report.add("no activity file blob left without its row or job", False, "the S3 container could not be listed")
        return
    retained = [key for key in blobs if key.startswith(RETAINED_PREFIX)]
    staged = [key.removeprefix(STAGED_PREFIX) for key in blobs if key.startswith(STAGED_PREFIX)]
    named = {
        row[0]
        for row in cur.execute("SELECT storage_key FROM activity_files WHERE storage_key = ANY(%s)", (retained,))
    }
    open_jobs = {
        row[0]
        for row in cur.execute(
            "SELECT staged_key FROM activity_ingestion_jobs WHERE staged_key = ANY(%s) AND completed_at IS NULL",
            (staged,),
        )
    }
    leaked = sorted(set(retained) - named)
    stranded = sorted(set(staged) - open_jobs)
    report.add(
        "no activity file blob left without its row or job",
        not leaked and (allow_stranded_uploads or not stranded),
        f"{len(retained)} retained files, {len(leaked)} without a row; {len(staged)} staged uploads, "
        f"{len(stranded)} without an open job"
        + (" (a crash may have struck: reported)" if allow_stranded_uploads and stranded else "")
        + (f"; e.g. {(leaked + stranded)[0]}" if leaked or stranded else ""),
    )


def rows_naming(cur: psycopg.Cursor, table: str, column: str, ids: list[str]) -> int:
    """Count the rows of ``table`` whose ``column`` is one of ``ids``."""
    if not ids:
        return 0
    query = sql.SQL("SELECT count(*) FROM {} WHERE {} = ANY(%s::uuid[])").format(
        sql.Identifier(table), sql.Identifier(column)
    )
    return scalar(cur, query, ids)


def check_lifecycles(cur: psycopg.Cursor, report: Report, cycles: list[dict], floor: datetime) -> None:
    """Check what the lifecycle scenario's accounts left in the database: exports, gear deletions, account deletions.

    The ledger says which jobs were accepted; the database says whether the work was done, whatever the client saw
    (a cycle cut off by the end of the run asked for its jobs all the same). What a deleted account leaves in storage
    is checked with every other blob (:func:`check_storage`).

    Args:
        cur: A cursor on the stack's database.
        report: Where the checks go.
        cycles: ``ledger["lifecycles"]``.
        floor: The run's start: jobs before it are an earlier run's.
    """
    user_ids = [c["user_id"] for c in cycles]
    alive = {row[0] for row in cur.execute("SELECT id::text FROM users WHERE id = ANY(%s::uuid[])", (user_ids,))}
    report.add(
        "lifecycle accounts",
        None,
        f"{len(cycles)} created by an administrator, {len(alive)} still exist; plans: "
        + ", ".join(
            f"{name} {sum(1 for c in cycles if c['plan'].get(name) == value)}"
            for name, value in (("export", True), ("strava", True), ("end", "keep"), ("end", "admin"), ("end", "self"))
        ),
    )

    # -- exports ---------------------------------------------------------------------------------------------------
    exports = [c["export"] for c in cycles if c["export"] and c["export"]["job_id"]]
    failed = [e["job_id"] for e in exports if e["status"] == "failed"]
    bad = [f"{e['job_id']}: {e['archive']}" for e in exports if e["status"] == "succeeded" and e["archive"] != "ok"]
    open_exports = sum(1 for e in exports if e["status"] not in ("succeeded", "failed"))
    report.add(
        "every export succeeded and its archive was a valid ZIP of the account's data",
        not failed and not bad,
        f"{len(exports)} exports, {len(failed)} failed, {len(bad)} bad archives"
        + (f" ({bad[0]})" if bad else "")
        + (f", {open_exports} not read to the end when the run stopped" if open_exports else ""),
    )

    # -- gear deletions --------------------------------------------------------------------------------------------
    gears = [(c, c["gear"]) for c in cycles if c["gear"] and c["gear"]["job_id"]]
    gear_ids = [g["id"] for _, g in gears]
    still_there = rows_naming(cur, "gear", "id", gear_ids)
    client_problems = [g["id"] for _, g in gears if g["status"] == "failed" or g.get("gone") is False]
    client_problems += [g["id"] for _, g in gears if g.get("unassigned") is False]
    # An account that still exists keeps its activities and the sync tombstone of the gear; one deleted has neither.
    kept = [(c, g) for c, g in gears if c["user_id"] in alive]
    kept_activities = [a for _, g in kept for a in g["activity_ids"]]
    activities_stored = rows_naming(cur, "activities", "id", kept_activities)
    still_assigned = (
        scalar(
            cur,
            "SELECT count(*) FROM activities WHERE id = ANY(%s::uuid[]) AND gear_id = ANY(%s::uuid[])",
            kept_activities,
            gear_ids,
        )
        if kept_activities
        else 0
    )
    tombstones = rows_naming(cur, "gear_deletions", "record_id", [g["id"] for _, g in kept])
    report.add(
        "deleted gears are gone, their activities kept and no longer assigned",
        still_there == 0
        and not client_problems
        and activities_stored == len(kept_activities)
        and still_assigned == 0
        and tombstones == len(kept),
        f"{len(gears)} deletions accepted: {still_there} gears left; accounts kept: {activities_stored}/"
        f"{len(kept_activities)} activities stored, {still_assigned} still assigned, {tombstones}/{len(kept)} "
        f"tombstones; the client saw {len(client_problems)} problems",
    )

    # -- strava unlinks --------------------------------------------------------------------------------------------
    unlinked = [c for c in cycles if c["strava"] and c["strava"].get("unlink") == "succeeded" and c["user_id"] in alive]
    ids = [c["user_id"] for c in unlinked]
    leftover_activities = (
        scalar(
            cur,
            # A Strava export import records its sources as the user's own files, which an unlink keeps.
            "SELECT count(*) FROM activity_sources WHERE user_id = ANY(%s::uuid[]) AND kind = 'strava' "
            "AND channel IS DISTINCT FROM 'bulk_import'",
            ids,
        )
        if ids
        else 0
    )
    leftover_gear = (
        scalar(cur, "SELECT count(*) FROM gear WHERE user_id = ANY(%s::uuid[]) AND strava_gear_id IS NOT NULL", ids)
        if ids
        else 0
    )
    still_linked = (
        scalar(
            cur,
            "SELECT count(*) FROM users_integrations WHERE user_id = ANY(%s::uuid[]) "
            "AND (strava_token IS NOT NULL OR strava_refresh_token IS NOT NULL)",
            ids,
        )
        if ids
        else 0
    )
    strava = [c["strava"] for c in cycles if c["strava"]]
    outcomes: dict[str, int] = {}
    for entry in strava:
        outcome = entry.get("outcome", "not finished")
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    report.add(
        "strava unlink leaves no imported activity or gear and no token",
        leftover_activities == 0 and leftover_gear == 0 and still_linked == 0,
        f"{len(unlinked)} unlinked accounts kept: {leftover_activities} strava activities, {leftover_gear} strava "
        f"gears, {still_linked} still linked; {sum(e.get('imported', 0) for e in strava)} activities imported in all; "
        f"cycle outcomes {outcomes or 'none'}",
    )

    # -- account deletions -----------------------------------------------------------------------------------------
    # Every row an account owns references it by a foreign key, so the account's row being gone is the whole of the
    # database's side; its files are the storage check's.
    deleted = [c for c in cycles if c["deletion"] and c["deletion"]["job_id"]]
    left = [c["user_id"] for c in deleted if c["user_id"] in alive]
    failed_deletions = sum(1 for c in deleted if c["deletion"]["status"] == "failed")
    report.add(
        "every account deletion succeeded and the account is gone",
        not left and not failed_deletions,
        f"{len(deleted)} deletions accepted ({sum(1 for c in deleted if c['deletion']['by'] == 'self')} by the user), "
        f"{failed_deletions} failed, {len(left)} accounts still exist",
    )

    # -- the jobs --------------------------------------------------------------------------------------------------
    cur.execute(
        "SELECT event_type, status, count(*) FROM jasil_processing_jobs WHERE event_type = ANY(%s) "
        "AND created_at >= %s GROUP BY 1, 2 ORDER BY 1, 2",
        (list(LIFECYCLE_EVENTS), floor),
    )
    jobs = cur.fetchall()
    unfinished = sum(n for _, status, n in jobs if status in ("pending", "claimed", "dead_letter"))
    report.add(
        "every export and deletion job ended in the database",
        unfinished == 0,
        "; ".join(f"{event} {status}={n}" for event, status, n in jobs) or "no such jobs",
    )


def wait_for_drain(cur: psycopg.Cursor, report: Report, stall: float) -> None:
    """Wait while due work makes progress; stop when none is left or none has been done for ``stall`` seconds.

    Work is a durable job that is claimed or pending and available within ``stall`` seconds, an ingestion job still
    open, or an outbox row not relayed. Progress is a job attempt that ended or an outbox row relayed. A job deferred
    beyond the window (a refresh waiting for a provider's rate limit) is not waited for; it is reported. A stall leaves
    its jobs open, so the stuck check below fails the ones still due past the grace.
    """
    started = last_progress = time.monotonic()
    initial: str | None = None
    progress = None
    while True:
        open_jobs = scalar(
            cur,
            "SELECT count(*) FROM jasil_processing_jobs WHERE status = 'claimed' "
            "OR (status = 'pending' AND available_at <= now() + make_interval(secs => %s))",
            stall,
        )
        unrelayed = scalar(cur, "SELECT count(*) FROM jasil_event_outbox WHERE relayed_at IS NULL")
        ingesting = scalar(
            cur,
            "SELECT count(*) FROM activity_ingestion_jobs WHERE status IN ('pending', 'processing') "
            "OR (status = 'deferred' AND (retry_after IS NULL OR retry_after <= now() + make_interval(secs => %s)))",
            stall,
        )
        now = time.monotonic()
        if initial is None:
            initial = f"{open_jobs} jobs, {ingesting} ingestion jobs, {unrelayed} unrelayed events"
        cur.execute(
            "SELECT (SELECT count(*) FROM jasil_job_attempts WHERE outcome IS NOT NULL), "
            "(SELECT count(*) FROM jasil_event_outbox WHERE relayed_at IS NOT NULL)"
        )
        done = cur.fetchone()
        if done != progress:
            progress, last_progress = done, now
        if open_jobs == 0 and unrelayed == 0 and ingesting == 0:
            verdict = "drained"
            break
        if now - last_progress > stall:
            verdict = (
                f"stalled (no progress for {stall:.0f}s; {open_jobs} jobs, {ingesting} ingestion jobs, "
                f"{unrelayed} unrelayed events left)"
            )
            break
        time.sleep(2)
        cur.connection.rollback()  # a fresh snapshot for the next look
    report.add("drain began with", None, initial)
    report.add("queues drained", None, f"{verdict} after {time.monotonic() - started:.0f}s")
    cur.execute(
        "SELECT subscriber_id, count(*), max(available_at) FROM jasil_processing_jobs "
        "WHERE status = 'pending' AND available_at > now() + make_interval(secs => %s) GROUP BY 1 ORDER BY 1",
        (stall,),
    )
    deferred = cur.fetchall()
    report.add(
        "jobs deferred beyond the stall window (not waited for)",
        None,
        "; ".join(f"{s}={n} until {latest:%H:%M:%S}" for s, n, latest in deferred) or "none",
    )


def check(
    url: str,
    run: str,
    results: Path,
    stall_timeout: float,
    *,
    fault: bool = False,
    since: datetime | None = None,
    require_ledger: bool = False,
    allow_stranded_uploads: bool = False,
) -> Report:
    report = Report()
    floor = since or datetime.fromtimestamp(0, UTC)
    ledger_file = results / run / "ledger.json"
    ledger = json.loads(ledger_file.read_text()) if ledger_file.exists() else {}
    if require_ledger:
        recorded = sum(len(ledger.get(name, [])) for name in LEDGER_RECORDS)
        report.add(
            "the ledger records what the run created",
            recorded > 0,
            f"{recorded} records" if ledger_file.exists() else f"no {ledger_file}",
        )
    with psycopg.connect(url) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            wait_for_drain(cur, report, stall_timeout)
            conn.rollback()

            # -- idempotency -----------------------------------------------------------------------------------------------
            # The nickname is unique per user, so a second create under one key cannot store a second gear: it is
            # refused with a 409 that is not the key's in-flight answer. Every request of a key must instead be
            # answered the first one's gear (201), or that the first one is still running.
            bad_keys = []
            created_keys = 0
            for entry in ledger.get("gears", []):
                ids = set(entry["ids"])
                created_keys += bool(ids)
                stored = scalar(cur, "SELECT count(*) FROM gear WHERE id = ANY(%s::uuid[])", list(ids)) if ids else 0
                if len(ids) > 1 or entry["conflicts"] or stored != len(ids):
                    bad_keys.append(
                        f"{entry['key']}: answered {len(ids)} gears ({stored} stored), conflicts {entry['conflicts']}, "
                        f"statuses {entry['statuses']}"
                    )
            report.add(
                "one gear per Idempotency-Key (concurrent same-key creates)",
                not bad_keys,
                f"{len(ledger.get('gears', []))} keys fired, {created_keys} created; "
                + ("; ".join(bad_keys[:3]) or "every answer named the one gear"),
            )
            upload_key_problems = []
            for entry in ledger.get("uploads", []):
                found = scalar(
                    cur,
                    "SELECT count(*) FROM activity_ingestion_jobs WHERE user_id = %s AND kind = 'upload' "
                    "AND idempotency_key IN (%s, %s)",
                    entry["user_id"],
                    entry["key"],
                    entry["key"].strip('"'),
                )
                if found != 1:
                    upload_key_problems.append(f"{entry['key']}: {found} jobs")
            report.add(
                "one upload job per Idempotency-Key",
                not upload_key_problems and not ledger.get("upload_key_violations"),
                f"{len(ledger.get('uploads', []))} keys; "
                + ("; ".join(upload_key_problems[:3]) or "all exactly 1")
                + (
                    f"; replays answered another job: {ledger['upload_key_violations'][:2]}"
                    if ledger.get("upload_key_violations")
                    else ""
                ),
            )
            report.add(
                "idempotent replays answered the first record",
                not ledger.get("idempotency_violations"),
                f"{len(ledger.get('idempotency_violations', []))} violations",
            )

            # -- upload cap ------------------------------------------------------------------------------------------------
            # The uploads open at some moment since the run started: those created since, and those still open then.
            cur.execute(
                """
                WITH jobs AS (
                    SELECT user_id, created_at, completed_at FROM activity_ingestion_jobs
                    WHERE kind = 'upload' AND (completed_at IS NULL OR completed_at >= %(floor)s)
                ), ev AS (
                    SELECT user_id, created_at AS t, 1 AS d FROM jobs
                    UNION ALL
                    SELECT user_id, completed_at, -1 FROM jobs WHERE completed_at IS NOT NULL
                ), running AS (
                    SELECT user_id, sum(d) OVER (PARTITION BY user_id ORDER BY t, d) AS open_uploads FROM ev
                )
                SELECT coalesce(max(open_uploads), 0), count(DISTINCT user_id) FROM running
                """,
                {"floor": floor},
            )
            # The timeline of every upload job is the cap itself; counting a burst's acceptances is not, since uploads
            # of a slow burst complete before its last ones arrive.
            peak, users = cur.fetchone()
            report.add(
                "open uploads per user never above the cap",
                peak <= UPLOAD_CAP,
                f"peak {peak} open (cap {UPLOAD_CAP}), {users} users uploaded",
            )

            # -- jobs ------------------------------------------------------------------------------------------------------
            stuck = scalar(
                cur,
                "SELECT count(*) FROM jasil_processing_jobs WHERE created_at >= %s AND ("
                "(status = 'claimed' AND lease_expires_at < now() - make_interval(secs => %s)) "
                "OR (status = 'pending' AND available_at < now() - make_interval(secs => %s)))",
                floor,
                STUCK_GRACE_SECONDS,
                STUCK_GRACE_SECONDS,
            )
            open_jobs = scalar(cur, "SELECT count(*) FROM jasil_processing_jobs WHERE status IN ('pending', 'claimed')")
            report.add("no durable job stuck past its lease", stuck == 0, f"{stuck} stuck, {open_jobs} still open")
            stuck_ingestion = scalar(
                cur,
                "SELECT count(*) FROM activity_ingestion_jobs WHERE created_at >= %s "
                "AND status IN ('pending', 'processing') AND updated_at < now() - make_interval(secs => %s)",
                floor,
                STUCK_GRACE_SECONDS,
            )
            report.add("no ingestion job stuck pending/processing", stuck_ingestion == 0, f"{stuck_ingestion} stuck")
            # The attempts of the run's jobs: a job queued before the run belongs to an earlier one.
            run_attempts = (
                "FROM jasil_job_attempts a JOIN jasil_processing_jobs j ON j.id = a.job_id WHERE j.created_at >= %s"
            )
            cur.execute(
                "SELECT a.job_id, count(*) FILTER (WHERE a.outcome = 'completed') AS done, "
                f"count(*) FILTER (WHERE a.outcome = 'superseded') AS superseded {run_attempts} "
                "GROUP BY a.job_id HAVING count(*) FILTER (WHERE a.outcome = 'completed') > 1 "
                "OR count(*) FILTER (WHERE a.outcome = 'superseded') > 0 LIMIT 5",
                (floor,),
            )
            twice = cur.fetchall()
            report.add("no job run twice (two completions or a superseded attempt)", not twice, f"{len(twice)} jobs")
            cur.execute(f"SELECT a.outcome, count(*) {run_attempts} GROUP BY 1 ORDER BY 2 DESC", (floor,))
            report.add("attempt outcomes", None, ", ".join(f"{o or 'open'}={n}" for o, n in cur.fetchall()) or "none")
            cur.execute(
                "SELECT subscriber_id, count(*) FROM jasil_processing_jobs "
                "WHERE status = 'dead_letter' AND created_at >= %s GROUP BY 1",
                (floor,),
            )
            by_subscriber = cur.fetchall()
            dead = sum(n for _, n in by_subscriber)
            report.add(
                "no dead-lettered job" if not fault else "dead-letter jobs (a fault was injected: reported)",
                None if fault else dead == 0,
                f"{dead}" + ("".join(f"; {s}={n}" for s, n in by_subscriber)),
            )

            # -- strava (the stub provider) ----------------------------------------------------------------------
            refresh = dict(
                cur.execute(
                    "SELECT status, count(*) FROM activity_ingestion_jobs WHERE kind = 'refresh' AND created_at >= %s GROUP BY 1",
                    (floor,),
                ).fetchall()
            )
            served = ledger.get("stub", {}).get("served", {})
            limited = served.get("strava_429", 0)
            report.add(
                "strava refresh jobs",
                None,
                ", ".join(f"{k}={v}" for k, v in sorted(refresh.items()))
                + f"; stub served {served.get('strava_activities', 0)} activity lists, {served.get('strava_activity', 0)} "
                f"activities, {limited} answers of 429",
            )
            if refresh or limited:
                failed_refresh = refresh.get("failed", 0)
                report.add(
                    "no strava refresh job failed",
                    None if fault else failed_refresh == 0,
                    f"{failed_refresh} failed" + (" (a fault was injected: reported)" if fault else ""),
                )
                unset = scalar(
                    cur,
                    "SELECT count(*) FROM activity_ingestion_jobs WHERE created_at >= %s "
                    "AND status = 'deferred' AND retry_after IS NULL",
                    floor,
                )
                report.add(
                    "every deferred refresh says when it runs again (retry_after)", unset == 0, f"{unset} without"
                )
                # A 429 defers the refresh: not failed, not retried into the limit, so no attempt ends failed. (An attempt a
                # crash cut short ends ``lease_expired``, which is not a failure of the provider call.)
                cur.execute(
                    "SELECT j.event_type, count(DISTINCT j.id), count(*) FILTER (WHERE a.outcome = 'failed'), "
                    "count(DISTINCT j.id) FILTER (WHERE j.status = 'dead_letter') "
                    "FROM jasil_processing_jobs j LEFT JOIN jasil_job_attempts a ON a.job_id = j.id "
                    "WHERE j.event_type = 'activity.refresh_requested' AND j.created_at >= %s GROUP BY 1",
                    (floor,),
                )
                durable = cur.fetchall()
                report.add(
                    "refresh jobs ended no attempt failed (a deferral is not a failure and uses no retry)",
                    None
                    if fault
                    else all(failed_attempts == 0 and dead_jobs == 0 for _, _, failed_attempts, dead_jobs in durable),
                    "; ".join(f"{event}: {n} jobs, {f} failed attempts, {d} dead" for event, n, f, d in durable)
                    or "none",
                )
            if limited:
                # A deferral ends the refresh's durable job and the redispatch queues another for the same row, so a
                # refresh was deferred if it still is or has more than one durable job, however long the run went on.
                deferred = scalar(
                    cur,
                    "SELECT count(*) FROM activity_ingestion_jobs i WHERE i.kind = 'refresh' AND i.created_at >= %s "
                    "AND (i.status = 'deferred' OR (SELECT count(*) FROM jasil_processing_jobs j "
                    "WHERE j.event_type = 'activity.refresh_requested' AND j.payload->>'job_id' = i.id::text) > 1)",
                    floor,
                )
                report.add(
                    "429 from strava deferred refreshes",
                    deferred > 0,
                    f"{deferred} deferred after {limited} answers of 429",
                )
            strava_activities = scalar(cur, "SELECT count(*) FROM activity_sources WHERE kind = 'strava'")
            report.add(
                "activities stored from strava (one per strava id: a unique index)", None, f"{strava_activities}"
            )

            # -- outbox ----------------------------------------------------------------------------------------------------
            unrelayed = scalar(
                cur, "SELECT count(*) FROM jasil_event_outbox WHERE relayed_at IS NULL AND created_at >= %s", floor
            )
            total = scalar(cur, "SELECT count(*) FROM jasil_event_outbox WHERE created_at >= %s", floor)
            report.add("outbox drained", unrelayed == 0, f"{unrelayed} of {total} events not relayed")

            # -- storage ---------------------------------------------------------------------------------------------------
            check_storage(cur, report, since, allow_stranded_uploads)

            # -- counts match the run --------------------------------------------------------------------------------------
            steps = ledger.get("steps", [])
            found = (
                scalar(cur, "SELECT count(*) FROM health_steps WHERE id = ANY(%s::uuid[])", [s["id"] for s in steps])
                if steps
                else 0
            )
            report.add(
                "steps created by the run are all stored", found == len(steps), f"ledger {len(steps)}, database {found}"
            )
            weights = ledger.get("weights", [])
            # A weight whose DELETE had no answer, or a 5xx, may be either; only known outcomes are checked.
            kept = [w["id"] for w in weights if w["deleted"] is False]
            gone = [w["id"] for w in weights if w["deleted"] is True]
            unknown = len(weights) - len(kept) - len(gone)
            kept_found = (
                scalar(cur, "SELECT count(*) FROM health_weight WHERE id = ANY(%s::uuid[])", kept) if kept else 0
            )
            gone_found = (
                scalar(cur, "SELECT count(*) FROM health_weight WHERE id = ANY(%s::uuid[])", gone) if gone else 0
            )
            report.add(
                "weights: kept stored, deleted gone",
                kept_found == len(kept) and gone_found == 0,
                f"kept {kept_found}/{len(kept)}, deleted still present {gone_found}/{len(gone)}, outcome unknown {unknown}",
            )
            uploads = ledger.get("uploads", [])
            succeeded = [u for u in uploads if u["status"] == "succeeded"]
            failed = [u for u in uploads if u["status"] == "failed"]
            unfinished = [u for u in uploads if u["status"] not in ("succeeded", "failed")]
            ids = [a for u in succeeded for a in u["activity_ids"]]
            activities = scalar(cur, "SELECT count(*) FROM activities WHERE id = ANY(%s::uuid[])", ids) if ids else 0
            report.add(
                "uploads: one stored activity per succeeded job",
                len(ids) == len(succeeded) and activities == len(ids) and not failed,
                f"{len(uploads)} accepted, {len(succeeded)} succeeded, {len(failed)} failed, {len(unfinished)} unfinished; "
                f"{len(ids)} activity ids reported, {activities} stored",
            )
            # What the database says, whatever the client saw: every upload job of the run ends, and ends once.
            cur.execute(
                "SELECT status, count(*) FROM activity_ingestion_jobs WHERE kind = 'upload' AND filename LIKE %s GROUP BY 1",
                (f"load-{run}-%",),
            )
            states = dict(cur.fetchall())
            in_database = sum(states.values())
            open_uploads = sum(n for status, n in states.items() if status not in ("completed", "failed"))
            report.add(
                "every upload job of the run ended in the database",
                open_uploads == 0 and not states.get("failed"),
                f"{in_database} jobs; " + (", ".join(f"{k}={v}" for k, v in sorted(states.items())) or "none"),
            )
            # A request cut off by a fault may have created its job without the client hearing of it.
            report.add(
                "upload jobs in the database match the accepted uploads"
                if not fault
                else "upload jobs in the database cover the accepted uploads (a fault was injected)",
                in_database >= len(uploads) if fault else in_database == len(uploads),
                f"ledger {len(uploads)}, database {in_database}",
            )

            # -- lifecycle: exports and deletions --------------------------------------------------------------
            if cycles := ledger.get("lifecycles"):
                check_lifecycles(cur, report, cycles, floor)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", default="manual")
    parser.add_argument("--url", default=None, help="the database URL; by default the stack's (database_url)")
    parser.add_argument("--results", type=Path, default=Path(os.environ.get("LOADTEST_RESULTS", HERE / "results")))
    parser.add_argument(
        "--stall-timeout",
        type=float,
        default=STALL_SECONDS,
        help="seconds without a finished job attempt or relayed event after which the drain gives up",
    )
    parser.add_argument(
        "--fault", action="store_true", help="a fault was injected: report dead-letters, do not fail on them"
    )
    parser.add_argument(
        "--since",
        type=datetime.fromisoformat,
        default=None,
        help="the database time the run started (ISO 8601 with offset); by default the whole history is checked",
    )
    args = parser.parse_args()
    report = check(
        args.url or database_url(),
        args.run,
        args.results,
        args.stall_timeout,
        fault=args.fault,
        since=args.since,
        require_ledger=True,
    )
    report.print()
    (args.results / args.run).mkdir(parents=True, exist_ok=True)
    (args.results / args.run / "invariants.json").write_text(json.dumps(report.rows, indent=2))
    print("\nINVARIANTS", "VIOLATED" if report.failed else "OK")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
