# Monitoring

This page covers how to tell whether Endurain is healthy, where its logs go and what to watch. Endurain has no metrics endpoint: the signals are the health endpoints, the logs and a few database tables.

## Health endpoints

All of them are unauthenticated and need no `X-Client-Type` header.

| Endpoint | Checks | Fails with |
| -------- | ------ | ---------- |
| `GET /api/v1/about` | That the web process is up. Returns the name, version and licence | Nothing but a dead process |
| `GET /api/v1/health` | That a database connection can be obtained and answers `SELECT 1`, that the shared state backend (Redis, when configured) answers, and that the audit trail is healthy. Returns `{"status": "ok", "state": "ok", "audit": "ok"}` | `503` with `Retry-After: 5` when the pool is exhausted or the database is unreachable |
| `GET /api/v1/health/live` | That the process can answer. It checks no dependency. For an orchestrator that restarts what fails | Nothing but a dead or stuck process |
| `GET /api/v1/health/ready` | That the database answers, that its schema is not older than the release, and that the process is not shutting down. For a load balancer or an orchestrator that decides where requests go | `503` with `Retry-After: 5` |

Use `/api/v1/health` for monitoring and alerts, and the last two for [probes](#probes-per-role).

The container image's own `HEALTHCHECK` calls `/api/v1/health/live` every 30 seconds, with a 120 second start period, on the port of the role the container runs. That tells Docker the process runs, not that the database works.

When only the shared state backend does not answer, `/api/v1/health` still returns `200`, with `{"status": "degraded", "state": "unavailable", "audit": "ok"}`. Restarting or removing the instance from a load balancer would not bring Redis back, and the instance still serves most routes: rate limits fall back to per-process counters (so the effective limit is up to the number of replicas times higher until Redis returns), while features that need shared state, such as MFA, WebSocket tickets and sync claims, answer `503`. Alert on `"status": "degraded"` in the body instead of on the status code. With the default `local` profile the state is in memory, so `state` is always `ok`.

`audit: "degraded"` also answers `200` with `"status": "degraded"`, and the reason is logged at DEBUG as `The audit trail is degraded: <reason>`, so set `LOG_LEVEL=debug` to read it; the body never says which. It means one of these:

- tomorrow's audit partition does not exist;
- the latest sealed audit checkpoint is older than an hour, or no checkpoint was ever sealed although the process has run for longer than about 25 minutes (one checkpoint window, its grace period and one maintenance run);
- an audit record for a refused sign-in or permission failed to write on this instance within the last hour;
- the audit health itself could not be read.

Startup creates the missing daily partitions a week ahead. The audit maintenance job runs once as soon as the scheduler starts and then every 5 minutes: it keeps the partitions a week ahead and seals the checkpoints. It is a scheduler job, not a durable job, so it shows only in the logs, not in the job tables. Check that the scheduler runs and that the audit maintenance job completes in the logs, then that PostgreSQL has the daily partitions of `jasil_audit_log` for the next days, and search the logs for `Audit record ... was not written`. A problem with the partitions or the checkpoint is shared by every replica; a write failure is only that of the instance you probed.

```mermaid
flowchart TD
    P[Probe] --> A{GET /api/v1/about}
    A -- no answer --> D[Process down: restart it]
    A -- 200 --> H{GET /api/v1/health}
    H -- 200, status ok --> OK[Healthy]
    H -- 200, state unavailable --> R[State backend unreachable: check Redis]
    H -- 200, audit degraded --> U[Audit trail unhealthy: check the scheduler, the partitions and the logs]
    H -- 503 --> W[Web process up, database unreachable or connection pool exhausted]
```

None of these endpoints of the API says anything about background work. A worker that has stopped, or a queue that is backing up, shows only in the [job tables](troubleshooting.md#inspect-background-jobs-durable-jobs-only) and the logs.

## Probes per role

The API, the worker and the scheduler answer the same two paths. A worker and a scheduler have no web server, so they answer them on a port of their own, `HEALTH_PORT` (`8081` by default), which serves nothing else.

| `APP_ROLE` | Port | `/api/v1/health/live` answers `200` while | `/api/v1/health/ready` answers `200` while |
| ---------- | ---- | ----------------------------------------- | ------------------------------------------ |
| `api` | `8080` | The process answers | The database answers, its schema is not older than the release, and the process is not shutting down |
| `worker` | `HEALTH_PORT` | Its job loop has moved in the last 32 minutes. A job may run for 30 minutes, and the loop waits for it | The same, once it takes jobs |
| `scheduler` | `HEALTH_PORT` | Its event loop has moved in the last 60 seconds | The same, once the scheduler runs |
| `migrate` | none | It has no probes. It runs, then exits with its result | |

Any failure is a `503`. The body of the API is a [problem document](../integrate/errors-and-limits.md); a worker and a scheduler answer `{"status": "unavailable", "detail": "..."}`. Both say why.

- **Restart on `live`, route on `ready`.** A database outage fails `ready` on every instance and `live` on none, because a restart would not bring the database back.
- **A newer schema is ready.** A [migration step](scaling-and-background-jobs.md#deploying-with-a-migration-step) runs before the rollout, so the replicas of the previous release stay ready until they are replaced.
- **An API that is starting answers nothing.** It listens only after it has migrated the database, or, with `MIGRATE_ON_STARTUP=false`, once the migration step has. Give Kubernetes a startup probe that allows for the longest migration. A worker or a scheduler that waits for the schema answers `live` with `200` and `ready` with `503`.
- **During an upgrade that closes the API** both probes keep answering, so the frontend can show how far the upgrade is.
- **The probes of the API have no rate limit.** Do not publish `HEALTH_PORT` outside the deployment.

```yaml
# Kubernetes, for the API. A worker or a scheduler takes the same probes on port 8081.
startupProbe:
  httpGet: {path: /api/v1/health/live, port: 8080}
  periodSeconds: 10
  failureThreshold: 180 # 30 minutes for the migrations
livenessProbe:
  httpGet: {path: /api/v1/health/live, port: 8080}
  periodSeconds: 10
  timeoutSeconds: 5
readinessProbe:
  httpGet: {path: /api/v1/health/ready, port: 8080}
  periodSeconds: 5
  timeoutSeconds: 5
```

### Stopping an instance

When the API receives `SIGTERM`, `ready` turns `503` at once, and the process keeps serving for `SHUTDOWN_DRAIN_SECONDS`, so that the load balancer stops sending it requests before it stops. Then it finishes the requests it has, closes the open WebSockets with code `1012`, on which clients reconnect to another instance, and stops.

The drain is `0` with the default `local` profile, which has no other instance to send requests to, and `10` seconds with the others. Set it above the time your load balancer needs to notice: its probe interval times the failures it waits for.

The container must be allowed to run longer than the drain. Docker kills a container 10 seconds after asking it to stop, so with a drain set `stop_grace_period: 30s` on the service. Kubernetes allows 30 seconds (`terminationGracePeriodSeconds`).

A worker or a scheduler has nothing to drain: `ready` turns `503` and it stops once the job it runs has ended.

## Checking the running configuration

`GET /api/v1/server-settings/deployment` shows an administrator what a running instance was started with, without shell access to the server. With `$TOKEN` an administrator's [access token](../integrate/authentication.md#sign-in-steps):

```bash
curl -s -H "Authorization: Bearer $TOKEN" https://endurain.example.com/api/v1/server-settings/deployment | jq
```

| Part of the answer | What it shows |
| ------------------ | ------------- |
| Top level | Deployment profile, web processes, public address, time zone and log level |
| `jobs` | Whether durable jobs are on, whether the API process runs them, and the queues, attempts, backoff, lease, batch and poll values |
| `network` | Trusted proxies, allowed redirect addresses, `SSRF_ALLOWED_HOSTS` and `CSP_ADDITIONAL_CONNECT_SRC`, HSTS preload, rate limiting, and whether API keys are accepted in the query string |
| `backends` | The kind of backend behind the shared state, events, file storage and lock (`redis`, `s3` or `local`, for example), and whether you set its address (`is_set`) or it is the default |
| `audit` | Whether the audit checkpoints are signed, and the kind of storage that gets a copy of them outside the database |

Passwords, keys and connection addresses are never shown. An entry of `SSRF_ALLOWED_HOSTS` or `CSP_ADDITIONAL_CONNECT_SRC` that is missing from the answer was refused at startup, and the log says why.

The answer describes the API process that served the request. A container with another role (`APP_ROLE`) and any other replica read their own environment, so give all of them the same variables.

## Logs

| Where | What |
| ----- | ---- |
| Container output (stdout) | One JSON object per line, in `production` and `demo` |
| `app.log` in `LOGS_DIR` | The same records. In `development` it is human-readable text |
| Uvicorn access log | Off unless `LOG_ACCESS=true` |

Set the level with `LOG_LEVEL` (`critical`, `error`, `warning`, `info`, `debug`, `trace`). Raise it to `debug` only while investigating, because debug logs routine work such as every stored record.

`app.log` rolls over at 10 MiB and keeps five old files, but only when a single process writes it. With several web workers, a dedicated worker or several replicas, the file is not rotated, so send the stdout JSON to your platform's log collection instead and keep the file small or off.

### Finding one request

Every response carries an `X-Request-ID` header, and every error body carries the same value as `request_id`. Logs written while handling that request carry it too. A durable background job's log lines carry the id of the request that queued it, so one id finds both the request and its background work. Without durable jobs, work handed to a local pool runs with the context of the request that started it, so its log lines carry the same id. Ask the user for the id, then search for it.

```bash
docker compose logs endurain | grep <request_id>
```

### The log levels

| Level | Means |
| ----- | ----- |
| ERROR | A failure nobody asked for, with its traceback |
| WARNING | A refusal or a degraded path an operator may need to see: a denied caller, a dropped event subscriber, a provider that refused |
| INFO | A change someone would audit: an account created, approved, deleted or linked, settings changed, a background job queued or finished |
| DEBUG | Routine work |

Messages worth alerting on:

| Message | Level | Meaning |
| ------- | ----- | ------- |
| `Dropped an event subscriber: the event-subscriber pool is full` (or `enrichment-subscriber`) | WARNING | An in-process queue was full and a thumbnail, notification or cleanup was skipped. A scheduled job repairs it. See [Background work](background-work-by-module.md#when-something-is-dropped) |
| `Job <label> of pool <pool> failed` | ERROR | A job on a local pool raised. The traceback follows |
| `Too many <pool> jobs in progress` | (503 to the client) | A bounded local pool is full, and the request was refused up front |
| `Inconsistent deployment configuration` | Startup error | Startup stops. The message names the setting |

### In the app

Administrators can read the newest records in **Settings > Server settings > Logs**. It is available only when one process writes the log file, so it is off on the public demo and on multi-process deployments.

## What to watch

- **Database connections.** Each web process holds up to 60. See [Sizing](scaling-and-background-jobs.md#sizing). `/api/v1/health` going `503` under load usually means the pool or PostgreSQL's `max_connections` is exhausted.
- **Dead-lettered jobs** (durable jobs only). `SELECT count(*) FROM jasil_processing_jobs WHERE status = 'dead_letter'`. They are kept for review and never pruned. See [Troubleshooting](troubleshooting.md#inspect-background-jobs-durable-jobs-only).
- **Uploads that stay queued while no job appears.** With `SCHEDULER_ENABLED=false`, this means no scheduler is running, so nothing turns events into jobs.
- **Pending jobs that do not shrink.** On the durable profile with `JOBS_RUN_IN_PROCESS_WORKER=false`, this means no worker is running.
- **Disk space** for `LOGS_DIR` and the data volume, or your bucket's size on object storage. See [Storage and backups](storage-and-backups.md).
- **Audit trail.** `audit` in the `/api/v1/health` body turns `degraded` when tomorrow's partition is missing, the latest checkpoint is over an hour old, no checkpoint was sealed in the first 25 minutes or so after the process started, or a refusal row failed to write recently. A refused sign-in or permission whose audit row cannot be written is logged at ERROR as `Audit record ... was not written`, and the request goes on. An accepted change whose row cannot be written fails with the change. Every audit row needs its day's partition. Startup creates the missing ones a week ahead and the maintenance job, which runs when the scheduler starts and then every 5 minutes, keeps them ahead, so check that the scheduler runs.
- **Mail.** Failed emails are retried only with durable jobs on. A test email in the server settings tells you whether the settings work.
- **Strava.** Its rate limits are per application. When one is hit, syncs stop until it expires and the log says so.
