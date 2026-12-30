# Scaling and background jobs

Endurain runs as a single process by default. This page explains the settings that change that: where shared state lives, how background work is delivered, and how to run extra web workers or a dedicated job worker.

If you run one container with the default compose file, you do not need to change anything here.

## How background work flows

Some work happens after a request returns: map thumbnails, reverse geocoding, retained source files, imports and notifications. Heart-rate, power and pace zones are not stored; they are computed from the zones and thresholds in force on the activity's day whenever an activity's streams are read. Endurain publishes an event when something happens (for example an activity is created), and independent subscribers react to it.

| Mode | Setting | Behaviour |
| --- | --- | --- |
| Best-effort (default) | `JOBS_ENABLED=false` | Subscribers run through the event bus. A failure is logged and swallowed; a scheduled backfill later repairs anything that was missed. |
| Durable | `JOBS_ENABLED=true` | Events are written to the database outbox, relayed into per-subscriber jobs, and run by a worker with retry, backoff and a dead-letter state. |

Without a Redis event bus, subscribers run on a small in-process thread pool (two threads) rather than inside the request, so a request never waits for a thumbnail or a cleanup. Work still queued when the process stops is repaired by the scheduled backfills and sweeps.

Every derived-work subscriber also has a scheduled backfill, so a lost event is repaired in either mode. Durable mode makes recovery faster and visible; it is not required for correctness.

## How events are delivered

How each module behaves, what is retried, what is dropped and what repairs it is in [Background work and failure handling](background-work-by-module.md). The [subscriber catalog](background-work-by-module.md#subscriber-catalog) lists every durable job by id, and [the same event, two deployments](background-work-by-module.md#the-same-event-two-deployments) walks one event through both modes.

When an activity is stored, Endurain publishes an event such as `activity.created`. Subscribers (thumbnails, geocoding, notifications) react to it. Where the event goes depends on your settings.

### Default: one process

```mermaid
flowchart LR
    API[API request] --> DB[(PostgreSQL)]
    API -- after commit --> BUS[In-process event bus]
    BUS --> POOL[Thread pool, 2 threads]
    POOL --> W[Thumbnail, geocoding, notifications]
    W --> FS[(Local disk)]
    SCHED[Scheduled backfills] -. repair missed work .-> W
```

A failure is logged and swallowed. The backfill repairs anything that was lost, for example after a restart.

### Durable jobs with a dedicated worker

```mermaid
flowchart LR
    API[API container] -- same transaction --> DB[(PostgreSQL outbox)]
    DB --> RELAY[Relay]
    RELAY --> JOBS[(Per-subscriber jobs)]
    WK[Worker container] -- claims with a lease --> JOBS
    WK -- retry with backoff, then dead-letter --> JOBS
    API <-- shared state --> R[(Redis)]
    WK <-- shared state --> R
```

The event is written in the same transaction as the activity, so it cannot be lost. A worker claims jobs with a lease and renews it while it runs. If it dies, the reaper requeues its jobs.

### Distributed

```mermaid
flowchart TB
    LB[Load balancer] --> A1[API replica 1]
    LB --> A2[API replica 2]
    A1 & A2 --> PG[(PostgreSQL)]
    A1 & A2 --> RD[(Redis: state and events)]
    A1 & A2 --> S3[(S3-compatible storage)]
    PG --> W1[Worker 1]
    PG --> W2[Worker 2]
    W1 & W2 --> RD
    W1 & W2 --> S3
    W1 & W2 -. advisory lock .-> PG
```

Replicas share no local state: rate limits, login lockout and pending MFA live in Redis, files live in the bucket, a PostgreSQL advisory lock makes sure a scheduled job runs on one replica at a time, and a mark in the shared state makes it run once per interval rather than once per replica. The two platform jobs, the bookkeeping prune and the audit trail maintenance, have no such mark: each process that runs the scheduler runs them every interval, and their own lock only keeps two runs from overlapping. By default that is every API replica, so this load grows with them; [a scheduler of its own](#a-scheduler-of-its-own) stops that.

### Live updates

The browser keeps a WebSocket open to one API replica, and Endurain uses it only to say "something changed, refetch" (for example, a new notification). A process that notices the change, whether another replica or a dedicated worker, publishes that hint on a Redis channel that every replica listens to. The replica holding the user's socket passes it on; the others drop it.

With the default single process there is no Redis involved and the hint is delivered in the same process. A hint is never the record: it is best-effort and can be lost, for example while a replica reconnects to Redis. Notifications are always saved first. The interface polls the unread count every minute while the WebSocket is closed and every 5 minutes while it is open, and refreshes when the connection comes back and when the notifications panel opens, so a lost hint only delays an update.

The channel is called `endurain:realtime` and is shared by the whole Redis server, so two deployments on one server need separate Redis instances.

The `custom` profile is held to the same rule: if it declares more than one process (`WEB_WORKERS` above 1, or a dedicated job worker), startup refuses `memory://` state and events and a `noop://` lock.

## Choosing a deployment shape

| Shape | Use when | Needed |
| --- | --- | --- |
| Single process (default) | Home server, one container | Nothing extra |
| Several web workers | One host, more request capacity | `WEB_WORKERS>1` and `REDIS_URL` |
| Distributed | Several hosts or containers behind a load balancer | `DEPLOYMENT_PROFILE=distributed`, `JOBS_ENABLED=true`, Redis, S3-compatible storage, a shared lock |
| Dedicated worker | Keep job processing off the API | `JOBS_ENABLED=true`, `JOBS_RUN_IN_PROCESS_WORKER=false`, `REDIS_URL`, a second container with `APP_ROLE=worker` |
| Split roles | Many replicas or frequent rollouts: migrate once per rollout and schedule in one place | A distributed or dedicated-worker deployment, and the [migrate](#deploying-with-a-migration-step) or [scheduler](#a-scheduler-of-its-own) role. Each is optional |

!!! warning "Use the `endurain-distributed` image"
    The default `endurain` image does not have the Redis and S3 client libraries. If you use `REDIS_URL`, `EVENTS_URI=redis://…` or `STORAGE_URI=s3://…`, use `ghcr.io/endurain-project/endurain-distributed` for every container: the API, the workers, the scheduler and the migration step. It is the same application with the same tags, so you can switch an existing install by changing the image name. If you build the image yourself, pass `--build-arg PYTHON_EXTRAS=distributed`.

## Settings

| Variable | Default | Notes |
| --- | --- | --- |
| `DEPLOYMENT_PROFILE` | `local` | `local`, `distributed` or `custom`. Only `local` has defaults; the others must name every capability below. |
| `WEB_WORKERS` | `1` | Number of web-server processes. Above 1 requires shared state and a shared lock. |
| `STATE_URI` | unset | Shared ephemeral state: rate-limit counters, the geocoding rate limit, login lockout, pending MFA, MFA setup secrets, Garmin MFA codes, websocket tickets, background job status records and sync claims, and scheduled-job run marks. Falls back to `REDIS_URL`, then `memory://`. |
| `EVENTS_URI` | unset | Event bus. Falls back to `REDIS_URL`, then `memory://` (in-process). `redis://…` uses Redis Streams. The same URI carries the live-update hints between processes (Redis pub/sub). Run that Redis with persistence (`appendonly yes`): one restarted without it loses the events not yet handled, which the scheduled backfills and sweeps repair later, and the log shows an `Event bus consumer poll failed` error with `NOGROUP`. |
| `REDIS_URL` | unset | Default DSN for every Redis-backed capability that has no explicit URI. |
| `STORAGE_URI` | `local://` | Where blobs go (thumbnails, media, images, retained files). `local://` uses `DATA_DIR`; `s3://bucket/prefix` uses S3-compatible storage. |
| `LOCK_URI` | profile default | `noop://` (single process) or `postgres-advisory://` (coordinates scheduled jobs across replicas). Defaults to `postgres-advisory://` when more than one process runs. Takes nothing after `://`: the lock always uses the main database. |
| `JOBS_ENABLED` | `false` | Turns on the durable job queue. |
| `JOBS_QUEUES` | unset | The queues a dedicated worker (`APP_ROLE=worker`) serves, comma-separated: `default`, `background`, `enrichment`. Unset, it serves all three. Needs `JOBS_ENABLED=true` and `JOBS_RUN_IN_PROCESS_WORKER=false`; see [Separate workers for background work](#separate-workers-for-background-work). |
| `JOBS_RUN_IN_PROCESS_WORKER` | `true` | Whether the API process also drains jobs. Set `false` when running dedicated workers, and set it on the API and every worker container: a dedicated worker is a separate process, so the deployment then needs shared state (see [Startup validation](#startup-validation)). |
| `JOBS_MAX_ATTEMPTS` | `5` | Attempts before a job is dead-lettered. |
| `JOBS_BACKOFF_BASE_SECONDS` | `5` | First retry delay; doubles each attempt, randomised to 50 to 100 % of the computed delay. |
| `JOBS_BACKOFF_MAX_SECONDS` | `3600` | Retry delay ceiling. |
| `JOBS_LEASE_SECONDS` | `300` | How long a worker may go silent before its jobs are requeued. A running worker renews the lease every 15 seconds, so this is not a limit on how long a job may run. Must be between 45 and 1800. |
| `JOBS_BATCH_SIZE` | `10` | Jobs claimed (and outbox rows relayed) per pass. |
| `JOBS_POLL_INTERVAL_SECONDS` | `2.0` | Idle wait between empty polls. |
| `EVENT_LOG_ENABLED` | `true` | Record each event's lifecycle in the `jasil_event_log` table for diagnostics. |
| `APP_ROLE` | `api` | What the container runs: `api`, `worker`, `scheduler` or `migrate`. See [Container roles](#container-roles). |
| `MIGRATE_ON_STARTUP` | `true` | Whether the API migrates the database when it starts. With `false` it waits until the [migration step](#deploying-with-a-migration-step) has. |
| `SCHEDULER_ENABLED` | `true` | Whether the API runs the scheduler, the outbox relay, the lease reaper and the startup tasks. With `false` it only serves HTTP and WebSockets, and [a scheduler of its own](#a-scheduler-of-its-own) must run. |
| `SHUTDOWN_DRAIN_SECONDS` | profile default | How long the API keeps serving after `SIGTERM`, while its readiness probe fails. `0` with `local`, `10` with the other profiles. The container needs a longer stop grace period; see [Stopping an instance](monitoring.md#stopping-an-instance). |
| `HEALTH_PORT` | `8081` | Where a worker or a scheduler answers its [health probes](monitoring.md#probes-per-role). It refuses to start when the port is taken, so give each its own when they share a host network. The API does not use it. |

### Container roles

One image runs every role. With the default settings a single `api` container does all of it, and you need none of the others.

| `APP_ROLE` | Runs | How many | Needs |
| --- | --- | --- | --- |
| `api` | HTTP and WebSockets. By default also the migrations, the scheduler and the job worker | One or more | Nothing extra for one |
| `worker` | The durable jobs of the queues in `JOBS_QUEUES`, or of every queue | One or more, or one or more per queue | `JOBS_ENABLED=true` |
| `scheduler` | The recurring jobs, the audit trail maintenance, the outbox relay, the lease reaper and the startup tasks | One; several are safe | `JOBS_ENABLED=true` and several processes with shared state |
| `migrate` | The database migrations, then exits | One run per rollout, before the others | Nothing extra |

## Startup validation

Endurain refuses to start on an inconsistent topology and names the variable at fault. It rejects:

- `distributed` or `WEB_WORKERS>1` with state or events resolving to `memory://`;
- `distributed` with `STORAGE_URI` unset or `local://`, because replicas do not share a disk;
- `distributed` with `AUDIT_EXTERNAL_SINK_URI` on `file://`, for the same reason;
- `distributed` with `JOBS_ENABLED=false`, because the Redis event bus has no retry and does not recover a crashed consumer's in-flight events; only the durable outbox cannot silently drop them;
- more than one process with `LOCK_URI=noop://`;
- `SCHEDULER_ENABLED=false` or `APP_ROLE=scheduler` without `JOBS_ENABLED=true`, or in a deployment of a single process. Without durable jobs the API runs that work on pools of its own, and a second process would take it for work lost in a restart;
- `JOBS_QUEUES` without dedicated workers (`JOBS_ENABLED=true` and `JOBS_RUN_IN_PROCESS_WORKER=false`), or naming a queue other than `default`, `background` and `enrichment`;
- dedicated workers (`JOBS_RUN_IN_PROCESS_WORKER=false` with `JOBS_ENABLED=true`) with state or events resolving to `memory://`, because the API and the workers are separate processes. Every rule above applies to them, even on the `local` profile with one web worker;
- a non-`local` profile that leaves a capability unset;
- a state, event, storage, lock or audit copy address with an unsupported scheme, or that is malformed (an `s3://` address without a bucket, or a `LOCK_URI` with anything after `://`, for example).

With `ENVIRONMENT=development` the deployment-topology rules (the memory, storage, `JOBS_ENABLED`, lock and unset-capability rules above) become warnings instead. The `JOBS_QUEUES`, scheduler and address rules refuse to start in every environment.

Endurain also refuses to start when `JOBS_LEASE_SECONDS` is below 45 (three worker heartbeats) or above 1800 (the longest a single job may run).

An API with `SCHEDULER_ENABLED=false` logs a warning at startup that a scheduler must run, as it does for a worker with `JOBS_RUN_IN_PROCESS_WORKER=false`: it cannot see whether one does.

To run these checks before a rollout, use [`python -m cli check-config`](operations.md#check-the-configuration-first).

## Recipes

### More web workers on one host

```env
WEB_WORKERS=4
REDIS_URL=redis://redis:6379/0
```

Local storage still works because the workers share the host disk. The lock defaults to `postgres-advisory://`.

### Durable jobs with a dedicated worker

```env
JOBS_ENABLED=true
JOBS_RUN_IN_PROCESS_WORKER=false
REDIS_URL=redis://redis:6379/0
```

Set `JOBS_RUN_IN_PROCESS_WORKER=false` for the API and for the worker alike. `REDIS_URL` is required: the API and the worker are separate processes and share state through it. Add a second service from the same image:

```yaml
  endurain-worker:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: worker
    depends_on:
      - endurain
```

The API applies database migrations at startup, or a [migration step](#deploying-with-a-migration-step) does; the worker does not. A worker started earlier waits, logging that it is waiting, until the schema is current, then starts claiming jobs.

### Separate workers for background work

A worker claims up to `JOBS_BATCH_SIZE` jobs at a time and runs them one after another, so a batch of slow jobs makes everything behind it wait. Endurain puts each kind of slow work on a queue of its own:

| Queue | Work | Why it is separate |
| --- | --- | --- |
| `default` | Everything a user waits on: an upload's import, a provider sync, an email, a notification | Short; it must never wait behind the others |
| `background` | A bulk import, a profile export or import, a gear or account deletion | A user asked for it and waits for it to finish, but it can take minutes |
| `enrichment` | Map thumbnails and reverse geocoding of stored activities, the reprocess of every activity below the current analysis version, and the background data migrations of an upgrade | Nobody waits on it. Thumbnails and geocoding call outside servers at their pace: a lookup books its turn under the geocoding rate limit (one a second for the public Nominatim) and the job runs again then, so a burst of uploads leaves a geocoding backlog that drains at that rate without holding the worker. The reprocess and each data migration run one bounded pass at a time, each ending after about a third of `JOBS_LEASE_SECONDS` |

Give each queue workers of its own:

```yaml
  endurain-worker:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: worker
      JOBS_QUEUES: default
    depends_on:
      - endurain

  endurain-background-worker:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: worker
      JOBS_QUEUES: background
    depends_on:
      - endurain

  endurain-enrichment-worker:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: worker
      JOBS_QUEUES: enrichment
    depends_on:
      - endurain
```

A worker that serves several queues takes a batch from each in turn, so `JOBS_QUEUES: background,enrichment` on one worker still keeps an export or a deletion from waiting behind more than one batch of thumbnails and lookups. A geocoding lookup waits for no turn, so it never holds an enrichment worker back from thumbnails. More enrichment workers make thumbnails faster, but not geocoding, whose rate limit is shared by every process.

A worker logs the queues it serves when it starts. Jobs on a queue no running worker serves stay pending. An upgrade whose data migration keeps the API closed until it ends runs it on `enrichment`, so while it is pending and no running worker serves that queue, the process that runs the scheduler logs an error every hour. The API's in-process worker serves every queue, so a single container has no such split, and Endurain refuses to start when `JOBS_QUEUES` is set without `JOBS_RUN_IN_PROCESS_WORKER=false`.

### Distributed

```env
DEPLOYMENT_PROFILE=distributed
REDIS_URL=redis://redis:6379/0
STORAGE_URI=s3://my-bucket/endurain
LOCK_URI=postgres-advisory://
JOBS_ENABLED=true
```

Every replica must share the same database, Redis and bucket. Run one or more workers with `APP_ROLE=worker`.

Point the load balancer at each replica's [readiness probe](monitoring.md#probes-per-role), and give the API containers `stop_grace_period: 30s`: a stopped replica keeps serving for 10 seconds, and Docker kills it after 10 seconds by default.

### Deploying with a migration step

By default the first API replica to start migrates the database while the others wait. With a migration step, a container of its own does it once per rollout and the API never changes the schema:

```env
MIGRATE_ON_STARTUP=false
```

```yaml
  endurain-migrate:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: migrate
    restart: "no"

  endurain:
    # …
    depends_on:
      endurain-migrate:
        condition: service_completed_successfully
```

Give the step the same image and environment as the API and, with `local://` storage, the same volumes: some data migrations rewrite stored files.

It upgrades the schema, runs the data migrations startup runs, publishes the audit catalog, logs the revisions before and after, and exits. The exit status is `0` on success and non-zero on failure, so a pipeline can stop the rollout there. Running it again on a current database changes nothing. Two runs at once are safe: the second waits for the first, for up to 10 minutes.

An API, worker or scheduler started before the step has finished waits until the schema is current, logging that it is waiting, and does not answer requests meanwhile (a worker and a scheduler answer their [health probes](monitoring.md#probes-per-role)). An API stopped while it waits ends only when the container's stop grace period runs out. The wait has no limit: if no migration step runs, the process waits on.

**Data migrations of an upgrade that run in the background** are not part of the step, because they can take hours. The process that runs the scheduler requests them at startup and every hour, and the job workers run them on the `enrichment` queue. An upgrade that keeps the API closed until its data is ready (`GET /api/v1/public/upgrade`) therefore ends only when a scheduler and a worker that serves `enrichment` run.

**Database users.** The migration step is the only role that changes the schema, so it alone needs to connect as the owner of the tables. The other roles can connect as a user that only reads and writes rows: the audit trail's daily partitions, which the scheduler creates and drops, go through database functions that run with the rights of the owner, so that user needs `EXECUTE` on them.

### A scheduler of its own

Every API process runs the scheduler by default, so its database load grows with the number of replicas, and each rolling deploy repeats the startup tasks. To run it once, turn it off in the API:

```env
SCHEDULER_ENABLED=false
```

and add a scheduler:

```yaml
  endurain-scheduler:
    image: ghcr.io/endurain-project/endurain-distributed:latest
    env_file: .env
    environment:
      APP_ROLE: scheduler
```

One scheduler is the normal setup. A second one is safe: a job with a lock still runs once per interval. The scheduler runs no durable job and serves nothing over HTTP but its [health probes](monitoring.md#probes-per-role).

While no scheduler runs, requests are served but no event becomes a job: uploads stay queued, and nothing repairs missed work. The queued events are relayed once it is back. The audit trail also reports `degraded` in [`/api/v1/health`](monitoring.md#health-endpoints) after about an hour.

On a new installation the scheduler prints the [setup token](quick-start.md#first-sign-in), because printing it is a startup task.

## What to watch

- When the event bus is Redis and `JOBS_ENABLED=false`, the API logs a warning at startup: delivery is best-effort, with no per-subscriber retry and no recovery of a crashed consumer's in-flight events. The scheduled backfills still repair the results; enable `JOBS_ENABLED` for retries you can see.
- Without `JOBS_ENABLED`, a Strava or Garmin Connect sync runs on a small pool inside the API process and is lost if that process stops. Its claim in the shared state then blocks another sync of the same kind for that user until it expires (30 minutes). A Strava or Garmin Connect account link always runs on such a pool, because it holds a one-time code or the user's credentials that are never stored in a job; a link lost this way is simply started again once its claim expires.
- A burst of events that fills an in-process subscriber pool (500 pending in each of the two, one for thumbnails and geocoding and one for the rest) drops the excess subscribers with a warning. Derived work such as thumbnails is repaired by its scheduled backfill, at once after a bulk import; a notification is not, so enable `JOBS_ENABLED` when losing one is not acceptable.
- With `JOBS_ENABLED=true` and `JOBS_RUN_IN_PROCESS_WORKER=false`, jobs accumulate unless a worker is running, and with `JOBS_QUEUES` set, unless a worker serves their queue. With `SCHEDULER_ENABLED=false`, events do not even become jobs unless a scheduler is running.
- A worker killed mid-job is not noticed instantly: its job is requeued once the lease expires and the reaper (which runs every minute) sees it, so expect it to finish a few minutes late rather than be lost.
- A single job is abandoned after 30 minutes of running, even while its worker is healthy; it is handed back to the reaper like a job whose worker died.
- Dead-lettered jobs are kept for review and are never pruned automatically.
- Each API process keeps at most five live-update sockets per user (the oldest is closed), so with several replicas a user can hold up to five per replica.
- After an admin changes the map tile server, the replica that handled the save allows the new tile domain in its content security policy at once; the other replicas pick it up within 30 seconds, so maps from a new tile server can be blocked there for that long.
- The mail and geocoding settings are cached for five seconds in each process, so an admin change reaches every replica within that time.
- A database statement that waits longer than `DB_LOCK_TIMEOUT_SECONDS` (30 seconds by default) for a row lock fails instead of waiting, and a request that cannot get a database connection within `DB_POOL_TIMEOUT_SECONDS` (30 seconds by default) fails. A statement of an API request may run for at most 30 seconds, as long as the web interface waits for an answer, and then fails with `503` and `Retry-After`. `DB_STATEMENT_TIMEOUT_SECONDS` bounds how long any statement may run, background work included but not the schema migrations at startup; it is off by default, and when it is lower than 30 seconds it also applies to requests.

## Sizing

Each web process keeps its own database pool of up to 60 connections by default (`DB_POOL_SIZE` 20 plus `DB_MAX_OVERFLOW` 40) and about 40 request threads. A request waits up to `DB_POOL_TIMEOUT_SECONDS` (30 seconds by default) for a free connection before it fails.

- Total connections are `(DB_POOL_SIZE + DB_MAX_OVERFLOW) × (web workers + replicas + dedicated workers + schedulers)`, which is `60 × …` by default. Keep that below PostgreSQL's `max_connections` (100 by default): lower `DB_POOL_SIZE` and `DB_MAX_OVERFLOW`, or put PgBouncer in front of the database. At startup the API logs a warning when its own pools (`WEB_WORKERS` processes, plus one when `JOBS_ENABLED=true`) could already exceed what PostgreSQL allows; it cannot see replicas, schedulers or further workers, so a missing warning does not prove the whole deployment fits.
- Each coordination lock held through `postgres-advisory://` keeps one more connection open for as long as the job runs.
- `postgres-advisory://` uses session-level advisory locks, which only work on a connection that stays pinned to one PostgreSQL backend. Behind PgBouncer in transaction pooling mode the lock and its release can land on different backends, so two replicas can both believe they hold it. Point `DB_HOST` at PgBouncer in session mode, or at PostgreSQL directly. Either way the lock is lost if its connection drops mid-job, so every coordinated job is idempotent: the lock only avoids duplicated work.
- Each activity file is parsed in a child process limited to 1.5 GiB of data and 5 minutes of CPU time; a file past either is refused. A parse still running after 10 minutes, which only a host busy with other work reaches, is retried instead. A file at the 500,000-sample cap peaks at about 700 MB; a typical file needs a few tens of MB. Size memory for one parse per ingestion worker thread (2 in the API process without durable jobs) plus one for the activity reprocess, on top of the processes themselves. The limit counts memory that is reserved but not used, and numpy's OpenBLAS reserves about 33 MB per CPU thread, so keep `OPENBLAS_NUM_THREADS=1`, which the Docker image sets: without it a host with about 40 CPU threads or more has no room left to parse a file (see [Troubleshooting](troubleshooting.md#every-activity-file-is-refused-for-its-memory)).
- A slow job does not need a long lease: the worker renews it while the handler runs, so only a worker that stops responding (a crash, a lost network) loses its jobs. Keep `JOBS_LEASE_SECONDS` comfortably above 45 so a brief stall is not mistaken for a crash.
- S3 requests time out after 10 seconds to connect and 60 seconds to read, and make up to three attempts, so an unreachable bucket can hold a thread for minutes. Prefer a bucket in the same region as the application.
- Leftover work is cleaned up on a schedule: ingestion jobs that stop progressing are failed after 24 hours (a folder import that was still being packed, after 15 minutes), and staged uploads and bulk-import archives that no job references are removed after 2 days.

## Strava and Garmin Connect syncs

Every hour Endurain queues one refresh job per user who has linked Strava or Garmin Connect, and each job syncs the last 24 hours for that user (and refreshes their Strava token first). A user whose previous refresh of the last 24 hours has not finished is skipped, so a backed-up queue does not grow; a date-range sync the user started does not hold it back. The same jobs back the "retrieve activities" buttons in settings, which return a job you can poll. A date-range sync is fetched in parts of at most 30 days, fewer when a provider's API allows less per call (both providers' activities use 30), and a user has one open per provider; on a durable worker a pass ends at its time budget and the same job continues, so a long range does not hold a worker.

- Each job is independent, so jobs are spread across workers, retried with backoff when durable jobs are enabled, and one slow account cannot hold up the others.
- Strava's rate limits are per application. When one is hit, every process and replica stops calling Strava until it expires; the state is shared through `STATE_URI`.
- A provider activity sync that hits a rate limit is not retried into it and does not fail at once. Its job is `queued` with `retry_after` set to the time the limit clears (Strava: 15 minutes for the short limit, UTC midnight for the daily one; Garmin Connect: 15 minutes per account), and a check that runs every five minutes queues it again once that time has passed. The wait is counted on the database's clock, so replicas whose clocks drift apart agree on when the job is due. This works the same with and without `JOBS_ENABLED`, and does not use up the job's retry attempts. After 12 waits in a row without finishing a part, the next limit fails it. A Garmin Connect health range sync that hits a limit waits the same way: its job is `queued` with `retry_after`, and a check every five minutes queues it again from the part it had not finished, up to 12 waits in a row without finishing a part, after which it fails. Its wait is counted on the platform clock, not the database's. A Strava gear sync or unlink that hits a limit waits the same way and starts over when it runs again, up to 12 waits in a row; without `JOBS_ENABLED` and with the in-memory state, a restart loses it and the user starts it again. A Garmin Connect gear sync, an activity file sync or the scheduled pull of the last days of health data that hits a limit still ends as failed, and the user starts it again or waits for the next pull.
- Without `JOBS_ENABLED`, the jobs run on the API process's small background pool. Hourly refreshes lost in a restart are failed at startup and queued again right away by the startup fan-out, while uploads, bulk imports and date-range activity syncs are resumed at startup instead, a date-range sync from the part it had not finished (all with a single web worker only). A Garmin Connect health range sync is lost in a restart and the user starts it again; with several web workers its claim stays for up to 30 minutes.

## Bulk imports

A bulk import is one job over one staged archive. It runs in short batches (each bounded by a number of files and a fraction of `JOBS_LEASE_SECONDS`); a batch that leaves files over records how far it got and queues its own continuation, which goes to the back of the queue so large imports interleave with other work. A crash resumes from the recorded position. Without `JOBS_ENABLED` the whole import runs on the API process's background pool instead. A restart of a single-worker local deployment submits the open imports to the pool again at startup; they continue after the recorded position, and a folder import that was still being packed is failed.

Importing from a folder on the server is node-bound: the folder is packed on the instance that received the request, so on a deployment with several API replicas it must be mounted where that request can reach it. Uploading a ZIP has no such requirement.

The [automatic import of the folders](../features/importing.md#importing-the-folder-automatically) reads and packs them on the instance that runs the scheduler: the API by default, or the [scheduler of its own](#a-scheduler-of-its-own). Mount the `activity_files/bulk_import` directory there, writable, because the imported files are removed. When several instances run the scheduler, any of them may do an hour's scan, so mount the same directory on all of them.
