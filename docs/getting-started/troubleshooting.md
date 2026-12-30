# Troubleshooting

How to find out what went wrong. Start with the logs, then check background work if something derived (a thumbnail, a location, a sync) is missing.

## Find the failing request

Every API error includes a `request_id`, and the same id is in the server log (see [Errors, concurrency and rate limits](../integrate/errors-and-limits.md)). The id is also returned in the `X-Request-ID` header. Ask the user for the id from the failed response, then search the log for it.

- In Docker: `docker compose logs endurain | grep <request_id>`
- The server also writes JSON lines to `app.log` in `LOGS_DIR` (`/app/backend/logs` in the image, `/var/opt/endurain/backend/logs` on the host with the default compose file).
- Raise the detail with `LOG_LEVEL=debug` (or `trace`) and restart. Return it to `info` afterwards.

## Endurain does not start

Endurain refuses to start on an inconsistent configuration and names the setting at fault. Read the first error in the log. The cases are listed in [Scaling and background jobs](scaling-and-background-jobs.md#startup-validation); the common ones are:

- `WEB_WORKERS` above 1, or `DEPLOYMENT_PROFILE=distributed`, without Redis for state and events.
- `distributed` with local storage.
- A job worker with `JOBS_LEASE_SECONDS` below 45.

A missing `SECRET_KEY`, `FERNET_KEY`, `DB_PASSWORD` or `ENDURAIN_HOST`, a `FERNET_KEY` with an invalid or empty entry in its comma-separated list, a `SECRET_KEY` with an empty entry in its comma-separated list, an entry shorter than 32 characters or an entry with fewer than 10 distinct characters, or an `ENVIRONMENT` other than `production`, `demo` or `development` also stops the start. So does a `SECRET_KEY`, `FERNET_KEY` or `DB_PASSWORD` that is still the example value published in `.env.example`; generate a new one with `openssl rand -hex 32` (`SECRET_KEY`, `DB_PASSWORD`) or `openssl rand -base64 32 | tr '+/' '-_'` (`FERNET_KEY`).

## You cannot sign in

- **After the first start:** the `ENDURAIN_HOST` value must match the URL you open, including `https` once a reverse proxy is in place. See [Quick start](quick-start.md#visit-the-site).
- **Behind a reverse proxy:** set `BEHIND_PROXY=true` and `TRUSTED_PROXIES` to your proxy, otherwise client addresses and secure cookies are wrong. The container refuses to start when `BEHIND_PROXY=true` and `TRUSTED_PROXIES` has no usable entry; the log says so.
- **Single sign-on problems:** see the troubleshooting section of [Single Sign-On](../features/single-sign-on.md).
- **Too many attempts:** after repeated failures an account or address is locked out for a while, and the API answers `429` with a `Retry-After` header.
- **Forgotten administrator password, or "Email is not configured on this server":** see [Recover an administrator account](#recover-an-administrator-account).

## Recover an administrator account

A forgotten password is normally reset by email or by another administrator. On a server with no mail settings and a single administrator, neither is available, so recover the account from the server instead. The commands run inside the Endurain container and need Endurain v0.21.0 or later.

1. If you are not sure of the username, list the accounts. Usernames are case-sensitive.

    ```bash
    docker compose exec postgres psql -U endurain -d endurain -c "SELECT username, access_type FROM users;"
    ```

2. Set a new password:

    ```bash
    docker compose exec endurain python -m cli set-password <username>
    ```

    The command prints a generated password once and never writes it to a log, so copy it now. It also ends the account's sessions, revokes its API keys and unused reset links, and asks for a new password at the next sign-in. The audit trail records the change with the source `cli`.

3. If sign-in is still refused with `429`, too many wrong attempts locked it. With the default in-memory state store, restart Endurain (`docker compose restart endurain`) to clear the lock. With Redis, `set-password` lifts the lock of the whole account, but not the one on your own network: wait for the time in the answer's `Retry-After` header, then sign in.

4. If two-step verification is on and you have lost both the authenticator and the backup codes, turn it off, then sign in with the password and set it up again:

    ```bash
    docker compose exec endurain python -m cli reset-mfa <username>
    ```

Once you are signed in, set up [email](../features/server-settings.md#email) so that a [forgotten password](../features/accounts-and-sign-in.md#forgotten-password) can be reset without the server. The lockout rules are in [Signing in](../features/accounts-and-sign-in.md#signing-in).

## A thumbnail, location or sync is missing

Derived work (map thumbnails, reverse geocoding, notifications, provider syncs) runs in the background. See [How events are delivered](scaling-and-background-jobs.md#how-events-are-delivered).

- **Without durable jobs (`JOBS_ENABLED=false`, the default):** a failure is logged and swallowed. A scheduled backfill repairs missing results later, so wait for it and check the log for the error.
- **With durable jobs:** inspect the job tables below. If jobs sit in `pending`, check that a worker is running, especially when `JOBS_RUN_IN_PROCESS_WORKER=false`.
- **Only thumbnails are missing:** look in the log for `Thumbnail generation failed`, whose `reason` gives the HTTP status or connection error of the tile server, and for `Rejected an unsafe activity thumbnail tile URL`, which means the tile server is on a private address that is not allowed or its name does not resolve. See [Map tile server](advanced-setup.md#map-tile-server).

A worker that was killed mid-job is requeued after its lease expires, so the job finishes a few minutes late instead of being lost.

## Inspect background jobs (durable jobs only)

The job state is in PostgreSQL. Connect with `psql` (or Adminer) and query it read-only.

```sql
-- How many jobs are in each state
SELECT status, count(*) FROM jasil_processing_jobs GROUP BY status;

-- Jobs that gave up, newest first
SELECT subscriber_id, event_type, attempts, last_error, updated_at
FROM jasil_processing_jobs
WHERE status = 'dead_letter'
ORDER BY updated_at DESC
LIMIT 20;
```

`jasil_processing_jobs.status` is `pending`, `claimed`, `completed` or `dead_letter`. The `subscriber_id` values are listed, with what each one does and what repairs it, in the [subscriber catalog](background-work-by-module.md#subscriber-catalog). A failed job returns to `pending` with a later `available_at` (exponential backoff) until `attempts` reaches the maximum (`JOBS_MAX_ATTEMPTS`), then it becomes `dead_letter`. `last_error` holds the most recent failure.

Dead-lettered jobs are kept for review and never pruned automatically. For derived work the scheduled backfills repair the result anyway. An upload or provider refresh that dead-lettered is a command the user can simply start again.

## Follow one event

When `EVENT_LOG_ENABLED=true` (the default), each event's lifecycle is recorded in `jasil_event_log`:

```sql
SELECT event_type, status, handler_name, retry_count, error_message, created_at
FROM jasil_event_log
WHERE event_metadata ->> 'request_id' = '<request_id>'
ORDER BY created_at;
```

Statuses are `published`, `queued`, `processing`, `completed`, `failed` and `dead_letter`. Rows older than the [event log retention](advanced-setup.md#event-log-and-job-history-retention) (90 days by default) are pruned.

## Importing problems

- A file that failed in a bulk import is counted as failed and its bytes are kept in the `bulk_import_errors` storage area until the [job retention](advanced-setup.md#event-log-and-job-history-retention) (90 days by default) passes. See [Importing data](../features/importing.md).
- An import that never finishes is closed by a reaper after 24 hours, and staged uploads nobody references are removed after 2 days.
- A profile import is limited by available memory. See [Exporting and importing your data](../features/export-import.md#limits).

## Every activity file is refused for its memory

On a host with about 40 CPU threads or more (`nproc` prints the number), v0.22.0 to v0.22.4 cannot parse any activity file, however small. The log shows one of these:

- `An activity file needed too much memory to parse`, with an `IsolationMemoryError`. Uploads are refused, and the upgrade to v0.22 keeps the old values of the activities it could not parse.
- `Data migration stopped by an unavailable or busy dependency`, with an `IsolationCrashedError`. The upgrade to v0.22 does not finish, and Endurain stays unavailable.

The cause is numpy's OpenBLAS, which reserves memory for each CPU thread until none of the parse's [memory limit](scaling-and-background-jobs.md#sizing) is left. To fix it:

1. Update to v0.22.5 or later, whose Docker image has the fix, or set `OPENBLAS_NUM_THREADS=1` in the environment of Endurain and of any separate worker, and recreate the containers. On bare metal, add it to `.env` and restart the service.
2. If the upgrade did not finish, it now resumes on its own and there is nothing else to do.
3. If the log shows `Could not reprocess an activity: its retained file was refused`, the upgrade does not try those activities again. [Back up the database](storage-and-backups.md), then have every activity recomputed from its original file:

    ```sql
    UPDATE activities SET analysis_version = 0;
    ```

    Restart Endurain to start at once, or wait up to an hour. Reset every activity, as above, and not only the refused ones: a multisport activity is recomputed only together with its legs. Names, descriptions, notes and visibility are kept, and an activity without a stored file keeps its values.

Uploads that were refused have to be uploaded again.

## Database connections

Each web process keeps up to 60 database connections. If requests time out waiting for a connection, the total across processes is probably above PostgreSQL's `max_connections`. See [Sizing](scaling-and-background-jobs.md#sizing).

## Still stuck

Open an issue on [GitHub](https://github.com/endurain-project/endurain/issues) with the Endurain version, your deployment shape, the relevant log lines (with secrets removed) and the `request_id` if you have one.
