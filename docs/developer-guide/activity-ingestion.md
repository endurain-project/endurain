# Activity ingestion

This page describes how a file or a provider sync becomes stored activities. The code lives in `backend/app/modules/activities/`:

- `activity_ingestion/` orchestrates the entry points and the shared pipeline.
- `activity_file_import/` turns a file into activities (`.gpx`, `.tcx`, `.fit`): a decoder per format reads the file into a `Recording` (sessions with sample columns, laps and the device summary, no math), and one shared `assembly` builds an activity from each session, using the device's own totals and computing what the file leaves out. The pipeline decompresses a `.gz` before parsing.
- `activity/` is the activities core. It never imports a parser or a provider.

Activities imported before file rows existed have no `file_id`; their file is still read and deleted by activity id (`processed/{activity id}`) until the reprocess walk (migration row 15) adopts it into a row. The walk adopts a file under the key it has, after trying to regroup the legs of its file and before it writes the recomputed values, in one transaction under the owner's matching lock: the row (the user's live row of the same bytes when there is one, in which case the activity's own blob is deleted after the commit), the activity's `file_id`, and the precedence of its file source from the file's format. An activity the walk did not rewrite has its old `activities_streams` converted to `activity_samples`, and its start point set from them, in a transaction of its own. The walk adopts no file for a leg; its parent keeps it. A leg with a file row of its own (a stored activity a regroup in place kept as a leg) is reprocessed from that file as one session, and its parent's reprocess, which re-derives the parent and every other leg from the parent's file, leaves it out. The walk's write holds only while the activity is below `ANALYSIS_VERSION` and references the file it read, so a recompute from a better source that commits meanwhile, which stamps the current version, is never overwritten. The walk is requested at every start and hourly while any activity is below `ANALYSIS_VERSION` (a profile restore stores activities at 0), not only while row 15 is pending; row 15 is marked executed the first time it finds none left. Without durable jobs it runs in passes of `durable_pass_seconds()` on a pool of its own, each queuing the next until the pool shuts down; a deadlock, a serialization failure, a lock or statement timeout or an unavailable dependency stops the pass with the activity unstamped (durable: the job is deferred; pool: the hourly request resumes it). With durable jobs one request's job walks at a time: it holds the walk in the platform state (`migrations.walk.hold_chain`), renews it at each pass and gives it up when the walk ends, and the job of any other request ends at once; a job that stopped loses the walk an hour after its latest pass began, to a later hourly request's job. The merge walk is held the same way. A busy dependency, a parse whose process crashed or could not start, or a storage refusal that stops the same activity five times settles it as failed, keeping its values, so one file storage refuses does not hold back the walk; unreachable storage, database or platform state stops the pass and is never counted against an activity. Both walks run their passes, requests and job chain through `migrations.walk`.

Two recordings of one effort stored before v0.22 matched recordings at ingestion stay two activities, a device file and a GPX upload of one run or a duplicate stored hidden, until the merge walk (migration row 16, `migrations/activity_merge.py`) merges them. It runs once row 15 is executed, as it matches on the starts, ends and sports the reprocess recomputes, and is requested at every start and hourly while row 16 is pending; it walks the users who own activities in id order, keeps its position in the platform state, and runs like the reprocess walk (durable passes on `enrichment`, or a pool of its own; a busy or unreachable dependency stops the pass with the user unfinished). For each user `activity_ingestion.merge_service` pairs top-level activities that are the same effort (the 80% rule and a compatible sport, as above), both multisport or both not. The kept one is the better record: the highest source precedence, then one that is not hidden, then the earliest stored. It keeps its name and recording, and takes the other's sources (not an unknown one), its `description`, `private_notes` and `gear_id` where it has none, the stricter privacy of the two (`privacy_service.most_private`; hidden when either is, except one hidden only as a v0.21 duplicate: stored after the other at the same start), and its media. A pair whose activities both hold different values of one of those three fields stays apart and is logged. The media blobs are copied under the kept activity's key before the transaction, which, under the owner's matching lock, re-points the media rows, moves the sources, writes the kept activity and deletes the other with its tombstone; a photo whose bytes the kept activity already has stays with the deleted activity, and a pair whose media cannot be re-keyed stays apart and is logged. The kept activity publishes `activity.updated` when a field changed, a change of who can see it gets a `VISIBILITY_UPDATE` audit row, and the deleted one publishes `activity.deleted`, whose handlers remove its blobs; a copy a failed transaction left is removed by the orphaned-photo sweep. Row 16 is marked executed when no user is left.

Three import-linter contracts enforce that split: `activities-provider-agnostic` (the activities module imports no provider), `activities-parsing-boundary` (the core imports no parser) and `ingestion-pipeline-format-agnostic` (the pipeline imports no parser directly).

## One pipeline, three entry points

Upload, the Garmin Connect sync and bulk import differ only in how the file arrives and what happens on failure. They all call the same file pipeline. The Strava sync has no file: it builds the parsed activity from the API response and enters at the store step (`store_parsed_activity`).

```mermaid
flowchart LR
    U[Upload] --> V
    P[Provider sync] --> V
    B[Bulk import batch] --> V
    V[Validate and decompress] --> PA[Parse]
    PA --> E[Enrich]
    E --> R{Source rule}
    R -- skip --> X[Not imported]
    R -- import --> RET[Retain source file]
    RET --> S[Match the source and store]
```

On failure the entry points differ: an upload cleans up and re-raises, a Garmin Connect sync logs a file the pipeline refuses and moves on (a database or storage outage is raised, so the refresh job retries the window), and a bulk import counts the file as failed and keeps its bytes (an outage is raised, so the batch resumes from its cursor).

On the local profile with one web worker the in-process pool is the only place a job runs, so startup submits every open upload and bulk import again (`resume_orphaned_local_jobs`). Re-running is safe because uploads and bulk-import members are deduplicated by content and a bulk import resumes after its cursor. A job with no staged blob, such as a folder import that was still being packed, is failed.

## What happens to a parsed activity

Decoding and assembly are pure functions. They return a canonical `ParsedFile` and know nothing about the database, privacy settings, gear or providers. `pipeline_service.parse_file` runs them in a child process (`core.process_isolation`, started from a fork server that `module_registry.configure_application` preloads with the parsers), because Python cannot stop a thread: a parse that spends more than `_PARSE_CPU_SECONDS` (300) of CPU time is ended by the kernel (an `RLIMIT_CPU` limit), one that allocates past `_PARSE_MEMORY_LIMIT_BYTES` (1.5 GiB, an `RLIMIT_DATA` limit) gets a `MemoryError`, and both refuse the file as `InvalidInputError`, since a retry would spend the same again. A parser process that crashed, could not start, sent a result that cannot be read, or was still running after `_PARSE_TIMEOUT_SECONDS` (600, twice the CPU time, which only a host busy with other work reaches) is a `ServiceUnavailableError`, retried like any server fault; the reprocess walk counts it against the activity like a busy dependency instead of refusing the file. The parse holds no GIL in the parent, so it no longer slows the requests of the process that waits for it. The pipeline then applies these steps to each activity in the file:

1. **Enrich:** re-attach the owner's privacy defaults, gear and provider ids (`enrichment_service`).
2. **Source rules (bulk imports only):** the source's `should_import` hook decides whether to keep an activity, for example to skip duplicate listings in a Strava export. Then `apply_metadata` applies the manifest's name, description and gear.
3. **Match the source and the effort:** `ingest` (and `ingest_group` for a multisport file) identifies the recording by one source, in this order of precedence, then looks for an activity of the owner's that it is a recording of.

    | Source of the activity | Stored as | Identity |
    | --- | --- | --- |
    | Strava activity id | `strava` source | The id |
    | Garmin activity id | `garmin` source | The id and the recording's start (a multi-activity `.fit` shares one Garmin id); the id alone for a multisport parent |
    | File content | `file` source | The file's SHA-256 and the recording's start; the hash alone for a multisport parent |
    | None of these | `unknown` source | None: it matches no other source |

    The activity's `activity_sources` rows hold these identities, in the `activity` module next to the activity row. A start is kept in whole seconds, and a Strava activity has none. A file source copies the file's hash and does not reference `activity_files`: the retained file is deleted with its last activity, and the source must outlive it. The provider's id is kept as text in `external_id`, and the API's `strava_activity_id` and `garminconnect_activity_id` read it back as integers. Two unique indexes, one on `(user_id, kind, external_id, session_start)` and one on `(user_id, file_sha256, session_start)`, settle concurrent imports of the same activity. The loser rolls back and returns the winner. `precedence` records how far the source's data is trusted (a device file 2, a TCX or GPX file 1, the Strava API 0).

    `channel` records how the source reached the activity, which `kind` does not say: `upload`, `bulk_import`, `strava_sync` or `garmin_sync` (`SOURCE_CHANNELS`). The entry point names it in `ImportSource.kind`, and `_identity` copies it onto the source. A source attached to an existing activity carries its own channel. A file read again (`reprocess`), a restore from an archive that does not record it and a legacy file adopted by the reprocess walk have none: `channel` is null when it is not known.

    `ImportSource.linked_sources` holds identities the importer knows the recording also has, which do not identify it: the Strava export lists each file under a Strava activity id, and `metadata_for` hands it over as `strava_activity_id` (text, digits only), which the pipeline turns into a `strava` source (precedence 0, channel `bulk_import`, no start). `ingest` and `ingest_group` stage each of them with `add_source_if_absent` on the top-level activity the recording ends in, whatever the outcome: the new activity, the existing one it matched by its source or its effort, the activity a better source recomputes, or a multisport group's parent. An identity the user already holds is left where it is (`ON CONFLICT DO NOTHING`), and a recording that ended in several stored activities (the legs stored on their own before groups existed) has no one activity to name, so nothing is staged. A source that was added moves `updated_at` and not `version`. The file source keeps such an activity from being live Strava data.

    A Garmin source carries the id only and a file source the hash only, so every row has exactly one identity, except an `unknown` source, which has none. Every activity has at least one source: one nothing identifies (an import with nothing to identify it, a restore of an archived activity with no id and no file, an activity stored before sources existed with neither, which revision 19 gives one) holds one `unknown` source, precedence 2 (`crud.create_activity` stores it for every activity created without a source, and a partial unique index on `activity_id` keeps one per activity). A file that later identifies it (a restored or adopted file) replaces it; a recording of its effort attached to it does not. The activity's `strava_activity_id` and `garminconnect_activity_id` are read from its sources; the columns of the same names are written and never read, and `dedup_key` is no longer written or read. A leg of a multisport activity keeps the source of its own session, as its key was before sources existed.

    An activity that has a Strava source and no other is live Strava data, which only its owner may see. An activity a file also recorded is not, and neither is one of unknown origin a Strava recording was attached to: its `unknown` source is not Strava's.

    **Matching** runs in the store transaction, after the file is staged (staging commits), and its first statement takes the owner's lock, `pg_advisory_xact_lock(hashtextextended('activity_match:' || user_id, 0))`, held to the commit so two imports of one user take turns, across replicas. Then, in order:

    1. **Exact:** the owner holds the recording's source (the same file or provider activity): `EXISTING`, nothing is stored.
    2. **Same effort:** the owner has a top-level activity (a leg is stood for by its parent) that starts within seven days before the recording's end and overlaps it by at least 80% of the shorter of the two (`activities.computation.is_same_effort`; a recording of no length matches only one that starts in its second), in a compatible sport: the same type, two types of one sport in `ACTIVITY_TYPES_BY_SPORT`, or a multisport activity with any type. A type in no sport matches only itself. A visible activity is matched before a hidden one (a duplicate stored hidden before v0.22), then the greatest overlap wins, then the earliest start. The look reads `ix_activities_user_id_start_time`. A multisport file is matched by its parent against a multisport activity, and otherwise leg by leg (see below).
    3. **Otherwise** the activity is created: `CREATED`.

    **Precedence** is stored on each source: a device file (a `.fit`, the Garmin sync) 2, a `.tcx` or `.gpx` 1, the Strava API 0, an `unknown` source 2, so an activity of unknown origin is never replaced. A matched recording whose precedence is not above the activity's best, or that is a single recording of a multisport activity, is **attached**: the source is added to the activity's loaded `sources` through the ORM, `updated_at` moves, `version` does not and nothing is published. No audit row is written either, unless the source ends the activity being visible to its owner only (an activity whose only sources were Strava's): then `activities.visibility.owner_only_end` is staged with it. A tie keeps the stored recording. A strictly better one gives `BETTER_SOURCE`, and the pipeline **recomputes** the activity in place (`recompute_service.stage_recompute`, on the same session, under the same lock):

    - the activity is locked and must still reference the file row the match saw and hold no source as good as the incoming one; otherwise the source is attached instead;
    - it references the new file row, which is marked attached, and every derived column and `start_time` take the new values, empty ones included (`DERIVED_FIELDS`);
    - its components are cleared and stored again, and the thumbnail is cleared when the route changed, as in a reprocess;
    - what the owner, a provider or geocoding owns stays, and so does `version`, **except** when the activity's only sources are Strava's: it then also takes the file's `name` and `description` and its `version` is bumped, because both are client-editable and a stale write must get `412`;
    - the new source is added; the replaced file row is marked `deleting` in the same transaction unless another activity references it, and after the commit its blob and row are deleted (`delete_deleting_file`, or the legacy file removed by activity id). A crash in between leaves a `deleting` row for the daily sweep.

    A Strava listing is matched before anything is fetched (`attach_strava_activity_if_known`): its start, length and sport are enough to attach it to an effort the user has, and no detail, streams or laps call is made. The reprocess data migration writes an activity's values only while it still references the file it read, so a recompute that commits meanwhile is not overwritten.

    A profile restore skips an archived activity the account already has, by a source or the same effort (no recompute, no attach), with its legs and components, and counts it as `activities_skipped`; activities the restore stored itself do not count.
4. **Persist components:** the activity row and its children (laps, sets, streams, workout steps and so on) are staged through contributors registered in `contributor_registry`. A parsed component with no registered contributor fails the import instead of being dropped silently.
5. **Retain the source file:** before the first activity of a file is stored, the pipeline stages the original file as an `activity_files` row (`pending`) in its own short transaction and writes the blob with no session open. The activity is stored with that row's id (`activities.file_id`; the activities core treats it as an opaque id and never imports `activity_file_storage`), and the same transaction marks the row `attached`. A user has one live row per SHA-256, so uploading bytes the user already has, or a multi-activity `.fit`, shares the row instead of writing another copy. A file that stores no activity (a duplicate, a skipped bulk-import member, an empty file) releases the row this import created. A crash between the blob and the activity leaves a `pending` row, which the next import of the same bytes takes over and the daily sweep removes after a day. The pipeline reads the server's `ActivityFileRetention` once per file: with `none` it stages nothing, the activity is stored with no `file_id`, and its `activity_sources` row still holds the file's hash, so the same file is recognised as the same activity. A recompute from a better source then clears the old file instead of replacing it. With `days` the daily job expires the rows by `created_at`: it locks them, clears `activities.file_id` through the activity integration service, which skips every file an activity below `ANALYSIS_VERSION` references, and marks the rows `deleting` for the sweep. Staging in the reprocess walk (adoption, regroup) is a migration, not an import, and ignores the setting.
6. **Publish `activity.created`:** staged in the same transaction as the rows. The pipeline commits once per activity, so a later failure does not undo earlier activities.

A FIT file whose `activity` message marks it multisport (`auto_multi_sport`) is the exception: the parser returns a multisport parent with the sessions as its legs, and `ingest_group` stages the parent and every leg in one transaction, committed once. The legs copy the parent's privacy, the parent holds the whole file's source and each leg its session's, only the parent references the retained file (the legs have no `file_id`), and the pipeline returns the parent alone.

The group is matched by its parent against the owner's multisport activities, as above. Otherwise, when owner activities that are not multisport were stored on their own for some of its legs (a Strava ride, a single-session upload of the swim), the group is **regrouped in place** (`REGROUPED`, `ingestion_service._regroup_in_place`), in the same transaction under the matching lock. Each such activity corresponds to the leg of a compatible sport it is the same effort as (the 80% rule against the leg, ranked as above, one activity per leg); a stored activity of the file's time that no leg is the same effort as is not, and stays apart. The parent and the legs nobody stored are created from the file with `activity.created`; each stored activity becomes its leg, keeping its id, edits, media, comments, gear, sources and its own retained file, if it has one (the one exception to legs having no `file_id`; the reprocess walk reprocesses such a leg from it), and publishes `activity.updated` with `parent_activity_id` and the privacy fields that changed. The group takes the strictest privacy of those activities and of the owner's defaults the file carries (`privacy_service.most_private`, as the reprocess regroup does), every leg adopts it, its `version` moves and a change of who can see it gets a `VISIBILITY_UPDATE` audit row (`privacy_service.adopt_legs`). The leg's source is attached to its stored activity unless it is the better record; then the pipeline recomputes that activity from its leg in the same transaction (`stage_recompute` with no new file row: the parent holds the file), and one that came only from Strava takes the leg's name and description, as a recompute does. A Garmin multisport activity is listed once, so the sync reads its legs' Garmin ids and each leg's gear, resolves it to local gear and passes it as `GarminSource.leg_gear`; leg *i* takes entry *i* when the counts match, otherwise no leg takes Garmin gear (logged) and each falls back to its default. The parent never takes gear. A file whose legs were stored on their own before groups existed is left as it is.

```mermaid
sequenceDiagram
    participant Pipe as Pipeline
    participant Core as Activities core
    participant DB as Database
    participant Bus as Event system
    Pipe->>Core: ingest(parsed)
    Core->>DB: take the owner's lock, look up the source and the effort
    alt already stored or the same effort
        Core-->>Pipe: the existing activity, the source attached or a recompute asked for
    else new
        Core->>DB: stage activity and components
        Core->>Bus: stage activity.created
        Pipe->>DB: commit
        Bus-->>Bus: deliver after commit
    end
```

## Derived work

Nothing in the ingestion path knows what consumes `activity.created`. Independent subscribers react to it:

- map thumbnail generation (`activity_thumbnail`)
- reverse geocoding (`activity_geocoding`)
- notifications (`notifications`)

Thumbnails and geocoding also have a scheduled backfill that repairs missed events; notifications are transient and have none. How delivery works, locally and distributed, is covered in [Scaling and background jobs](../getting-started/scaling-and-background-jobs.md#how-events-are-delivered).

## Adding to the pipeline

- **A new file format:** write a decoder that returns a `Recording` and register it for its extension in `activity_file_import/parser_registry.py`; `assembly` and the adapter produce the canonical `ParsedFile`, with no database or provider coupling.
- **A new component stored with each activity:** register an activity-ingestion contributor in `contributor_registry`.
- **A new provider export with its own rules:** subclass `BulkImportSource` and override `metadata_for`, `should_import`, `apply_metadata` or `import_side_artifacts` as needed; the Strava export overrides `metadata_for`, `should_import` and `import_side_artifacts`. Do not branch on the provider inside the pipeline.
