# Background work and failure handling

Endurain does some work after a request has returned: map thumbnails, reverse geocoding, notifications, emails, imports and provider syncs. This page explains how that work is delivered, what happens when it fails or is dropped, and how each module behaves on a single process versus a distributed deployment.

For the settings that choose the mode, see [Scaling and background jobs](scaling-and-background-jobs.md). For how to write a subscriber, see [Events and subscribers](../developer-guide/events-and-subscribers.md).

## Two kinds of background work

The distinction explains most of the behaviour below.

| Kind | Example | If it is lost |
| ---- | ------- | ------------- |
| **Derived work** reacts to something that already happened and can be recomputed from the database | A thumbnail, a location, deleting a file after an activity is deleted | A scheduled job later finds what is missing and repairs it |
| **A command** is something a user asked for | An import, an upload, a provider sync, an email | Nothing repairs it. Its result is recorded on a job or state record, a failure is shown to the user, and the user starts it again |

Every piece of derived work has a reconciliation net, a scheduled job that repairs lost work. Commands deliberately have none; their module says why in `subscriber_registry.py`, and the reasons are summarised in the table per module below.

## How an event is delivered

An event is a fact such as `activity.created`. The module that causes it publishes it in the same step as the change. What happens next depends on `JOBS_ENABLED` and the event bus.

```mermaid
flowchart TD
    P[Service changes data and publishes an event] --> J{JOBS_ENABLED?}
    J -- yes: durable --> O[Event written to the outbox in the same transaction]
    O --> R[Relay creates one job per subscriber]
    R --> W[A worker claims each job with a lease and runs it]
    W -- fails --> B[Retry with backoff]
    B --> W
    B -- attempts used up --> DL[Dead letter: kept for review]
    W -- succeeds --> D[Done]
    J -- no: best effort --> C[Commit first, then publish]
    C --> E{Event bus}
    E -- memory, one process --> Q[Queue on a small in-process pool]
    E -- Redis --> RB[Consumer thread of each process]
    Q --> H[Handler runs once. A failure is logged and dropped]
    RB --> H
    H --> N[Scheduled reconciliation repairs what was lost]
    DL --> N
```

Two points are easy to miss:

- **Durable:** the outbox row is committed with the data, so an event cannot be lost between "the activity was saved" and "something was told". If the transaction rolls back, the event goes with it.
- **Best effort:** the event is published after the commit. If the process dies in between, or a handler fails, nothing retries it. A handler that raises is logged and swallowed so that it can never break the request that caused the event.

Handlers must therefore be idempotent (delivery is at least once on the durable path) and must not assume they ran (best effort can lose them).

### What the durable path guarantees

| Behaviour | Value |
| --------- | ----- |
| Attempts before a job is dead-lettered | `JOBS_MAX_ATTEMPTS`, 5 |
| Wait before a retry | `JOBS_BACKOFF_BASE_SECONDS` (5 s), doubling each attempt, up to `JOBS_BACKOFF_MAX_SECONDS` (1 hour), randomised to 50 to 100 % of that delay |
| A job claimed by a worker that goes silent | Requeued once its lease (`JOBS_LEASE_SECONDS`, 300 s) lapses. A running worker renews it every 15 s. The reaper runs every minute |
| A single job that runs too long | Abandoned after 30 minutes and handed to the reaper, even if its worker is healthy |
| A dead-lettered job | Kept for review. Never pruned automatically |
| Completed jobs and relayed outbox rows | Pruned after the [job retention](advanced-setup.md#event-log-and-job-history-retention), 90 days by default |

```mermaid
stateDiagram-v2
    [*] --> pending: Relay creates the job
    pending --> claimed: Worker claims it with a lease
    claimed --> completed: Handler returns
    claimed --> pending: Handler raises, retry later with backoff
    claimed --> pending: Lease lapsed, worker presumed dead
    pending --> dead_letter: Attempts used up
    claimed --> dead_letter: Last attempt failed
    completed --> [*]
    dead_letter --> [*]
```

### What happens when a job dead-letters

For derived work, nothing more: the reconciliation net will fill the gap. For a **command** a user is waiting on, the module registers an `on_dead_letter` callback that closes the user-visible state, so the user sees "failed" instead of "processing" until a timeout. Those are:

- activity uploads, provider refreshes and bulk imports (the job is marked failed),
- Garmin Connect and Strava syncs (the sync state becomes failed, so another can be queued),
- profile imports and exports, undos of a bulk import, gear deletions, bulk visibility edits and account deletions (the state becomes failed).

A scheduled pass that runs every minute delivers the callbacks, so one runs also when the job died without raising, for example a worker killed mid-job, whose own error handling never ran.

## The same event, two deployments

The delivery flowchart above shows the choices. This is what actually runs, step by step, when an activity is stored, side by side. The settings that select each column are in [Scaling and background jobs](scaling-and-background-jobs.md#settings), and the topologies are drawn in [How events are delivered](scaling-and-background-jobs.md#how-events-are-delivered).

```mermaid
sequenceDiagram
    autonumber
    participant API as API process
    participant DB as PostgreSQL
    participant Q as Queue or relay
    participant W as Thumbnail handler
    participant S as Scheduler

    rect rgb(235, 245, 255)
    Note over API,S: Local: JOBS_ENABLED=false, one process
    API->>DB: Commit the activity
    API->>Q: Publish activity.created on the in-process bus
    Q->>W: Queue it on the 2-thread network pool, 500 waiting at most
    W->>DB: Render and record the thumbnail
    Note over Q,W: If the queue is full, the handler is skipped and a warning is logged
    S->>Q: Hourly: publish a thumbnail backfill request
    Q->>W: Queue it on the network pool
    W->>DB: Render activities that have no thumbnail, for up to 10 minutes
    end

    rect rgb(240, 255, 240)
    Note over API,S: Distributed: JOBS_ENABLED=true, several replicas and workers
    API->>DB: Commit the activity and the outbox row together
    Q->>DB: Relay, every 5 s: turn the outbox row into one job per subscriber
    W->>DB: Claim the job with a lease, renewed every 15 s
    W->>DB: Render and record the thumbnail
    Note over Q,W: A failure retries with backoff, then dead-letters after 5 attempts
    S->>DB: Reaper, every minute: requeue jobs whose lease lapsed
    S->>DB: Hourly, under a lock: only one replica publishes the backfill request
    Q->>W: Relay it as a job on an enrichment worker
    W->>DB: Render activities that have no thumbnail, for up to 10 minutes
    end
```

The processes involved differ too:

```mermaid
flowchart LR
    subgraph L[Local, one container]
      LA[API process] --- LP[In-process pools: subscribers, network subscribers, ingestion, Garmin sync, profile transfer]
      LA --- LS[Scheduler, no lock needed]
    end
    subgraph D[Distributed]
      DA1[API replica 1]
      DA2[API replica 2]
      DW1[Worker 1]
      DW2[Worker 2]
      PG[(PostgreSQL: outbox and jobs)]
      RD[(Redis: state, events, realtime)]
      LK{{Coordination lock}}
      DA1 & DA2 -- publish --> PG
      DA1 & DA2 -- relay every 5 s, reap every minute --> PG
      DW1 & DW2 -- claim jobs, SKIP LOCKED --> PG
      DA1 & DA2 & DW1 & DW2 --- RD
      DA1 & DA2 -- scheduled jobs --> LK
    end
```

What each part does:

| Part | Runs where | Job |
| ---- | ---------- | --- |
| Outbox | PostgreSQL | Holds an event, committed in the same transaction as the change that caused it |
| Relay | Every process that runs the scheduler, every 5 s | Fans an outbox row out into one job per subscriber. Safe on several replicas: it coordinates with `SELECT ... FOR UPDATE SKIP LOCKED` and the fan-out is idempotent |
| Worker | The API process (`JOBS_RUN_IN_PROCESS_WORKER=true`) or a dedicated `APP_ROLE=worker` container | Claims jobs with a lease and runs the handlers. Workers compete for jobs, so adding workers adds throughput |
| Reaper | Every process that runs the scheduler, every minute | Requeues jobs whose lease lapsed, and abandons a job that has run for 30 minutes |
| Scheduler | Every API process by default, or an `APP_ROLE=scheduler` container when the API has `SCHEDULER_ENABLED=false` | Runs the [scheduled jobs](#scheduled-jobs). Jobs with a lock run on one replica per interval |
| Event log | PostgreSQL | One row per event and subscriber for diagnostics, pruned after the [event log retention](advanced-setup.md#event-log-and-job-history-retention) |

Workers do not run the scheduler, the relay or the reaper, so with `JOBS_RUN_IN_PROCESS_WORKER=false` at least one process that does, an API or a [scheduler](scaling-and-background-jobs.md#a-scheduler-of-its-own), must stay up for jobs to be relayed. Workers do not apply database migrations either; one started before the API or the [migration step](scaling-and-background-jobs.md#deploying-with-a-migration-step) has waits until the schema is current before it claims jobs.

## When something is dropped

| Situation | What happens | How it is repaired | How you see it |
| --------- | ------------ | ------------------ | -------------- |
| A queue of an in-process subscriber pool is full (500 waiting on each) | The subscriber is skipped. The end of a bulk import, and the efforts it catches up, wait up to a minute for a place instead | The reconciliation net of that module, at once after a bulk import | WARNING `Dropped an event subscriber: the event-subscriber pool is full`, or `enrichment-subscriber` |
| A best-effort handler raises | Logged and ignored. No retry | The reconciliation net, or the user retries a command | ERROR with the traceback |
| The process stops with work queued on an in-process pool | The queued work is lost | Derived work: the nets. Commands: the user retries | Nothing is logged for work that never started |
| A bounded local pool for a command is full (uploads, imports, syncs, Garmin Connect and Strava links, profile import and export, gear and account deletion, bulk edit) | The request is refused **before** anything is staged, with `503` and a message to try again shortly | The client retries | `503 Too many <name> jobs in progress; try again shortly` |
| The pool fills between accepting the request and starting the job | The job is closed as failed instead of left pending | The user retries | Logged, and the job shows failed |
| A durable job fails every attempt | Dead-lettered, and the user-visible state is closed | A net for derived work, or the user retries | Row in `jasil_processing_jobs` with status `dead_letter` |
| Redis is down while a realtime hint is sent | The hint is lost | The client refetches (the unread count every minute while the WebSocket is closed and every 5 minutes while it is open, on reconnect, when the menu opens) | WARNING `Dropped a realtime hint for key ...: publish failed` |
| A notification's handler is dropped | The notification is not created, and not recreated later | None: notifications have no net | WARNING for the dropped subscriber |
| A provider rate limit outlasts 12 waits in a row that got no further | The sync or refresh is failed with `too_many_requests` | The user starts it again | The job shows failed; a range sync also sends a `provider_sync_finished` notification |

Notifications are the one derived item without a repair, on purpose: the activity or follow row is the source of truth and the notification is a transient signal.

## Subscriber pools

Without durable jobs, bus subscribers run on two small pools inside the API process, each of 2 threads holding at most 500 jobs, running and waiting:

| Pool | What runs on it |
| ---- | --------------- |
| `event-subscriber` | Everything that does not wait on a map tile server or a geocoder: training data, calories, notifications, emails, cleanup |
| `enrichment-subscriber` | Map thumbnails, reverse geocoding and the conversion of activity photos to WebP, the work the `enrichment` queue holds when durable jobs are on. A slow provider fills this pool and drops only its own work |

## After a bulk import

A large import publishes events faster than they are handled, so some are dropped. When a bulk import ends, succeeded or failed, `activity.bulk_import_finished` notifies the user and, if the import added something, runs the nets of the derived work at once, each under the lock of its scheduled job, so a pass never runs twice side by side:

- The training effort net, then the training load net. When they are done, `training_load.efforts_caught_up` runs the threshold detection sweep, which reads the efforts.
- The calorie sweep.
- The location backfill and a thumbnail backfill pass, behind the lookups and renders already waiting.

Without durable jobs the training and calorie sweeps run on the scheduler, and the two backfills on the `enrichment-subscriber` pool. With durable jobs they are jobs on the `enrichment` queue. A net whose lock another pass holds is skipped, and the next scheduled pass covers what that one did not. Notifications have no net and are not repaired.

## Scheduled jobs

Recurring jobs are declared by each module and run by the scheduler, in the API process unless a [scheduler of its own](scaling-and-background-jobs.md#a-scheduler-of-its-own) runs. Most hold a named lock, so only one replica runs them.

| Job | Every | Lock | What it does |
| --- | ----- | ---- | ------------ |
| Request a thumbnail backfill | 60 min | yes | Net for thumbnail generation; a subscriber renders missing thumbnails for up to 10 minutes per pass. Requests made in the same hour, by the tick or by replicas starting, share one pass |
| Reconcile the thumbnail storage | 24 h | yes | Net for thumbnail cleanup: removes thumbnails whose activity is gone and clears the reference of an activity whose thumbnail is missing, so the next backfill pass renders it again |
| Backfill missing locations | 60 min | yes | Net for reverse geocoding: looks up activities without a location, one at a time under the rate limit, for up to 10 minutes per pass |
| Request the activity reprocess | 60 min | yes | Net for the reprocess: while any activity is below the current analysis version (one restored from a profile archive, one a stopped or dead-lettered pass left), requests a pass, which recomputes it from its original file. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the track overviews | 60 min | yes | Net for the track overviews of the samples v0.22 stored before the global map: while that data migration is not executed, requests a pass, which computes the overview of the samples that have none, one activity at a time, each committed on its own. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the activity media sizes | 60 min | yes | Net for the sizes of the activity media stored before v2027.1, which count towards the [storage an account uses](advanced-setup.md#account-limits): while that data migration is not executed, requests a pass, which reads the size of each file that has none from the storage's metadata, without downloading it. A file that is missing keeps no size. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the thumbnail colours | 60 min | yes | Net for drawing the thumbnails stored before v2027.1 again in the colours of their sports: while that data migration is not executed, requests a pass, which draws the thumbnail of each activity that has one again, one activity at a time, each replacing the stored image in place. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the activity peaks | 60 min | yes | Net for the peaks of the samples stored before v2027.1: while that data migration is not executed, requests a pass, which computes the peaks of the samples that have none, one activity at a time, each committed on its own, and requests the threshold detection when it ends. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the threshold detection | 60 min | yes | Net for the detection of the training thresholds of the activities stored before v2027.1: while that data migration is not executed and the reprocess, the peaks, the training efforts and the heart-rate sources are, requests a pass, which settles the detected thresholds of one user at a time. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the activity file compression | 60 min | yes | Net for compressing the retained activity files stored before v2027.1: while that data migration is not executed, requests a pass, which compresses the files one at a time with the API open, repoints each row and deletes each uncompressed copy an hour after its compressed copy replaced it; the last old copies, and the files under `processed/` no row names, are removed by the next request, which marks the migration executed. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Detect training thresholds | 24 h | yes | Net for the threshold detection subscribers: settles the detected thresholds of every user who has activities, which reaches an activity whose event was missed and the effects of a reprocess, a better source, a profile restore, a merge, a delete or a training effort stored after its activity was settled, none of which publish an event the detection listens to. A user whose detection fails is logged and left for the next sweep, and a database out of reach stops the sweep |
| Request the training efforts | 60 min | yes | Net for the training efforts of the activities stored before v2027.1: while that data migration is not executed, requests a pass, which computes the effort of each activity with samples that has none or a stale one, one activity at a time, each committed on its own, and requests the threshold detection when it ends. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the activity heart-rate sources | 60 min | yes | Net for the heart-rate source of the activities stored before v2027.1: while that data migration is not executed, requests a pass, which reads the original FIT file of each activity that has one and no source, and stores the source the file names, one file at a time, each committed on its own, and requests the threshold detection when it ends. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the workout types | 60 min | yes | Net for the activities of a sport Endurain did not recognise before v2027.1 (climbing, mountaineering, kitesurfing, cross-country skiing, ice skating, snowboarding, e-biking and table tennis), stored as a workout: while that data migration is not executed, requests a pass, which reads the original file of each workout that has one and, when the file names one of these sports, gives the activity its type and reads it again, with its climbs, one activity at a time, each committed on its own, with the API open. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the pool lengths | 60 min | yes | Net for the pool swims stored before v2027.1: while that data migration is not executed, requests a pass, which reads the original FIT file of each pool swim that has one and no lengths, and stores its lengths, its pool length and its stroke, one activity at a time, each committed on its own, with the API open. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Request the best efforts | 60 min | yes | Net for the best efforts (the fastest time over each distance and the highest mean power over each window) of the samples stored before v2027.1: while that data migration is not executed, requests a pass, which computes the best efforts of the samples that have none, one activity at a time, each committed on its own, with the API open. Requests made in the same hour, by the tick or by replicas starting, share one pass, and while one request's pass walks, a later request's pass ends at once |
| Settle training efforts | 60 min | yes | Net for the training effort of new activities: settles, for up to 10 minutes per pass and in id order, the activities with samples whose effort is missing, was computed by an older version of the algorithm, or was computed from samples that have since been replaced; the data migration, not this net, fills the activities stored before v2027.1 |
| Recompute daily training loads | 60 min | yes | Net for the daily load subscribers, and the first computation of the daily loads of the users created before v2027.1: for up to 10 minutes per pass, recomputes each user whose daily loads are pending (never computed first), then each user whose daily loads were computed more than a day ago, which reaches a change no event announced (a profile restore, a reprocess, an activity dated after the day it was stored on). A user whose recompute fails is logged and left for the next pass, and a database or shared state out of reach stops the pass |
| Settle activity calories | 24 h | yes | Net for the calorie subscribers: settles the calories of every user's activities, which estimates those stored before estimates existed and reaches an activity whose event was missed, one restored from an archive, one a better source or a reprocess left without calories, and one whose owner's body changed while no event said so. A user whose settling fails is logged and left for the next sweep, and a database out of reach stops the sweep |
| Report an upgrade no worker can finish | 60 min | yes | With dedicated workers, while a walk that closes the API is pending and no running worker serves the `enrichment` queue its passes run on, logs an error naming the queue |
| Remove retained activity files nothing references, and those past the retention | 24 h | yes | Net for file cleanup, and the retention of original files. When an administrator keeps original files for a number of days, or not at all, a database query first clears the file of every activity whose file is older than that, and moves those files to `deleting`; a file an activity below the current analysis version references is never expired. A database query moves crashed uploads (`pending` over a day), files no activity references and failed deletions to `deleting`, then deletes each blob and row; it lists no storage |
| Remove orphaned activity photos | 24 h | yes | Net for photo cleanup |
| Convert activity photos to WebP | 60 min | yes | Net for the photo conversion, which it requests while a stored photo is not WebP or an old file is due for deletion; does nothing while the [setting](../features/server-settings.md#activity-photos) is off |
| Remove activity deletion records past their retention | 24 h | yes | Retention |
| Queue a provider refresh for every user with Strava or Garmin linked | 60 min | yes | Fan-out, one job per user |
| Queue again provider refreshes whose rate limit cleared | 5 min | yes | Releases deferred refreshes |
| Import the new files in the users' import folders | 60 min | yes | Starts a folder import per user with new files; does nothing while the [setting](../features/server-settings.md#bulk-import) is off |
| Fail ingestion jobs that stopped progressing | 60 min | yes | Closes jobs stuck in processing |
| Prune ingestion job records | 24 h | yes | Retention |
| Remove staged ingestion blobs nothing reads | 24 h | yes | Cleanup |
| Remove failed bulk-import files past the [job retention](advanced-setup.md#event-log-and-job-history-retention) | 24 h | yes | Retention |
| Pull the last days of health data from every provider | 4 h | yes | One sync per linked user and provider |
| Queue again health syncs whose rate limit cleared | 5 min | yes | Releases the health range syncs a rate limit deferred |
| Delete the Strava data of users who revoked access on Strava | 60 min | yes | Deletes it once the 7-day grace period has passed without a relink |
| Queue again Strava gear syncs and unlinks whose rate limit cleared | 5 min | yes | Releases the gear syncs and unlinks a rate limit deferred |
| Remove staged profile imports and exports | 6 h each | yes | Cleanup |
| Queue again account deletions that never finished | 60 min | yes | Net for account deletion |
| Remove user photos no user names | 24 h | yes | Cleanup |
| Remove gear and gear component deletion records past their retention | 24 h each | yes | Retention |
| Remove health record deletion records past their retention | 24 h | yes | Retention |
| Purge read notifications past retention | 24 h | yes | Retention |
| Authentication clean-ups (reset and sign-up tokens, OAuth states, sessions, rotated tokens) | 1 to 60 min | yes | Delete what has expired; an email change's rows stay 7 days, for its "this wasn't me" link |
| Delete unverified sign-ups whose verification link expired | 60 min | yes | Deletes the account row; each one is audited as `users.user.purge` |
| Revoke identity provider tokens of ended sessions | 15 min | yes | Net for identity provider token revocation |
| Remove identity provider icons no provider names | 24 h | yes | Cleanup |
| Prune known devices unseen for 400 days | 24 h | yes | Retention, in batches |
| Delete API keys revoked or expired more than 30 days ago | 60 min | yes | Retention, in batches |
| Prune event log, outbox and job bookkeeping | 24 h | platform's own | Retention |
| Maintain the audit trail | 5 min | platform's own | Keeps the audit partitions a week ahead, seals checkpoints and applies the audit retention |

A job with a lock uses the platform's coordination lock. With the default `noop://` lock on one process it runs unless that process is already running it: the scheduler never runs a locked job twice side by side, whether the scheduled pass or one queued on demand. With several processes the default is `postgres-advisory://`, and a replica that does not get the lock skips that run and logs it at DEBUG. A replica also skips a run when another replica already completed that job in the same interval, so a locked job runs once per interval across replicas. A locked job first runs five minutes after the process starts (or one interval after, when its interval is shorter), not one whole interval later, so a daily job still runs on a host that restarts every night. A job without a lock runs on every scheduler process, so it is written to be safe to repeat.

The two platform jobs, the bookkeeping prune and the audit trail maintenance, run on every scheduler each interval. Each takes a lock of its own, which only keeps two runs from overlapping: a replica that finds it held skips that run, and the next replica to tick runs the job again.

Strava's hourly activity pull is the provider refresh fan-out above; its own scheduled jobs are the deletion of revoked data and the redispatch of the gear syncs and unlinks a rate limit deferred.

Each API process also resolves the `TRUSTED_PROXIES` hostnames again every minute. That is not a scheduled job: the addresses are kept in the memory of the process that serves the requests.

Startup, of the process that runs the scheduler, also queues a catch-up run of the thumbnail backfill request and the location, provider refresh and health sync jobs, and one run of the bookkeeping prune and of the calorie sweep, so a restart does not wait a full interval. The audit trail maintenance runs once as soon as the scheduler starts, then every 5 minutes. Startup itself requests the activity reprocess, merge, peaks, threshold detection, file compression, training efforts, heart-rate sources, pool lengths and best efforts, and purges expired OAuth states, password reset tokens and sign-up tokens, and unverified sign-ups whose link expired, each under the lock of its scheduled job.

## Module by module

Each section says what triggers the work, what happens locally and when distributed, and what is lost if it is dropped. "Distributed" here means `DEPLOYMENT_PROFILE=distributed`, which requires `JOBS_ENABLED=true`, Redis, S3 and a shared lock. A multi-worker local deployment sits between the two: the shared state moves to Redis but the other rules are the local ones unless you also enable durable jobs.

### Activity thumbnails

| | |
| --- | --- |
| Triggers | `activity.created` (render), `activity.deleted` (remove), `activity.sport_changed` (re-render the activity's thumbnail and its multisport activity's, in place), and a change of the tile server (re-render everything, when that option is on) |
| Local | The handler runs on the 2-thread network pool, after the request has returned. A map needs tiles, so a slow tile server delays only thumbnails and geocoding |
| Distributed | One durable job per subscriber on a worker, with retries. Thumbnails are written to the bucket |
| If dropped | The hourly net asks for a backfill pass, which renders activities that still have no thumbnail for up to 10 minutes, and the next hour's pass takes the rest; the end of a bulk import runs one too. The pass runs on the network pool, or on an enrichment worker when durable jobs are on, never on the scheduler. The daily sweep removes thumbnails whose activity is gone, and clears the reference of an activity whose thumbnail file is lost, so the next hourly pass renders it again (within a day, not within the hour). The tile-change re-render has no net: it is an admin command, so repeat the settings save. A lost re-render after a sport change has no net either: the previous thumbnail stays, correct apart from the colour of the line, until the next sport change or tile re-render |

### Training load

| | |
| --- | --- |
| Triggers | `activity.created` (settle the activity's effort), and `activity.updated` when `analysis_version` is among its changed fields, which a reprocess or a recompute from a better source writes (settle it again). Every change of what a load reads then recomputes the owner's stored daily loads: those two, `activity.updated` naming a column a load reads (type, start, timezone, timer time, distance, normalized power, average heart rate, perceived exertion, multisport parent, hidden from everyone), `activity.deleted`, `training_thresholds.entered_changed`, `training_thresholds.detected_changed`, `health_sleep.changed` (the nights give the resting heart rate), `health_data_sources.priority_changed` for sleep (another source's nights are used), `users.body_profile_changed` (the gender and birthdate) and `training_load.settings_changed`. Other updates are ignored |
| Local | The handler runs on the 2-thread subscriber pool, after the request has returned. It reads the activity's samples and stores the effort: the seconds held at each heart rate, the recorded time, the normalized grade-adjusted speed with the moving time it covers and, for an activity on foot, the grade-adjusted meters covered at each heart rate with the moving seconds they took. The threshold detection deduces the running threshold pace from those meters and seconds. A recompute replays the user's whole history into the stored load of each local day, in all and by activity type, which the daily series reads; the load of one activity is computed when read. Each change adds one to the user's requested version in the database, and a recompute stores the days of the version it read, so a change during a recompute is seen by the next. One recompute per user runs at a time, under a claim in the platform state: a handler that finds it held leaves the change to the holder, which recomputes again before it ends. Until the days are stored, the series answers the days from before the change with `updating: true` |
| Distributed | One durable job per subscriber on a worker, with retries. The claim in the shared state coalesces the jobs of a burst of changes, such as an import, that run on several workers at once |
| If dropped | The hourly effort net settles, for up to 10 minutes per pass and in id order, the activities with samples whose effort is missing, from an older version of the algorithm, or computed from samples that have since been replaced (every write of samples is stamped, and an effort keeps the stamp of the samples it read), so a lost job is filled within the hour or, when more wait than a pass settles, in the passes that follow, and at once when a bulk import ends. Until then the activity's load comes from its summary alone: the heart-rate method uses its average heart rate and the pace method its distance over time. Storing an effort publishes nothing, so a run whose effort is stored after the threshold detection ran counts towards the threshold pace from the next daily sweep. Every settle requests a recompute of the daily loads, and the hourly load net recomputes what is left pending, along with the daily loads computed more than a day ago |

After the v2027.1 upgrade, data migration 25 settles the effort of the activities stored before it, in bounded passes on the `enrichment` queue, with the API open. It does not close the API: an activity it has not reached has a load computed from its summary, which the walk then refines. The threshold detection of data migration 23 reads the efforts, so it waits for this walk, which requests it when it ends. The walk resumes where it stopped after a restart, and the hourly request is its net. The hourly effort net is bounded per pass: raising the algorithm version needs a data migration that walks the efforts again, as this one does.

The daily loads of a user created before v2027.1 start never computed, and their series is computed from the activities when read until the hourly load net, which takes such users first, stores them. The efforts this walk settles request recomputes, which the net drains in the passes that follow.

### Activity calories

| | |
| --- | --- |
| Triggers | `activity.created` (estimate the activity, then add up the multisport activity it is a leg of), `users.body_profile_changed`, which a change of the owner's birthdate or gender publishes (estimate every activity of the owner again), `health_weight.changed` (estimate again the activities whose weight the change moved: those from the changed day up to the next weight record, and every earlier one when no record is earlier), and `health_data_sources.priority_changed` for weight (another source's weights are used: estimate every activity of the owner again) |
| Local | The handler runs on the 2-thread subscriber pool, after the request has returned. Only an activity whose calories were not recorded is estimated: recorded calories never change. A user's activities are estimated a page at a time, each page committed on its own, and only the estimates that changed are written |
| Distributed | One durable job per subscriber on a worker, with retries |
| If dropped | The daily sweep estimates again every activity of every user whose calories were not recorded, and writes the estimates that changed, so a lost estimate, or one a lost profile or weight change left stale, is corrected within a day. Startup and the end of a bulk import also queue one sweep |

### Reverse geocoding

| | |
| --- | --- |
| Trigger | `activity.created` |
| Local | Runs on the network pool, throttled by the geocoding rate limit. A lookup that would wait more than a few seconds for its turn, or that the service refuses or fails, is left to the backfill |
| Distributed | Durable job with retries. A lookup books its turn under the rate limit instead of waiting for it, and a lookup that the service refuses or fails also runs again when the service allows, without using up a retry. The rate limit holds for every replica and worker together |
| If dropped | The hourly backfill, and one at the end of a bulk import, fills in activities that still have no location, at the pace of the rate limit for up to 10 minutes per pass |

### Retained files

| | |
| --- | --- |
| Trigger | `activity.deleted`, which names the file row the activity referenced |
| Local | The handler locks the file row, asks whether another activity still references it and, if none does, marks it `deleting`, deletes the blob and then the row, on the subscriber pool |
| Distributed | Durable job. A storage failure raises, so the runner retries; the retry finishes the removal |
| If dropped | The daily sweep reads the deletion records of the last 7 days (each names the file its activity referenced), and removes the files no activity references any more; it also finishes every `deleting` row. Its cost follows the deletions of that window, not the number of files kept. A sweep skipped for up to a week still finds them |

A recompute from a better source drops the old file from the activity and marks the file `deleting` in the same transaction when no other activity references it, and deletes its blob and row after the commit. A crash in between leaves a `deleting` row, which the sweep finishes. Retention does the same.

Retention follows the same path. The daily job, when files are not kept forever, reads the `attached` rows older than the retention (by `created_at`, through a partial index), locks them, clears the file of each activity that references them without touching its `version` or `updated_at`, and marks the files `deleting` in one short transaction per page of 500; the sweep then deletes the blobs and rows with no session open. The first run after a shorter retention is set deletes every file past it, so it can take long on object storage. An import with *Do not keep* stages no row, so there is nothing to release.

The compression of retained files after the upgrade is a walk of its own (data migration 24, subscriber `migrations.activity_file_compression`), requested at every start and every hour while it has work. It runs with the API open, because reads handle compressed and uncompressed files. It visits attached file rows whose key has no `.gz` in id order, writes the compressed copy at `files/<file id><ext>.gz`, repoints the row (a row v0.22 left under `processed/` moves to `files/` in the same step) and records the old key in the `activity_file_replaced_blobs` table in the same transaction, so a crash or a restart never forgets an old blob. A pass deletes the old blobs replaced at least an hour before, so a download or export that already looked up an old key still finds it. The old blobs of the last pass are deleted by the next hourly request, which then lists `processed/` and deletes the blobs no row names (copies v0.22 found a shared row for), and marks the migration executed once no file is left and no old blob is recorded. A file whose blob is missing is left as it is. The area holds both copies of about an hour of the walk's files at a time.

### Activity photos

| | |
| --- | --- |
| Trigger | `activity.deleted` |
| Local | The handler deletes the blobs on the subscriber pool |
| Distributed | Durable job |
| If dropped | A daily sweep lists the storage area and removes blobs whose activity no longer exists |

When an administrator switches on [storing activity photos as WebP](../features/server-settings.md#activity-photos), the photos already stored are converted.

| | |
| --- | --- |
| Trigger | `server_settings.activity_photos_webp_enabled`, and then `activity_media.webp_conversion_requested` for each pass |
| Local | Each pass runs on the `enrichment-subscriber` pool and requests the next one while photos are left |
| Distributed | Durable job on the `enrichment` queue, which continues while photos are left |
| If dropped | The hourly net requests a pass. It also requests the passes that delete the old files, each at least an hour after its photo was converted, and those that convert photos a profile import restored |

A photo the storage refuses to read or whose file is missing is logged, left as it is and tried again at the next request. A storage out of reach stops the pass.

### Notifications

| | |
| --- | --- |
| Triggers | `activity.created`, follower requested, accepted and removed, likes and comments created (coalesced: none is added while an unread one of the same type from the same person about the same activity exists, and one whose like or comment is gone is skipped) |
| Local | Created on the subscriber pool. A hint then goes to the browser in the same process |
| Distributed | Durable job. The hint travels over the Redis channel to whichever replica holds your socket |
| If dropped | The notification is not created and not recreated. The creation is idempotent, so a redelivered event does not duplicate it |

### Emails: sign-up and password reset

| | |
| --- | --- |
| Triggers | A sign-up verification, an invitation to choose a password for an account an administrator created, an approval request to administrators, an approved notice, a password reset request, an email-change confirmation, a notice to the previous address after an email change |
| Local | The email is sent from the subscriber pool. A failed send is logged and not retried |
| Distributed | Durable job. A failed send is retried with backoff, which is why [email retries](advanced-setup.md#supported-environment-variables) need `JOBS_ENABLED=true` |
| If dropped | Nothing repairs it. A lost reset email is recovered by requesting another, a lost verification email by signing up again or an administrator, a lost email-change confirmation by resending it from Settings. The user and token rows stay the source of truth. A password reset request answers the same for every address and only stages the event; the subscriber decides (account state, the five-minute cooldown, the audit row), so a dropped event leaves no cooldown or audit row behind |

### Activity uploads, provider refreshes and bulk imports

These are commands. Their state lives on an ingestion job row, which the client polls.

| | |
| --- | --- |
| Local | After the job row is committed, the work runs on a 2-worker pool that holds up to 100 jobs. A full pool refuses the request with `503` before a job row exists |
| Distributed | The job row and the outbox event commit together and a worker runs the job. A bulk import runs in bounded passes (a time and file budget) and continues itself as the same job, so large imports interleave with other work. A date-range provider refresh is fetched in parts of at most 30 days (fewer when its provider declares a smaller window) and also ends a pass at its time budget and continues as the same job. Local, a pass the full pool cannot queue waits for the next five-minute redispatch, which queues it again from its saved position. A crash resumes from the saved position |
| Fan-out | Every hour one refresh job is queued per user who linked Strava or Garmin Connect. A user whose previous refresh of the last 24 hours is still running is skipped; a running date-range sync does not count. A user has one open date-range sync per provider, and a second request is refused with `409` |
| Rate limit | A provider rate limit defers a refresh instead of failing it: the job is `queued` with `retry_after` and the five-minute redispatch queues it again from its saved position. After 12 deferrals in a row without finishing a part, the next limit fails it with `too_many_requests` |
| After a restart | Local with one web worker: at startup every open upload and bulk import is submitted to the pool again (a bulk import continues after its saved position), and a folder import that was still being packed is failed. Hourly provider refreshes are failed instead, and the fan-out queued at startup queues them again right away. A date-range provider refresh is resumed from the chunk its saved position names |
| If dropped | A job that stops progressing is failed by the hourly reaper (after 24 hours without progress). A dead-lettered job is closed as failed. The user uploads or starts the import again. Re-running is safe: duplicate detection skips what was already imported |

### Garmin Connect

| | |
| --- | --- |
| Linking | The login, or the exchange of a personal API key, runs in the background on a pool of 4. The attempt's status (`queued`, `running`, `succeeded` or `failed`, with `mfa_required` while the login waits for a code) lives in the shared state, so any replica can answer the status poll. The MFA code is passed through the same shared state. A second attempt while one runs is refused with `409` |
| Gear and activity file syncs | Local: a 2-worker pool holding up to 50. Distributed: a durable job. Only one sync of a kind per user at a time (`409` otherwise). An activity file sync downloads one activity's original file again and hands it to ingestion. Both fail on a rate limit. A key-linked account has no gear sync (`409`) |
| After a link | A successful link queues a [health sync](#health-syncs) of the last 90 days. A date-range health sync still pending from before the link is failed first |
| If dropped | A failed sync is marked failed so another can be queued. A dead-lettered sync is closed the same way |

### Health syncs

One set of jobs syncs health data from every provider that has it, today Garmin Connect.

| | |
| --- | --- |
| Syncs | Local: a 2-worker pool holding up to 50. Distributed: a durable job. A user has one range sync and one scheduled pull per provider at a time (`409` otherwise), and neither blocks the other. A range is fetched in parts, 28 days at a time for Garmin Connect. A rate limit defers it instead of failing it: the job stays `queued` and the five-minute redispatch queues it again from its saved position, failing it after 12 deferrals without progress. A pass ends at its time budget and the same job continues: on a durable worker as a continuation, local at the back of the pool, or, when the pool is full, from the next five-minute redispatch. A pass that waited in a queue longer than 30 minutes starts the range again from its first day. Local, a restart loses a running range sync and the user starts it again (with several web workers its claim stays up to 30 minutes). The scheduled pull fails on a rate limit |
| Recurring | Every 4 hours, one pull of the last days per linked user and provider, 3 days for Garmin Connect, under a lock, so replicas do not repeat it. Every 5 minutes, a pass queues again the range syncs whose rate limit cleared, and those a full local pool handed over, under a lock |
| If dropped | A failed sync is marked failed so another can be queued. A dead-lettered sync is closed the same way. The next pull covers the last days again |

### Strava

| | |
| --- | --- |
| Linking | The exchange of the authorization code runs in the background on a pool of 4. The attempt's status lives in the shared state, so any replica can answer the status poll. A second attempt while one runs is refused with `409` |
| Gear sync and unlink | Local: a 2-worker pool holding up to 50. Distributed: a durable job. Only one sync of a kind per user at a time (`409` otherwise). A rate limit defers the sync instead of failing it: the job stays `queued` with `retry_after`, and the 5-minute redispatch queues it again once the limit clears, failing it after 12 deferrals in a row. Without `JOBS_ENABLED` and with the in-memory state, a restart loses a running or waiting sync and the user starts it again |
| Recurring | Every 5 minutes, a pass queues again the gear syncs and unlinks whose rate limit cleared, under a lock. Every hour, the deletion of the data of users who revoked access |
| If dropped | A failed sync is marked failed so another can be queued. A dead-lettered sync is closed the same way |

### Profile import and export

These are commands with a state record the client polls (an import's state lives 4 hours, an export's 2 hours).

| | |
| --- | --- |
| Local | Run on a dedicated pool of 1 worker holding 3 jobs, apart from the subscriber pool, because an archive can take minutes. A full pool refuses the request with `503` before the archive is staged |
| Distributed | Durable job. The staged archive is in the bucket, so any worker can take it |
| If dropped | A job the pool could not take is closed as failed and its archive removed. Unused staged archives are swept every 6 hours. The user starts again |

### Account deletion

This is a command with a state record that an administrator polls (the state lives 2 hours).

| | |
| --- | --- |
| Local | Runs on a dedicated pool of 1 worker holding 5 deletions, in one pass to the end. A full pool refuses the request with `503` |
| Distributed | Durable job. It runs in bounded passes (a third of the job lease, at least 30 seconds) and continues itself as the same job until the activities are gone, then the retained activity files and their rows, then erases the photo and the user. Between passes the deletion stays `running` and a reactivation still cancels it |
| If dropped | A dead-lettered deletion is closed as failed. The hourly sweep queues a stalled one again, up to 5 times, then an administrator deletes the account again |

### Server settings

A change to the tile server publishes `server_settings.tile_settings_changed` in the same transaction as the save, and the thumbnail module reacts. The settings are cached for a few seconds in each process, and the content security policy for a new tile domain reaches the other replicas within about 30 seconds.

### Followers and activities

These modules publish events and subscribe to none. `activity.created`, `activity.deleted` and the follower events are consumed by the modules above, the thumbnail module consumes `activity.sport_changed`, which an edit that changes an activity's type publishes, the threshold detection consumes that event, `activity.hidden_changed`, which an edit that hides an activity from everyone or shows it again publishes, and `activity.threshold_use_changed`, which an edit that leaves an activity out of the detected thresholds or counts it again publishes, the calories module consumes `activity.updated` to estimate again after a change of start, active time or type, and the training load module consumes it when an update applies a new analysis of the samples or changes a column a load reads, and `activity.deleted` to recompute the owner's daily loads. An edit that changes whether an activity was a race publishes `activity.race_changed`, and so does an activity that loses its answer as it becomes a leg.

### Realtime hints

Delivered best effort over the WebSocket, and over a Redis channel when several processes run. See [Realtime updates](../integrate/realtime.md).

A revoked session (sign-out, revocation, password change or reset, a deactivated or deleted account, a detected refresh-token reuse) publishes `auth.sessions_revoked` when its transaction commits. A bus handler in the websocket module turns it into a control message on the realtime channel, and every API replica closes the sockets of that session with close code `4401`. Nothing repairs a lost close: the socket ends with its 15-minute connection lifetime.

## Subscriber catalog

Every durable job is one subscriber reacting to one event. The **subscriber id** is what you see in `jasil_processing_jobs.subscriber_id` and `jasil_event_log.handler_name`, and it is stable across refactors, so you can filter on it. See [Troubleshooting](troubleshooting.md#inspect-background-jobs-durable-jobs-only) for the queries, and [Events and subscribers](../developer-guide/events-and-subscribers.md#register-it) for how an id is chosen.

"Runs without durable jobs" says where the handler runs when `JOBS_ENABLED=false`. A **bus** handler is queued on one of the two 2-thread [subscriber pools](#subscriber-pools) and a failure is dropped. A **command pool** is a bounded pool that the request submits to directly, described in the module's section above. The gear deletion and bulk edit pools run one job at a time and hold 5. The reprocess, merge, activity peaks, threshold detection, file compression, track overview, thumbnail colour, training effort, heart-rate source, pool length and best effort pools, which the startup and hourly requests submit to, run one pass at a time and hold 2.

Every job is on the `default` queue except two kinds. `activity_ingestion.bulk_import`, `activity_ingestion.bulk_import_undo`, `users.profile_export_requested`, `users.profile_import_requested`, `gears.deletion_requested` and `users.deletion_requested` are on `background`: a user asked for them and they can take minutes. `activity_thumbnail.generate`, `activity_thumbnail.settings_changed`, `activity_thumbnail.backfill`, `activity_thumbnail.sport_changed`, `activity_thumbnail.catch_up_bulk_import`, `activity_geocoding.reverse_geocode`, `activity_geocoding.catch_up_bulk_import`, `activity_calories.catch_up_bulk_import`, `training_load.catch_up_bulk_import`, `training_threshold_detection.catch_up_efforts`, `migrations.activity_reprocess`, `migrations.activity_peaks`, `migrations.threshold_detection`, `migrations.activity_file_compression`, `migrations.track_overviews`, `migrations.thumbnail_colors`, `migrations.training_efforts`, `migrations.activity_heart_rate_sources`, `migrations.activity_media_sizes`, `migrations.activity_workout_types`, `migrations.activity_lengths`, `migrations.activity_best_efforts` and `activity_media.webp_conversion` are on `enrichment`: nobody waits on them, the thumbnail and geocoding ones call outside servers at their pace, the catch-ups repair what a bulk import may have lost, and the reprocess and merge after the v0.22 upgrade, the backfills of the heatmap tracks a v0.22 beta left out, of the track overviews v0.22 left out and of the peaks of the samples stored before v2027.1, the detection of the training thresholds from them, the compression of the retained activity files stored before v2027.1, the recolouring of the thumbnails stored before v2027.1 and the training efforts, heart-rate sources, workout types and best efforts of the activities stored before it walk every activity and every user in bounded passes, as the conversion of the activity photos to WebP and the reading of their sizes walk every photo. See [Separate workers for background work](scaling-and-background-jobs.md#separate-workers-for-background-work).

| Subscriber id | Event | Runs without durable jobs | Repaired by | On dead-letter |
| ------------- | ----- | ------------------------- | ----------- | -------------- |
| `activity_thumbnail.generate` | `activity.created` | Bus | [Hourly thumbnail backfill request](#scheduled-jobs) | Net fills the gap |
| `activity_thumbnail.cleanup` | `activity.deleted` | Bus | Daily orphan sweep | Net fills the gap |
| `activity_thumbnail.settings_changed` | `server_settings.tile_settings_changed` | Bus | Nothing: repeat the settings save | Nothing |
| `activity_thumbnail.backfill` | `activity_thumbnail.backfill_requested` | Bus | Nothing: the scheduler requests a new pass every hour | Nothing |
| `activity_thumbnail.sport_changed` | `activity.sport_changed` | Bus | Nothing: the previous thumbnail stays | Nothing |
| `training_load.settle_effort_created` | `activity.created` | Bus | Hourly training effort net | Net fills the gap |
| `training_load.settle_effort_updated` | `activity.updated` | Bus | Hourly training effort net | Net fills the gap |
| `training_load.recompute_activity_deleted` | `activity.deleted` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_entered_thresholds_changed` | `training_thresholds.entered_changed` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_detected_thresholds_changed` | `training_thresholds.detected_changed` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_sleep_changed` | `health_sleep.changed` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_sleep_priority_changed` | `health_data_sources.priority_changed` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_body_profile_changed` | `users.body_profile_changed` | Bus | Hourly training load net | Net fills the gap |
| `training_load.recompute_settings_changed` | `training_load.settings_changed` | Bus | Hourly training load net | Net fills the gap |
| `activity_geocoding.reverse_geocode` | `activity.created` | Bus | Hourly location backfill | Net fills the gap |
| `activity_file_storage.cleanup` | `activity.deleted` | Bus | Daily orphan sweep | Net fills the gap |
| `activity_media.cleanup` | `activity.deleted` | Bus | Daily orphan sweep | Net fills the gap |
| `activity_media.webp_enabled` | `server_settings.activity_photos_webp_enabled` | Bus | Hourly photo conversion | Net fills the gap |
| `activity_media.webp_conversion` | `activity_media.webp_conversion_requested` | Bus | Hourly photo conversion | Net fills the gap |
| `activity.notify_created` | `activity.created` | Bus | Nothing, by design | Nothing |
| `activity_best_efforts.notify_personal_record` | `activity.created` | Bus | Nothing, by design | Nothing |
| `followers.notify_requested` | `follower.requested` | Bus | Nothing, by design | Nothing |
| `followers.notify_accepted` | `follower.accepted` | Bus | Nothing, by design | Nothing |
| `followers.clear_request_notification` | `follower.request_removed` | Bus | Nothing, by design | Nothing |
| `activity_social.notify_like_created` | `activity_like.created` | Bus | Nothing, by design | Nothing |
| `activity_social.notify_comment_created` | `activity_comment.created` | Bus | Nothing, by design | Nothing |
| `auth.send_sign_up_verification_email` | `auth.sign_up_verification_requested` | Bus | The user signs up again, or an administrator helps | Nothing |
| `auth.send_admin_invitation_email` | `auth.admin_invitation_requested` | Bus | The administrator sets a password for the account | Nothing |
| `auth.send_email_change_verification_email` | `auth.email_change_verification_requested` | Bus | The user resends the confirmation from Settings, or an administrator helps | Nothing |
| `auth.send_email_change_requested_email` | `auth.email_change_requested` | Bus | Nothing: the notice is a courtesy, and the change stays unconfirmed | Nothing |
| `auth.send_email_changed_email` | `auth.email_changed` | Bus | Nothing: the notice is a courtesy | Nothing |
| `auth.send_email_change_address_taken_email` | `auth.email_change_address_taken` | Bus | Nothing: the notice is a courtesy | Nothing |
| `auth.send_sign_up_approval_request_email` | `auth.sign_up_approval_requested` | Bus | Administrators also see the pending user | Nothing |
| `auth.notify_admin_sign_up_approval` | `auth.sign_up_approval_requested` | Bus | Administrators also see the pending user | Nothing |
| `auth.send_sign_up_approved_email` | `auth.sign_up_approved` | Bus | Nothing: the email is a courtesy | Nothing |
| `auth.send_sign_up_existing_account_email` | `auth.sign_up_existing_account` | Bus | Nothing: the email is a courtesy | Nothing |
| `auth.send_password_reset_email` | `auth.password_reset_requested` | Bus | The user requests another reset | Nothing |
| `auth.revoke_idp_session_tokens` | `auth.sessions_revoked` | Bus | The 15-minute revocation sweep | Net fills the gap |
| `auth.refresh_idp_tokens` | `auth.idp_token_refresh_requested` | Bus | Every session refresh queues it again | Nothing |
| `websocket.close_sockets` | `auth.sessions_revoked` | Bus | Nothing: a socket ends at its 15-minute lifetime | Nothing |
| `auth.notify_idp_linked` | `auth.idp_linked` | Bus | Nothing, by design | Nothing |
| `auth.notify_account_security_changed` | `auth.account_security_changed` | Bus | Nothing, by design | Nothing |
| `auth.send_account_security_changed_email` | `auth.account_security_changed` | Bus | Nothing: the change is stored and audited | Nothing |
| `auth.send_idp_linked_email` | `auth.idp_linked` | Bus | Nothing: the change is stored and audited | Nothing |
| `auth.notify_password_reset_completed` | `auth.password_reset_completed` | Bus | Nothing, by design | Nothing |
| `auth.send_password_reset_completed_email` | `auth.password_reset_completed` | Bus | Nothing: the reset is stored and audited | Nothing |
| `auth.notify_account_locked` | `auth.account_locked` | Bus | Nothing, by design | Nothing |
| `auth.send_account_locked_email` | `auth.account_locked` | Bus | Nothing: the lock is audited | Nothing |
| `auth.notify_mfa_locked` | `auth.mfa_locked` | Bus | Nothing, by design | Nothing |
| `auth.send_mfa_locked_email` | `auth.mfa_locked` | Bus | Nothing: the lock is audited | Nothing |
| `auth.notify_step_up_session_ended` | `auth.step_up_session_ended` | Bus | Nothing, by design | Nothing |
| `auth.send_step_up_session_ended_email` | `auth.step_up_session_ended` | Bus | Nothing: the session end is audited | Nothing |
| `auth.notify_step_up_locked` | `auth.step_up_locked` | Bus | Nothing, by design | Nothing |
| `auth.send_step_up_locked_email` | `auth.step_up_locked` | Bus | Nothing: the lock is audited | Nothing |
| `auth.notify_new_device_sign_in` | `auth.new_device_sign_in` | Bus | Nothing, by design | Nothing |
| `auth.send_new_device_sign_in_email` | `auth.new_device_sign_in` | Bus | Nothing: the sign-in is audited | Nothing |
| `auth.notify_backup_code_used` | `auth.backup_code_used` | Bus | Nothing, by design | Nothing |
| `auth.send_backup_code_used_email` | `auth.backup_code_used` | Bus | Nothing: the use is audited | Nothing |
| `auth.notify_refresh_reuse` | `auth.refresh_reuse_detected` | Bus | Nothing, by design | Nothing |
| `auth.send_refresh_reuse_email` | `auth.refresh_reuse_detected` | Bus | Nothing: the reuse is audited | Nothing |
| `users.notify_admin_user_promoted` | `users.admin_promoted` | Bus | Nothing, by design | Nothing |
| `users.send_admin_promoted_email` | `users.admin_promoted` | Bus | Nothing: the promotion is stored and audited | Nothing |
| `users.profile_import_requested` | `users.profile_import_requested` | Bus, then the profile transfer pool | The user starts again | Import state closed as failed |
| `users.profile_export_requested` | `users.profile_export_requested` | Bus, then the profile transfer pool | The user starts again | Export state closed as failed |
| `activity_ingestion.uploaded_file` | `activity.file_uploaded` | Ingestion command pool | The user uploads again | Job marked failed |
| `activity_ingestion.refresh_requested` | `activity.refresh_requested` | Ingestion command pool | The hourly refresh fan-out, or the user. A date-range sync continues itself in bounded passes and resumes from its saved position; the stale-job reaper closes one that stops progressing | Job marked failed |
| `activity_ingestion.bulk_import` | `activity.bulk_import_continue` | Ingestion command pool | Continues itself in bounded passes and resumes from its saved position. The stale-job reaper closes one that stops progressing | Job marked failed |
| `activity_ingestion.bulk_import_undo` | `activity.bulk_import_undo_requested` | Ingestion command pool | The user undoes the import again | Undo state marked failed |
| `activity_ingestion.notify_range_refresh_finished` | `activity.range_refresh_finished` | Bus | Nothing, by design | Nothing |
| `activity_ingestion.notify_bulk_import_finished` | `activity.bulk_import_finished` | Bus | Nothing, by design | Nothing |
| `garmin.sync_requested` | `garmin.sync_requested` | Garmin sync pool | The user | Sync state marked failed |
| `health.sync_requested` | `health.sync_requested` | Health sync pool | The 4-hourly pull, the 5-minute redispatch of a sync waiting for a rate limit, a new link, or the user | Sync state marked failed |
| `strava.sync_requested` | `strava.sync_requested` | Strava sync pool | The 5-minute redispatch of a gear sync or unlink waiting for a rate limit, or the user | Sync state marked failed |
| `gears.deletion_requested` | `gears.deletion_requested` | Gear deletion pool | The user deletes the gear again | Deletion state marked failed |
| `activities.visibility_edit_requested` | `activities.visibility_edit_requested` | Bulk edit pool | The user edits again | Edit state marked failed |
| `users.deletion_requested` | `users.deletion_requested` | Account deletion pool | The hourly stalled-deletion sweep | Deletion state marked failed |
| `activity_calories.settle_created` | `activity.created` | Bus | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `activity_calories.settle_updated` | `activity.updated` | Bus | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `activity_calories.settle_body_profile_changed` | `users.body_profile_changed` | Bus | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `activity_calories.settle_weight_changed` | `health_weight.changed` | Bus | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `activity_calories.settle_weight_priority_changed` | `health_data_sources.priority_changed` | Bus | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_created` | `activity.created` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_sport_changed` | `activity.sport_changed` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_hidden_changed` | `activity.hidden_changed` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_threshold_use_changed` | `activity.threshold_use_changed` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_entered_changed` | `training_thresholds.entered_changed` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `training_threshold_detection.settle_body_profile_changed` | `users.body_profile_changed` | Bus | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_reprocess` | `migrations.activity_reprocess_requested` | Reprocess pool | [Hourly reprocess request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_peaks` | `migrations.activity_peaks_requested` | Activity peaks pool | [Hourly activity peaks request](#scheduled-jobs) | Net fills the gap |
| `migrations.threshold_detection` | `migrations.threshold_detection_requested` | Threshold detection pool | [Hourly threshold detection request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_file_compression` | `migrations.activity_file_compression_requested` | File compression pool | [Hourly file compression request](#scheduled-jobs) | Net fills the gap |
| `migrations.track_overviews` | `migrations.track_overviews_requested` | Track overview pool | [Hourly track overviews request](#scheduled-jobs) | Net fills the gap |
| `migrations.thumbnail_colors` | `migrations.thumbnail_colors_requested` | Thumbnail colour pool | [Hourly thumbnail colours request](#scheduled-jobs) | Net fills the gap |
| `migrations.training_efforts` | `migrations.training_efforts_requested` | Training effort pool | [Hourly training efforts request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_heart_rate_sources` | `migrations.activity_heart_rate_sources_requested` | Heart-rate source pool | [Hourly heart-rate sources request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_media_sizes` | `migrations.activity_media_sizes_requested` | Activity media size pool | [Hourly activity media sizes request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_workout_types` | `migrations.activity_workout_types_requested` | Workout type pool | [Hourly workout types request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_lengths` | `migrations.activity_lengths_requested` | Pool length pool | [Hourly pool lengths request](#scheduled-jobs) | Net fills the gap |
| `migrations.activity_best_efforts` | `migrations.activity_best_efforts_requested` | Best effort pool | [Hourly best efforts request](#scheduled-jobs) | Net fills the gap |

Three things follow from the table:

- A handler that **has a repair job** is derived work. Losing one costs time, not data.
- A handler that **repairs nothing** is either a command the user can repeat or a transient signal such as a notification. Each of these says why in its module's `subscriber_registry.py`, and a test fails if a durable subscriber declares neither a repair job nor a reason.
- The ingestion, provider sync, gear deletion, bulk edit, account deletion and reprocess commands have **no bus subscriber**. Without durable jobs the service hands them to its own bounded pool instead, which is why a full pool answers the request with `503`.

The realtime hint to the browser is not a job. It is delivered over the WebSocket and, with several processes, over a Redis channel; see [Realtime updates](../integrate/realtime.md#local-and-distributed-deployments).

## Reading the table in practice

| You run | Expect |
| ------- | ------ |
| One container, defaults | Derived work follows within seconds. A restart can drop queued thumbnails and locations, and the hourly jobs fill them in. Commands that were queued are lost on restart, and their users retry |
| A few web workers, local | Same, with shared state in Redis so limits and live updates work across workers |
| Durable jobs on one host | Retries, a dead-letter list you can inspect and no loss of an event between save and publish. A worker restart costs a delay, not the work |
| Distributed | The above on several hosts, with locks so each scheduled job runs once and a bucket so any replica can serve any file |

If something did not appear, look in this order: the logs for the module's warning, the [job tables](troubleshooting.md#inspect-background-jobs-durable-jobs-only) on the durable path, and then wait for the next run of the module's scheduled net.
| `activity_thumbnail.catch_up_bulk_import` | `activity.bulk_import_finished` | Bus | [Hourly thumbnail backfill request](#scheduled-jobs) | Net fills the gap |
| `activity_geocoding.catch_up_bulk_import` | `activity.bulk_import_finished` | Bus | Hourly location backfill | Net fills the gap |
| `activity_calories.catch_up_bulk_import` | `activity.bulk_import_finished` | Bus, then the scheduler | [Daily calorie sweep](#scheduled-jobs) | Net fills the gap |
| `training_load.catch_up_bulk_import` | `activity.bulk_import_finished` | Bus, then the scheduler | Hourly training effort and load nets | Net fills the gap |
| `training_threshold_detection.catch_up_efforts` | `training_load.efforts_caught_up` | Bus, then the scheduler | [Daily threshold detection sweep](#scheduled-jobs) | Net fills the gap |
