# Background operations

Work that can take longer than a request is accepted with `202 Accepted` and runs in the background as a job. The `202` answers only "queued". Every job has an id, and its outcome is read at `GET /jobs/{job_id}`, which you poll. All paths are under `/api/v1`.

Every job answers the same envelope, so a client reads one vocabulary whatever the job is. Read the table first, then the section of the operation you call.

| Member | Meaning |
| ------ | ------- |
| `id` | The job's identifier, a UUID |
| `kind` | What the job does, from the table below. It also tells which other members the job carries |
| `status` | `queued`, `running`, `succeeded` or `failed`, for every kind of job |
| `error_code` | Why the job failed, from a closed set per kind. `null` unless `status` is `failed`, and for a kind that records no reason |
| `created_at`, `finished_at` | When the job was accepted and when it reached `succeeded` or `failed` (`null` until then) |

Each kind adds its own members to the envelope: `mfa_required` on the Garmin Connect link, `size_bytes` and `expires_at` on an export, `imported` on a profile import and the members listed under [Activity ingestion jobs](#activity-ingestion-jobs).

Every `202` carries the job in its body and two headers:

- `Content-Location` is the path of the job, `/api/v1/jobs/{job_id}`.
- `Retry-After` is the number of seconds to wait before the first poll.

The only `202` whose job you cannot read is [your own account deletion](#delete-your-account).

| Operation | Start | `kind` | [Idempotency-Key](idempotency.md) |
| --------- | ----- | ------ | --------------- |
| Upload an activity file | `POST /activities/upload` | `activity_upload` | Yes |
| Import a ZIP archive of activity files | `POST /activities/bulk-import` | `activity_bulk_import` | Yes |
| Import the files in your folder on the server | `POST /activities/bulk-import/folder` | `activity_bulk_import` | No |
| Undo a bulk import | `POST /activities/bulk-import/{job_id}/undo` | `activity_bulk_import_undo` | No |
| Sync linked providers (last 24 hours) | `POST /activities/refresh` | `activity_refresh` | No |
| Sync Garmin Connect or Strava activities for a date range | `POST /garmin/activities`, `POST /strava/activities` | `activity_refresh` | No |
| Link Garmin Connect | `POST /garmin/link`, `POST /garmin/link/api-key` | `garmin_link` | No |
| Sync Garmin Connect gear or health | `POST /garmin/gear`, `POST /garmin/health` | `garmin_sync_gear`, `health_sync` | No |
| Fetch an activity's original file from Garmin Connect again | `POST /garmin/activities/{activity_id}/refetch-file` | `garmin_sync_activity_file` | No |
| Link Strava | `POST /strava/link` | `strava_link` | No |
| Sync Strava gear | `POST /strava/gear` | `strava_gear` | No |
| Unlink Strava | `POST /strava/unlink` | `strava_unlink` | No |
| Export your profile | `POST /profile/export` | `profile_export` | No |
| Import a profile | `POST /profile/import` | `profile_import` | No |
| Bulk edit activity visibility | `PATCH /activities` | `activities_bulk_edit` | No |
| Delete a gear | `DELETE /gears/{gear_id}` | `gear_deletion` | No |
| Delete a user (administrators) | `POST /users/{user_id}/delete` | `user_deletion` | No |
| Delete your account | `POST /profile/delete-account` | `user_deletion`, not readable, see [below](#delete-your-account) | No |

The activity upload and the archive bulk import take an [`Idempotency-Key`](idempotency.md), a quoted string such as `"8e03978e-40d5-43e8-bc93"`. A repeat of the same request with the same key returns the first request's job, and the same key with another file is `422` with `urn:endurain:error:idempotency-key-reused`. Every other start route refuses a second request while one of the same kind is still running (see [`409`](#conflicts-409)), which is what protects a retry, except `POST /activities/refresh`: each of its requests queues a job of its own. `POST /garmin/activities` and `POST /strava/activities` refuse a second request while a date-range sync of the same provider is open.

## Reading a job

`GET /jobs/{job_id}` reads one job. Poll the path that `Content-Location` names, and wait the seconds in `Retry-After` between polls (slower while a [realtime hint](realtime.md) connection is open). A job that is not finished sends `Retry-After` again; a final state, `succeeded` or `failed`, sends none, so stop there.

- Reading a job needs the scope of the route that starts it: `activities:upload` for an activity upload, `activities:write` for a refresh, a bulk import or its undo, a bulk edit or a fetch of an activity's original file from Garmin Connect, `gears:write` for a gear deletion or a Garmin Connect or Strava gear sync, `health:write` for a Garmin Connect health sync, `account:integrations` for a Garmin Connect link or a Strava link or unlink, `account:export` for a profile export or import, and `users:read-all` for an account deletion. Without it the read is `403`.
- You read the jobs you started. Any administrator with `users:read-all` can also read an account deletion. Another user's job is `404`, never `403`, so an id cannot be probed.
- An id that is not a UUID is `422`. An unknown well-formed id is `404`. So is a job whose record has expired. An activity ingestion job is kept for its retention period. Every other job is kept for a limited time after it starts: 7 minutes for a Garmin Connect link, 30 minutes for a Garmin Connect or Strava sync or a Strava link or unlink (a Garmin Connect health range sync's record lasts 30 minutes after its last change and every part it finishes renews it; a sync waiting for a rate limit, a Garmin Connect health range or a Strava gear sync or unlink, keeps its record until 30 minutes after its `retry_after`), 1 hour for a bulk edit, a gear deletion or the undo of a bulk import (each batch it deletes renews it), 2 hours for a profile export or an account deletion and 4 hours for a profile import. Starting the next job of the same kind replaces it sooner. Poll until a final state and do not rely on reading the result later.
- A `202` can also be refused with `503` when the server runs without a durable job worker and its in-process pool is full. The Garmin Connect and Strava links and the folder import always run in an in-process pool, so they can answer this `503` even when the server has a durable job worker. Retry later.

## Listing your jobs

`GET /jobs` lists the jobs you started, newest first, as a keyset page: `items`, `num_records` and `next_cursor`. Pass `next_cursor` back as `cursor` for the next slice; `num_records` sets the slice size. Filter with `kind` (one of the values above) and `status`. Only the kinds your scopes can read are listed, so an [API key](api-keys.md) with only `activities:upload` sees its uploads alone.

Use it to pick a job up again when the client lost its id, for example after a restart: `GET /jobs?kind=profile_export` finds the export to download, and `GET /jobs?status=running` the work still in progress. A job is listed for as long as it can be read.

## Activity ingestion jobs

These routes start a job of one shape, `ActivityIngestionJobRead`, whatever the source of the activities.

```json
{
  "id": "0c0f8e0e-3f0b-4a50-9a58-6a1d0a2d5d11",
  "kind": "activity_upload",
  "filename": "morning-run.fit",
  "status": "succeeded",
  "error_code": null,
  "activity_ids": ["7c9e6679-7425-40de-944b-e07fc1f90ae7"],
  "created_at": "2026-11-05T07:30:00Z",
  "updated_at": "2026-11-05T07:30:04Z",
  "finished_at": "2026-11-05T07:30:04Z"
}
```

| Member | Meaning |
| ------ | ------- |
| `kind` | `activity_upload`, `activity_bulk_import` or `activity_refresh` |
| `status` | `queued`, `running`, `succeeded` or `failed` |
| `error_code` | Set when `status` is `failed`: `unsupported_format`, `invalid_file`, `missing_manifest`, `unknown_export_layout`, `invalid_gear_file`, `no_activities_found`, `processing_failed`, `provider_unavailable` or `too_many_requests` (a refresh that kept meeting a provider's rate limit without getting further) |
| `activity_ids` | The activities the job created, once it succeeds. Always `[]` for a refresh of a date range, whose list would grow without bound: read the activities with `GET /activities`. A refresh of the last day lists them |
| `files_total`, `files_done`, `files_failed` | Bulk import progress. `files_done` counts the files handled without error, so `files_done + files_failed` against `files_total` is the progress. A finished import with failed files still ends `succeeded`. A Strava export's activities without a file count as files too: `files_total` is the number of activity files when the import is accepted, or `null` when the archive holds them in ZIPs (a Garmin export). It is set once more when the import first reads the archive: those activities are added and the files in `files_left_out` taken off |
| `files_left_out` | The files of the archive that hold no activity, such as the monitoring and sleep `.fit` files of a watch. They are not in `files_total` and are no failures. `null` until the import has looked at the files, and for a job that is not a bulk import |
| `files_skipped` | Of `files_done`, the files (and activities without a file) that added nothing because everything in them was already stored (or the export's format left it out). `files_done - files_skipped` files were imported. `null` for a job that is not a bulk import |
| `rows_unmatched` | The manifest rows of multisport groups that could not be placed on a leg: a Strava `activities.csv` row dated at none of its file's legs' starts. That row gave nothing to a leg, so the leg keeps what its file says. `null` for a job that is not a bulk import |
| `gear_created`, `gear_skipped` | The bikes and shoes the import created from a Strava export's `bikes.csv` and `shoes.csv` or a Garmin export's `*_gear.json`, and the entries of those files that created none. Set, with the two below, once the import has imported the gear, before its first activity; zero for a file the export does not have. `null` until then and for any other job, a generic bulk import included |
| `components_created`, `components_skipped` | The same for the bike components of `components.csv` |
| `health_records` | What the import did with each kind of health record a Garmin export has files of: a list of `kind` (`steps`, `weight` or `sleep`) with the counts `created` (days that got a record), `updated` (days whose Garmin Connect record gained a value it lacked), `unchanged` (days with nothing to add), `skipped` (entries whose values cannot be stored) and `files_failed` (files that could not be read, which do not fail the import). Empty for a Garmin export without health files. `null` until its activities are imported, and for any other job, a generic or Strava import included |
| `failed_files` | The files that failed, in the order they failed, at most the first 100, so `files_failed` can be larger. Each has a `name` and a `reason`. `name` is the file's base name (after the name of its ZIP and a `/` for a file in a ZIP inside the archive, `manifest:` and the Strava activity id for an activity without a file), cut to 255 characters. `reason` is `unsupported_format`, `invalid_file` (damaged, or with values that are not valid), `no_activities_found` (readable, but with no recorded activity, such as a planned route) or `processing_failed` (anything else), and `null` for an import that recorded no reasons. `null` for a job that is not a bulk import |
| `import_source` | The archive layout of a bulk import |
| `provider` | The provider a refresh syncs. Empty when it syncs every linked provider |
| `retry_after` | When a refresh that is waiting for a provider's rate limit runs again |
| `window_start`, `window_end` | The range a refresh syncs. `null` for a refresh of the last day, so a client tells a date-range sync from the hourly refresh |
| `finished_at` | When the job reached `succeeded` or `failed` |

A refresh that is waiting for a provider's rate limit to clear is `queued` with `retry_after` set. It is not a failure: the job runs again by itself at `retry_after`, from the part of the range it had not finished. After 12 waits in a row without finishing a part, the next rate limit fails it with `error_code` `too_many_requests`.

Reading an upload job needs the `activities:upload` scope. Starting a bulk import, a folder import, a refresh or a provider range sync needs `activities:write`, and so does reading its job. Each accepts a bearer token or an [API key](api-keys.md) holding the scope.

### Upload an activity file

`POST /activities/upload`, a multipart form with the file in `file`. It needs the `activities:upload` scope and accepts a bearer token or an [API key](api-keys.md). The file is stored and queued, then the route answers `202` with the job. Cheap refusals come back at once as errors instead of a job: an unsupported extension or a file whose content is not that type is `415`, a file over the limit is `413`, and a file that is empty or fails the other content checks is `400`.

The activity records the app that sent it, which the server reads from the [session](authentication.md#naming-your-app) or the [API key](api-keys.md#name), never from the request. An app that relays a recording another app made, for example from Health Connect or HealthKit, names that app in the query:

| Parameter | Value |
| --------- | ----- |
| `origin_app` | The package name or bundle ID of the app that recorded the activity, in its own case, such as `com.sec.android.app.shealth`; at least two parts separated by dots, up to 255 characters |
| `origin_name` | Its readable name, such as `Samsung Health`, 1 to 100 characters. Only with `origin_app` |

Both are optional and a malformed one is `422`. They come back in the activity's [`sources`](data-conventions.md). Uploading a file the account already has does not change which app is recorded.

A FIT file the device recorded as one multisport activity (a triathlon) gives one `multisport` activity with its legs, not one activity per session. The job's `activity_ids` names the multisport activity only, the legs are listed under it by `parent_activity_id`, and the file is kept once, with the multisport activity. A file already imported leg by leg, before multisport activities existed, answers with those legs. See [Multisport activities](data-conventions.md#multisport-activities).

A user may have at most 10 uploads open at once, counting those pending, processing or deferred. The 11th is `409` with `urn:endurain:error:conflict` and a `detail` that names the limit. It is refused before the file is stored, and no job is created. Poll your open uploads until one finishes, then upload again. A replay with an `Idempotency-Key` that already has a job answers with that job even at the limit.

Send an [`Idempotency-Key`](idempotency.md) header, a quoted string of up to 255 characters, to make a retry safe. A client that never saw the `202` has no job id to poll, and a replay without a key would import the file twice.

- **A replay with the same key and the same file** answers `202` with the original job, in whatever state it has now, and does not import again.
- **The same key with a different file** is `422` with `urn:endurain:error:idempotency-key-reused`. Only the file is compared: a repeat with another `origin_app` or `origin_name`, or without them, answers with the original job, and the origin sent first is kept.
- **A key is scoped to the user** and to uploads. The same key may also be used on a bulk import.
- **A key is released** only when the job succeeded, recorded activities and every one of them has since been deleted. The same file can then be uploaded again under that key. A job that failed, is still running or created no activities keeps its key.

### Bulk import

`POST /activities/bulk-import?source=generic` takes a `.zip` archive in `file`. `source` is `generic` (the default, every supported activity file in the archive) or a provider export: `strava` (a Strava bulk export, named by its `activities.csv`) or `garmin` (a Garmin data export as Garmin sends it, named by its `*_summarizedActivities.json` or its health files; the activity files are read from its `UploadedFiles_*.zip`, or from the archive itself when those are extracted). `POST /activities/bulk-import/folder?source=...` imports the files that are in your own folder on the server instead, and removes the activity files from the folder once they are safely staged. A provider export's manifest, gear files, health files and photos stay in the folder, so a later import of the rest of its activity files still finds them.

An import needs the scope for everything its `source` writes, whatever the archive holds, or it is `403` with the scopes in `missing_scopes`:

| `source` | Scopes |
| -------- | ------ |
| `generic` | `activities:write` |
| `strava` | `activities:write`, `gears:write` |
| `garmin` | `activities:write`, `gears:write`, `health:write` |

A `strava` import first creates the gear and bike components in the export's `bikes.csv`, `shoes.csv` and `components.csv`, each optional and at the top level, then imports the activities, which link to that gear by name. It does so like `POST /strava/import/gear` and `POST /strava/import/components`: gear you already have is skipped.

A `garmin` import first creates the gear in the export's `*_gear.json`, skipping what you have by its Garmin Connect id or its name, then imports the activities, and last sets your default gear for the activity types that have none. Each takes its name, description, type, perceived exertion, feeling and gear from its entry in the summary, and so does each leg of a multisport activity.

Poll `GET /jobs/{job_id}` and read `files_done` and `files_failed` against `files_total`. A file that cannot be read counts as failed and does not stop the import. Running the same archive again counts every file in `files_skipped`. A Strava export's activities without a file are counted with the files, after them, and `files_total` grows once when the import first reads `activities.csv`.

When the import ends, whatever its outcome, Endurain creates a `bulk_import_finished` [notification](api-reference.md) for you.

An administrator can have the server import the users' folders every hour (`bulk_import_folder_scan_enabled` in the server settings). Such an import is an `activity_bulk_import` job like any other, with `import_source` `generic`: `GET /jobs` lists it, and a bulk import you start while it runs is a `409`.

- `403` with `urn:endurain:error:bulk-import-not-allowed` when an administrator does not let the account [import in bulk](api-reference.md#account-limits). The hourly import of the folders passes such an account over.
- `409` when you already have a bulk import running. One runs per user. The problem document carries `job_id`, the running import, and the response carries `Content-Location` naming it, so a client that lost the `202` picks the import up again from there.
- `400` for an unknown `source`, a name that is not `.zip` or an archive the server refuses as unsafe or malformed (`urn:endurain:error:invalid-input`). The problem types below are also `400`, and a client branches on them:
  - `urn:endurain:error:no-importable-files`: the archive, or your folder, has no activity file of the `source`'s layout, and for `source=garmin` no health file either.
  - `urn:endurain:error:missing-manifest`: the archive, or your folder, lacks the file that names the activities: for `source=strava` no `activities.csv` at its top level, for `source=garmin` neither a `*_summarizedActivities.json` nor a health file.
  - `urn:endurain:error:export-in-folder`: `source=strava` and the export is inside a folder (`activities.csv` or `activities/` one level down), because the folder was zipped instead of its contents. Zip the contents.

  An archive over the size limits is `413` with `urn:endurain:error:payload-too-large`. None of these creates a job.
- The job fails with `error_code` `missing_manifest` when a Strava export has no `activities.csv` or a Garmin export neither a `*_summarizedActivities.json` nor a health file (a job queued without the check above), with `unknown_export_layout` when the columns of its `activities.csv` are not those of a Strava export, with `invalid_gear_file` when a gear file of a provider export cannot be read (nothing is imported then), with `no_activities_found` when every file was left out for holding no activity and the export has no health files either, and with `invalid_file` when a provider's manifest cannot be read, or a Garmin summary lists more than 100,000 activities or has a part too large to hold in memory.

`POST /activities/bulk-import` also takes an `Idempotency-Key` header, with the same rules as the [upload](#upload-an-activity-file): a repeat with the same key, the same archive and the same `source` answers `202` with the original import, in whatever state it has now (including while it is the import that is running), and does not start another. The same key with a different archive or `source` is `422` with `urn:endurain:error:idempotency-key-reused`. A key is released when its job record is removed, or when the import is [undone](#undo-a-bulk-import). The folder import takes no key, because it has no request body to compare.

### Undo a bulk import

An import records each activity, gear, gear component and health record it created or added to. All three routes need the [scopes that starting the import needs](#bulk-import), so `gears:write` too for a `strava` import and `gears:write` and `health:write` too for a `garmin` one. They take the import's job id, and answer `404` for an id that is not one of your bulk imports.

- `GET /activities/bulk-import/{job_id}` sums it up: `total` is what the import touched and still exists, `undo_deletes` and `undo_keeps` split it by what an undo would do, each with counts of `activities`, `gear`, `components` and `health_records`. `undo_deletes_changed` counts the activities in `undo_deletes` that were changed since the import. `undo_until` is when the import's record is removed and it can no longer be undone; it is `null` while the import runs and when the server keeps job history forever.
- `GET /activities/bulk-import/{job_id}/items` pages through them, the activities first. `kind` is `activity`, `gear`, `component`, `steps`, `weight` or `sleep`; a health record has its day in `date` and no `name`. `outcome` is `created`, `attached` (its file was added to an activity you had, or its values to a health record that lacked them), `replaced` (a better recording recomputed an activity you had) or `regrouped` (a multisport activity stored around activities you had). `kept_reason` is `null` for an item an undo deletes, or `not_created`, `multisport_leg`, `later_import`, `other_source`, `gear_in_use`, `gear_has_other_components` or `gear_kept`.
- `POST /activities/bulk-import/{job_id}/undo` answers `202` with an `activity_bulk_import_undo` job. It deletes what `undo_deletes` counts, checking each item again right before it deletes it, so an activity or health record a sync added to meanwhile is kept. The job's status carries `bulk_import_id` and `deleted`, the counts deleted so far.

Deleted activities, gear and components reach [sync clients](sync.md) like any other deletion. A job that `failed` may have deleted a part; send the request again to delete the rest. Once an undo `succeeded`, the import's `Idempotency-Key` is free, so the same archive can be imported again with it.

An import made before v2027.1 recorded nothing: its counts are `0` and an undo of it deletes nothing. `409` while the import itself, or an undo of it, is queued or running; `job_id` names whichever it is.

### Provider refresh and range sync

`POST /activities/refresh` queues a sync of the last 24 hours from the providers you have linked. `POST /garmin/activities` and `POST /strava/activities` take `start_date` and `end_date` (query parameters) and queue a sync of that range. The range has no length limit, but it may not start before 2000-01-01 or end in the future, or it is `400`, and a range that starts after its end is `422`. For an account that may not [import in bulk](api-reference.md#account-limits) the earliest start is `activity_detail_days` days ago, or 30 when nothing limits the detail, in the user's time zone, and never before 2000-01-01; the `detail` of the `400` names the day.

Endurain syncs the range 30 days at a time and records where the next part starts, so a long range is one job. A pass ends at its time budget and the same job continues: on a durable worker as a continuation, without durable jobs behind the work queued meanwhile, so a long range does not hold back other syncs. A provider rate limit does not fail the job: it reads `queued` with `retry_after` and continues from the part it had not finished. After 12 waits in a row without finishing a part it is `failed` with `error_code` `too_many_requests`, and you get the `provider_sync_finished` notification. Without durable jobs and with one web worker, a range sync a restart interrupted is resumed at startup from where it was, while a refresh of the last day is failed and the next hourly run queues it again. With several web workers nothing resumes it: it is failed after 24 hours without progress.

Only one date-range sync of a provider is open for a user at a time. A second `POST /garmin/activities` or `POST /strava/activities` while one is queued, running or waiting for a rate limit is `409`, and `Content-Location` names the open job. Garmin Connect and Strava each have their own, so one of each can run together.

The job lists no `activity_ids` (always `[]`), because a long range would grow without bound. When a date-range sync ends, whatever its outcome, Endurain creates a `provider_sync_finished` [notification](api-reference.md) for you, and so does a Garmin Connect health range sync (see below). The hourly refresh and `POST /activities/refresh` create none.

## Provider links and syncs

**Garmin Connect link.** `POST /garmin/link` with `{"username": ..., "password": ..., "is_cn": false, "step_up": {...}}` starts the sign-in and answers `202` with a `garmin_link` job. `POST /garmin/link/api-key` with `{"api_key": ..., "is_cn": false, "step_up": {...}}` links a [personal API key](../features/integrations.md#linking-with-a-personal-api-key) instead and answers the same way; there is no MFA step. A key holds visible ASCII characters only (`0x21` to `0x7E`) after the whitespace around it is trimmed, otherwise the request is `422`. Both need the `account:integrations` scope and the caller's [step-up](account-security.md#step-up-request-body) in the `step_up` object, so an API key is refused with `403`; a missing `step_up` is `422` and a step-up that does not verify is refused like any other, with nothing started. Poll the job. The status is `running` while it signs in, then `succeeded` or `failed`. While Garmin Connect wants a code the status stays `running` and `mfa_required` is `true`. A failed link carries `error_code`: `invalid_credentials`, `incorrect_mfa`, `invalid_api_key` (Garmin Connect refused the key), `too_many_requests` or `internal`. When `mfa_required` is `true`, send the code to `POST /garmin/mfa` (`204`) within 3 minutes and keep polling. `POST /garmin/mfa` is `409` when no login is waiting for a code. `POST /garmin/link` and `POST /garmin/link/api-key` are `409` while an attempt of either kind is running. An account linked with a key syncs activities and health data but no gear: `POST /garmin/gear` is `409`, with `urn:endurain:error:conflict` and no job.

**Garmin Connect gear and health sync.** `POST /garmin/gear` and `POST /garmin/health` (with `start_date` and `end_date`; the range has no length limit, may not start before 2000-01-01, or before the earliest start for an account that may not import in bulk, which is `health_detail_days` days ago, or 30 when nothing limits its health data, or end in the future, or it is `400`, and a range that starts after its end is `422`) answer `202` with a `garmin_sync_gear` or `health_sync` job. A second request of the same kind while one is queued or running is `409`.

**Health syncs of every provider** are `health_sync` jobs. `provider` says which provider the data comes from, such as `garmin`, and `recent` whether it is the scheduled pull of the last days. A range is fetched in parts, 28 days at a time for Garmin Connect. Its job carries the range as `start_date` and `end_date` (plain ISO dates, also in the `202` answer); both are `null` when `recent` is `true`. When the provider rate limits the account, a range sync does not fail: it reads `queued` with `retry_after`, and a pass every 5 minutes queues it again from the part it had not finished. After 12 waits in a row without finishing a part it `failed` with `error_code` `too_many_requests`. Every part renews the job's 30 minutes of retention, and a wait keeps the job until 30 minutes after its `retry_after`. A pass ends at its time budget and the same job continues, behind the syncs queued meanwhile. When the sync ends, you get a `provider_sync_finished` notification. The scheduled pull (`recent`) and a range sync do not block each other. A successful Garmin Connect link starts a range sync of the last 90 days by itself. Without durable jobs, a restart loses a running health range sync and you start it again; with several web workers, the claim of the lost sync lasts up to 30 minutes, and a new request is `409` until then.

**Fetching an activity's original file from Garmin Connect again.** `POST /garmin/activities/{activity_id}/refetch-file` (`activities:write`) answers `202` with a `garmin_sync_activity_file` job, for an activity of yours synced from Garmin Connect whose original file is missing: one whose `original_file_format` is `null`, or one whose `GET /activities/{activity_id}/file` answers `404` with `urn:endurain:error:original-file-missing`. The job downloads the original from Garmin Connect. Bytes the server recorded are written back as they were, and the activity takes from them its heart-rate source and its [pool lengths](data-conventions.md#pool-swims) when it has none, keeping its `version`; any other file the activity takes, and it is recomputed from it, keeping your edits and its `version`. Activities synced before v0.22 as the separate legs of one Garmin Connect multisport activity are grouped under a new multisport activity that keeps the file, each keeping its `id` and getting its `parent_activity_id`; read the activity again to find it. An activity that still has its file is left as it is, and the job succeeds. The job `failed` when Garmin Connect is not linked, rejects the token, rate limits the account, or serves no file that records the activity. The route is `404` for an activity of another user, and `409` for a multisport leg (its file is the multisport activity's: fetch the multisport activity's), for an activity not synced from Garmin Connect, when the server keeps no original files (`activity_file_retention` `none`), and while another of these jobs of yours is queued or running.

**Strava link, gear sync and unlink.** `POST /strava/link` (the `state`, `code` and `scope` from the Strava callback), `POST /strava/gear` and `POST /strava/unlink` (with the caller's [step-up](account-security.md#step-up-request-body)) answer `202` with a `strava_link`, `strava_gear` or `strava_unlink` job. A second request of the same kind while one is queued or running is `409`. When Strava rate limits the application, a `strava_gear` or `strava_unlink` job does not fail: it reads `queued` with `retry_after`, and a pass every 5 minutes queues it again once that time has passed, from the start. After 12 waits in a row it is `failed` with `error_code` `too_many_requests`. An unlink that waits leaves the account linked until it runs. While a `strava_unlink` job is queued, running or waiting for a rate limit, `POST /strava/link` is `409`, and `Content-Location` names the unlink job: connect again once it has ended. While a `strava_link` job is queued or running, `POST /strava/unlink` is `409` the same way, and names the link job. A link whose granted scopes are too few is refused at once with `400` and `urn:endurain:error:provider-scope-insufficient`. Unlinking revokes the authorization with Strava and deletes the activities and gear imported from it. When the user withdraws Endurain's access on Strava instead, Endurain clears the tokens at the next sync and `GET /profile` carries two read-only fields until the user connects again or the data is deleted: `strava_revoked_at`, when Strava access ended, and `strava_data_deletion_at`, 7 days later, when the Strava-synced activities and gear are deleted. Both are `null` otherwise, and neither can be set by a client.

A provider that answers with a rate limit makes the job `failed` (Garmin Connect gear and activity file syncs, and the scheduled pull of the last days of health data) or `queued` with `retry_after` set (activity refreshes, Garmin Connect health range syncs, and Strava gear syncs and unlinks). The routes that start a provider sync (`/activities/refresh`, `/garmin/activities`, `/garmin/activities/{activity_id}/refetch-file`, `/garmin/gear`, `/garmin/health`, `/strava/activities` and `/strava/gear`) are limited to 6 requests per minute. The Garmin Connect link routes (`/garmin/link`, `/garmin/link/api-key` and `/garmin/mfa`) are limited to 10 requests per minute.

## Profile export and import

**Export.** `POST /profile/export` takes the [step-up](account-security.md#step-up-authentication) body, `{"step_up": {...}}` (`current_password`, `idp_reauth` for an account without a password, and `mfa_code` when MFA is on) and answers `202` with a `profile_export` job. A succeeded export carries `size_bytes` and `expires_at`: fetch the ZIP with `GET /profile/export/download` before it expires (2 hours), from the same session that requested the export. A failed one carries `error_code`: `timed_out` or `processing_failed`. `409` while an export is running, `404` from the download when there is nothing finished to fetch for the calling session. A client that lost the job finds it with `GET /jobs?kind=profile_export`.

**Import.** `POST /profile/import` takes a `.zip` archive in `file`, validates and stages it, and answers `202` with a `profile_import` job. The status is `running` for the database part (one transaction: a failed import leaves nothing behind) and for the writing of the files that follows. A succeeded import carries `imported`, the number of items of each kind. A failed one carries `error_code`: `invalid_file`, `too_large`, `too_many_activities`, `timed_out`, `wrong_account`, `older_version`, `newer_version`, `files_incomplete` or `processing_failed`. An archive imports only in the release that exported it: one exported by an earlier release, or with no `data/archive.json`, fails with `older_version`, and one exported by a later release with `newer_version`, before anything is imported. `409` while an import is running, and `403` with `urn:endurain:error:bulk-import-not-allowed` when an administrator does not let the account [import in bulk](api-reference.md#account-limits).

## Bulk visibility edit

`PATCH /activities` with `{"visibility": "public"|"followers"|"private"}` changes the visibility of every activity you own and answers `202` with an `activities_bulk_edit` job. `409` while an edit is pending, and `400` when the body names no field to change. This route has no `If-Match`, because it addresses no single record.

## Delete a user (administrators)

`POST /users/{user_id}/delete` needs `users:write`, the user's `ETag` in `If-Match` (see [Errors, concurrency and rate limits](errors-and-limits.md#concurrent-edits-with-etag-and-if-match)) and the administrator's own [step-up](account-security.md#step-up-authentication) in the body's `step_up` object (`current_password`, or `idp_reauth` for an administrator without a password, and `mfa_code` when MFA is on). It signs the user out everywhere, deactivates the account and answers `202` with a `user_deletion` job, which then erases the data. Any administrator with `users:read-all` can read the job; it is kept for 2 hours. Until the account is gone, the administrator's user reads (`GET /users` and `GET /users/{user_id}`) carry `deletion_requested_at`, when the deletion was queued. It is `null` for an account that is not being deleted, and no client can set it.

- `409` with `urn:endurain:error:last-administrator` when the user is the only administrator; make another user an administrator first. A `409` (`urn:endurain:error:conflict`) naming the running job when a deletion is already pending.
- `403` when an administrator targets their own account. Use `POST /profile/delete-account` for that.
- `403` with `urn:endurain:error:step-up-failed` (or `401` `idp-reauth-required`) when the administrator's step-up does not verify; nothing is deleted.
- `412` and `428` as for any versioned write.
- If the job fails, the account stays deactivated and signed out. Endurain queues the deletion again every hour, up to five times, and after that an administrator deletes the account again.

## Delete your account

`POST /profile/delete-account` is confirmed with step-up in the body's `step_up` object (the current password, or a fresh identity-provider sign-in, and an MFA code when MFA is on; see [Account security](account-security.md)). It answers `202` with the `user_deletion` job (`"status": "queued"`), and it is fire and forget.

- **The account is closed before the answer.** Every session of the user ends, the account is deactivated, and the web client's refresh cookie is cleared on the response. The access token that made the request stops working too.
- **There is nothing for the user to poll.** The response has no `Content-Location`: reading an account deletion needs an administrator scope, and the user can no longer sign in to call anything. A client should treat the `202` as final: sign the user out locally and show that the account is being deleted.
- **How long the erasure takes is not fixed.** The data is removed in batches, so a large account takes longer. The job's record lives for 2 hours. There is no completion message.
- **It cannot be undone.** Export the profile first to keep a copy.
- `409` with `urn:endurain:error:last-administrator` when the user is the only administrator, and a `409` (`urn:endurain:error:conflict`) when a deletion is already pending. `403` with `urn:endurain:error:step-up-failed` when the step-up does not verify (or `401` `idp-reauth-required` when an account without a password sends no `idp_reauth`); nothing is deleted.

## Gear deletion

`DELETE /gears/{gear_id}` answers `202` with a `gear_deletion` job. The route checks that the gear is yours (`404`) and that `If-Match` names its current version (`412`, `428` without the header) before it queues anything. The job then unassigns the gear from the activities that carry it, a batch at a time, and deletes it, so a gear with a long history does not hold up the request. The gear stays readable until the job `succeeded`; read it again, or the activities, after that. A job that `failed` leaves the gear in place, so send the request again. `409` while a deletion of the same gear is queued or running. The status carries no fields beyond the shared ones.

## Conflicts (`409`)

A start route answers `409` with `urn:endurain:error:conflict` while the same kind of work is already running for the user. The problem document carries the running job's id as `job_id`, and the response carries `Content-Location` naming it, so a client that lost the `202` of the first request picks the job up again from there:

- a bulk import, the undo of the same bulk import (also while that import runs), a date-range activity sync of the same provider (`POST /garmin/activities`, `POST /strava/activities`), a profile export, a profile import, a bulk visibility edit, a gear deletion, a Garmin Connect link (with a login or a key), a Garmin Connect gear or health sync, a fetch of an activity's original file from Garmin Connect, a Strava link, gear sync or unlink, an account deletion.

The same `409` code, with no job, also answers:

- an upload while the user already has 10 uploads open (pending, processing or deferred);
- `POST /garmin/mfa` when no login waits for a code;
- `POST /garmin/activities/{activity_id}/refetch-file` for a multisport leg, an activity not synced from Garmin Connect, or a server that keeps no original files (`activity_file_retention` `none`).

Do not retry a `409` straight away. Poll the running job until it reaches a final state, then start again if you still need to. An activity upload is limited differently: you can queue several, up to 10 open at once, and each gets its own job. An upload past that is `409` with no job to name. `POST /activities/refresh` has no such limit: each request queues its own job. A Garmin Connect or Strava range sync is limited to one open at a time per provider, as the first list says.

## Upload limits and formats

An attachment a record has one of (a profile photo, a user's photo, an identity provider's icon, the login page photo) is replaced with `PUT` on its path (`/profile/photo`, `/users/{user_id}/photo`, `/identity-providers/{idp_id}/icon`, `/server-settings/login-photo`), a multipart form with the image in `file`. The route answers `201` when there was nothing there before and `200` when it replaced an image; `DELETE` on the same path removes it.

A profile photo (`/profile/photo`) or a user's photo (`/users/{user_id}/photo`) is cropped to its centred square, reduced to at most 512 by 512 pixels and stored as WebP, so its URL serves `image/webp`. A photo stored before v2027.1 keeps its format until it is replaced.

The login page photo (`/server-settings/login-photo`) must be at least 1000 pixels on each side; a smaller image is `400` with `urn:endurain:error:invalid-input`. It is cropped to its centred square, reduced to 1000 by 1000 pixels and stored as WebP, so `GET /public/server-settings/login-photo` serves `image/webp`.

An activity photo keeps the format it was uploaded in, unless an administrator switched on `activity_photos_webp_enabled` in the server settings, which cannot be undone. A new photo is then stored as WebP with its dimensions unchanged, and the stored ones are converted in the background. A converted photo keeps its `id` and gets a new URL, which serves `image/webp`; the old URL works for at least an hour more. A photo with a side longer than 16383 pixels keeps its format.

Every upload route declares its body limit in the OpenAPI document as `x-max-body-bytes`: the largest file plus 1 MiB for the multipart framing. A body over the limit is `413` with `urn:endurain:error:payload-too-large`, refused before the route runs. A file of a type the route does not accept is `415`: `urn:endurain:error:unsupported-format` for an activity file whose name has no supported extension (or a `.gz` whose name gives no supported format), and `urn:endurain:error:unsupported-media-type` for an activity file whose content fails the file signature or media type check and for an image or media file; any other file the server cannot accept is `400`. See [Errors, concurrency and rate limits](errors-and-limits.md#upload-size-limits).

| Route | Accepts | Largest file |
| ----- | ------- | ------------ |
| `POST /activities/upload` | `.gpx`, `.fit`, `.tcx`, or any of them gzipped and named for it (`.gpx.gz`, `.fit.gz`, `.tcx.gz`; a `.gz` whose name gives no such format is `415`) | 200 MiB |
| `POST /activities/bulk-import` | A `.zip` of activity files (the same extensions, and `.fit.gz` entries). `source=strava` reads a Strava export, `source=garmin` a Garmin data export | 500 MiB |
| `POST /profile/import` | A `.zip` made by `POST /profile/export` | 500 MiB |

A bulk-import archive may also hold at most 2 GiB once unpacked and at most 100,000 files, whatever their types and those of the ZIPs the import opens included, each at most 200 MiB; the folder import packs at most 100,000 files and 8 GiB; a profile archive may unpack to at most 8 GiB and hold at most 100000 entries. The upload routes in this table, and `POST /activities/bulk-import/folder`, are limited to 20 requests per minute. See [Supported types](supported-types.md) for the activity types a file can map to.

## Realtime hint

A client that holds a [WebSocket](realtime.md) can learn that a job changed without waiting for its next poll. The server sends `{"message": "JOB_STATUS_CHANGED", "job_id": "<id>", "kind": "<kind>"}` to the user who started the job. The hint is best effort and carries no status: read the job at `GET /jobs/{job_id}`. It is sent each time a job reaches a final state, `succeeded` or `failed`, and also when a `garmin_link` job starts waiting for an MFA code.

An activity refresh, a health range sync, or a Strava gear sync or unlink waiting for a rate limit sends no hint until it ends. A job that the server closes because it stopped making progress (an ingestion job idle for a day) and an account deletion send no hint, so keep polling them. A finished Garmin Connect or Strava gear sync also sends `GEARS_CHANGED`, and a health sync `HEALTH_CHANGED`, which mean "fetch that data again" and do not name a job.
