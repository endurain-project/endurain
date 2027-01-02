# Data conventions

The vocabulary the list filters, dates, units and money share across the API. All paths are under `/api/v1`. The exact schemas are in the [API reference](api-reference.md).

## Gear components and their usage

A gear component is returned without usage by `GET /gear-components`, `GET /gear-components/{gear_component_id}`, `POST /gear-components` and `PATCH /gear-components/{gear_component_id}`. Only `GET /gears/{gear_id}/components` also carries `current_distance` (meters) and `current_time` (seconds): the distance and time of the gear's activities between the component's `purchase_date` and `retired_date`. A component without a `purchase_date` reports `0` for both.

## Dates and times

- **An instant carries a UTC offset.** Every request field that is a point in time (`fast_start_time`, `fast_end_time`, a poop record's `date_time`, a sleep's `sleep_start_time_gmt` and `sleep_end_time_gmt`, its stage times, an API key's `expires_at`) must be a timestamp such as `2025-03-01T08:30:00Z` or `2025-03-01T10:30:00+02:00`. A timestamp without an offset is refused with `422`. Responses are UTC.
- **A wall clock is named `*_local`.** `sleep_start_time_local` and `sleep_end_time_local` are the reading on the athlete's own clock, sent without an offset and kept as given; the server does not convert them.
- **A health record's time must be between 1900-01-01 and one day from now.** This holds for the fasting, poop and sleep times above, the `*_local` sleep times included, and for the `fast_end_time` that ends a fasting session (`POST /health/fasting/{id}/complete`). An API key's `expires_at` is not bound this way: it must be in the future, at most the server's maximum key lifetime from now.

## List filters

A collection answers a page (`items`, `total`, `page`, `num_records`, `next`), except the cursor lists below, and filters through query parameters named the same way:

| Kind | Name | Meaning |
| ---- | ---- | ------- |
| Text | `<field>_contains` | Keeps records whose field contains the text, ignoring case. `GET /activities` takes `name_contains` and `GET /gears` takes `nickname_contains`. |
| State | `active` | `true` keeps only active records and `false` only inactive ones; leave it out for both. `GET /gears` and `GET /gears/{gear_id}/components` take it. |
| Dates | `start_date`, `end_date` | An inclusive range of local dates, `YYYY-MM-DD`. A `start_date` after the `end_date` is refused with `422`, whose `errors` name `end_date`. |
| Window | `interval` | A rolling window that looks back from today (`last_7_days`, `last_30_days`, ...). A date range replaces it. |
| Period | `period` | A calendar period around the day or year the summary and stats routes take: `week` or `month` for the stats, and also `year` or `lifetime` for the summaries. |

`interval` and `period` stay separate because they answer different questions: how far back from now, or which calendar week, month or year.

The cursor lists answer `items`, `num_records` and `next_cursor` and carry no `total`: the feed (`GET /activities/feed`), an activity's `likes` and `comments`, `GET /notifications`, `GET /jobs`, `GET /users/{user_id}/activity-comments` and `GET /server-settings/logs`. Pass `next_cursor` back as `cursor` and stop when it is `null`. `GET /sync` has a shape of its own; see [Keeping a local copy in sync](sync.md).

A collection that is not a child of another resource (`/gears`, `/gear-components`, `/activities`) pages 25 records by default and at most 200. A child collection (`/activities/{activity_id}/laps`, `/gears/{gear_id}/components`) pages 200 by default.

`GET /activities` and `GET /users/{user_id}/activities` take `type`, an [activity type](#activity-types-and-sports), to keep only the activities of that type. Repeat it to keep the activities of any of several types (`?type=ride&type=gravel_ride`); an unknown type is refused with `422`.

`GET /activities` also takes `gear_id` to keep only the activities recorded with that gear, whatever other gear they carry, on top of the other filters; the page and its `total` both follow it. Another user's list (`GET /users/{user_id}/activities`) has no gear filter, so a gear its owner hides cannot be probed.

The activity lists (`GET /activities`, `GET /users/{user_id}/activities` and `GET /activities/feed`) return a summary of each activity: every field of the activity except `private_notes`, `excluded_from_thresholds` and `sources`, which only `GET /activities/{activity_id}` and the detail read carry. Read the activity before editing `private_notes`. `excluded_from_thresholds` is the owner's: it is `null` to anyone else. `workout_rpe` and `workout_feeling` are the owner's: every read gives them as `null` to anyone else.

`GET /activities/{activity_id}` and the detail read also carry `sources`: where the activity's data came from, oldest first (`received_at`, then arrival). Each entry has `kind` (`file`, `garmin`, `strava`, `unknown` or `manual`), `external_id` (the provider's activity id, for a `garmin` or `strava` source, otherwise `null`), `channel` (`upload`, `bulk_import`, `strava_sync`, `garmin_sync` or `manual`; a `garmin` or `strava` source whose arrival was not recorded reads its provider's sync, and any other is `null` when it is not known) and `received_at`. `is_primary` is `true` for exactly one of them, the source the activity's data comes from. A source that is only attached, such as a Strava activity of an effort you entered by hand, does not become it; when the primary source is removed, the best one left takes its place. An activity recomputed from [its file fetched from Garmin Connect again](background-operations.md) has its Garmin source as the primary one. An uploaded activity, or one entered by hand, also says which app sent it: `app_id` and `app_name` are the app [as it named itself](authentication.md#naming-your-app), or `null` and the name of the [API key](api-keys.md#name). `origin_app` and `origin_name` are the app that recorded the activity, when the sender [relayed it](background-operations.md#upload-an-activity-file). All four are claims the server does not verify, and `null` when not known and for a provider sync or a bulk import. Every activity has at least one. Only the owner reads them: for anyone else, on the activity or its public read, `sources` is `[]`. A request never sets them. A source added to an activity moves its `updated_at` and not its `version`, so an `ETag` you hold stays valid.

`GET /activities/feed` is a cursor feed rather than a page: pass the `next_cursor` of the previous slice as `cursor` and stop when it is `null`. `scope` picks what it lists: `following` (the default) is the activities of the users the caller follows, as the caller may see them; `mine` is the caller's own activities of every visibility, as their owner sees them. Both are newest first, with a hidden start time ordered by when the activity was recorded, and both carry the owners' public profiles in `users`.

`GET /activities/{activity_id}/detail` returns the activity with the first page of its laps, pool lengths, workout sets, climbs, workout steps and legs in one read. Each collection is the page its own route returns, so a `next` page continues on that route. The pages of laps, pool lengths, workout sets, climbs and workout steps also carry `detail_locked`, which says that rows were left out by an [account limit](api-reference.md#account-limits). The activity carries its `media`, as the activity lists do, unless it hides its photos (`hide_photos`) from the caller, and `owner` is the owner's public profile (`null` when the owner is not visible). Streams stay on their own route. The `ETag` is the activity's.

Each photo in `media` says where and when it was taken: `latitude` and `longitude` in degrees, always both or neither, and `taken_at`, an instant. The server reads them from the file that is uploaded and removes them from the file it serves. They are `null` when the file did not say. For anyone but the owner, the coordinates are also `null` while the activity hides its map or its location, and `taken_at` while it hides its start time. For everyone, the coordinates are `null` while the activity's detail is [locked](api-reference.md#account-limits). To place a photo that has only `taken_at`, use the sample closest to it in the activity's streams.

An exercise in a workout step or set is a pair of FIT codes, and the server names it for you. A workout step (`workout-steps`, the public variant and the detail read) carries `exercise_category` and `exercise_name` with their keys `exercise_category_key` (`bench_press`) and `exercise_name_key` (`barbell_bench_press`). A workout set carries `category` and `category_subtype` with `category_key` and `category_subtype_key`: the set's `category` is the exercise category and its `category_subtype` the exercise within it, as the step's two codes are. The keys are the names the FIT profile gives the codes, lowercase with underscores. An exercise code means something only within its category, so its key is looked up under the category. A key is `null` when its code is `null` or the FIT profile has no name for it; keep the code to tell a client which exercise it was. A workout step also carries `name`, the text the workout's author typed for the step (at most 250 characters, or `null`). It is plain text: show it as text, never as markup. The labels follow the steps and sets: when the activity hides its workout sets and steps (`hide_workout_sets_steps`) or is not visible to the caller, no step, set or name is served.

What a step's `target_value` and `duration_value` measure is named by its `target_type` and `duration_type`; a step that repeats until a metric is reached (`repeat_until_hr_greater_than`) carries the threshold in `target_value`. For anyone but the owner, a value that measures something the activity hides is `null`, and its type stays: heart rate (`hide_hr`), power (`hide_power`), cadence (`hide_cadence`), speed (`hide_speed` or `hide_pace`) and calories (`hide_calories`).

## Activity files

The owner of an activity can download its files. For anyone else, a viewer who may see the activity included, both routes answer `404`, as for an activity that does not exist. Both need `activities:read`, send the file as an attachment named `activity_{activity_id}.{format}` with `Cache-Control: no-store`, and are recorded in the audit trail.

- `GET /activities/{activity_id}/file` is the original file, as it was uploaded or synced: `application/vnd.ant.fit`, `application/gpx+xml` or `application/vnd.garmin.tcx+xml`. The owner's `GET /activities/{activity_id}/detail` carries its format in `original_file_format` (`fit`, `gpx` or `tcx`); it is `null` when there is none, and for anyone else. An activity from Strava's API has none, the server's retention (`activity_file_retention`) deletes it once it is old enough, and a multisport leg has none of its own: its file is the multisport activity's. Without one the route is `404`. A file the server records whose bytes are gone from its storage is `404` with `urn:endurain:error:original-file-missing`. Uploading the same file again restores it, and the activity keeps its data and takes its heart-rate source and its [pool lengths](#pool-swims) from it when it has none; for an activity synced from Garmin Connect, you can instead fetch it again with `POST /garmin/activities/{activity_id}/refetch-file` (see [Background operations](background-operations.md)).
- `GET /activities/{activity_id}/export` with `format` `gpx` or `tcx` writes the activity from what the server stores: its name, description, samples and, in TCX, its laps, with the cadence of an activity on foot (running, walking, hiking, snowshoeing) as one leg's rate, as files carry it. It reflects your edits and the server's processing (the smoothed elevation, the samples it dropped), so it differs from the original file. The server keeps no pauses, so a pause is a gap between two samples. A multisport activity is written with one track (GPX) or one activity (TCX) per leg. GPX holds positioned samples only: an activity with no position is `400` with `urn:endurain:error:invalid-input`. TCX names only running and biking, so any other sport is `Other`. Any other `format`, or none, is `422`.

Both are `403` with `urn:endurain:error:activity-detail-locked` for an activity older than the days an administrator lets the account see in detail; see [Account limits](api-reference.md#account-limits).

## Pool swims

A `lap_swimming` activity read from a .fit file carries what sums up its pool lengths. Each field is `null` when the file does not record it, and for any other activity type.

| Field | Meaning |
| ----- | ------- |
| `pool_length` | Length of the pool in meters |
| `pool_length_unit` | The unit the pool is measured in, `metres` or `yards`: a 25 yd pool has a `pool_length` of 22.86 |
| `length_count` | Lengths swum, rests left out; `null` unless the file times every length |
| `swim_stroke` | `freestyle`, `backstroke`, `breaststroke`, `butterfly`, `drill`, `mixed` or `im`; `mixed` when the lengths name several |

The strokes are `total_cycles`. The average SWOLF, the seconds plus the strokes of a length, is (`total_timer_time` + `total_cycles`) / `length_count`. Compare it between pools of the same length only. The fields are read-only.

`GET /activities/{activity_id}/lengths` returns the lengths in the order they were swum, without the rests. An activity without any answers an empty page. The detail read carries the first page in `lengths`.

| Field | Meaning |
| ----- | ------- |
| `number` | The place of the length in the swim, from 1 |
| `lap_number` | The place of its lap in the activity's laps, from 1; `null` when the device recorded no laps |
| `duration` | Seconds of the length; `null` for anyone but the owner when the activity hides pace or speed |
| `strokes` | Strokes of the length; `null` when the device counted none, as in a drill, and for anyone but the owner when the activity hides cadence |
| `swim_stroke` | The stroke swum |

An activity whose owner hides laps hides its lengths too.

Activities stored before v2027.1 start without any of this. A background step that runs after the first start of v2027.1, with the API open, reads each original FIT file the server kept of a pool swim and stores its lengths and these fields. `updated_at` moves and `version` stays, so `GET /sync` returns the activity again.

## Climbs

`GET /activities/{activity_id}/climbs` returns the climbs of a climbing activity, each a route or a boulder problem tried once, in start order. They are read from a .fit file that records them; an activity without any answers an empty page. The detail read carries the first page in `climbs`.

| Field | Meaning |
| ----- | ------- |
| `start_time` | When the climb started; `null` when the owner hides the start time from you |
| `duration` | Seconds on the climb |
| `grade_scale` | The scale of the grade: `yds`, `uiaa`, `french`, `british_adjectival`, `british_technical`, `ewbank`, `brazilian`, `saxon`, `vermin`, `font`, `dankyu` or `yds_pm` |
| `grade` | The grade as climbers write it (`V5`, `6a+`) |
| `grade_rank` | The place of the grade in its scale, higher for harder. Compare ranks of the same `grade_scale` only |
| `completed` | Whether the climb was completed |
| `sent` | Whether the device marked the climb as sent |
| `falls` | Falls during the climb |

Every field but `id` and `activity_id` can be `null`, which means the device did not record it: a `completed` of `null` is not a failed climb. An activity whose owner hides workout sets and steps hides its climbs too.

## Activity types and sports

Three vocabularies name activities, and they do not all mean the same thing:

- **Activity type**: one of the 53 keys of `GET /activities/types` (`run`, `trail_run`, `ride`, `alpine_ski`, `surf`, ...). Activities, the activity list filter `type` and the summaries use it.
- **Stats sport**: a group of activity types. The keys of the stats response (`GET /users/{user_id}/activities/stats`) are the activity type key when a sport is one type (`rowing`, `snowboard`, `windsurf`, `stand_up_paddling`, `surf`, `kayaking`, `sailing`, `snow_shoeing`, `inline_skating`, `kitesurf`) and a group otherwise: `run` (run, trail run, virtual run, track run, treadmill), `bike` (every ride), `swim` (lap and open water), `walk` (walk and indoor walk), `hike` (hike and mountaineering), `snow_ski` (alpine and nordic ski) and `climbing` (rock climbing, indoor climbing and bouldering). Types that belong to no sport count under `other`.
- **Goal activity type**: `run`, `bike`, `swim`, `walk`, `strength` or `cardio`, the sports a goal can target. A goal's `run`, `bike` and `swim` count the same types as the stats sport of that name. `walk` is wider: a walking goal also counts hiking, mountaineering and snowshoeing. `strength` and `cardio` have no stats sport; they count strength training and workouts, and cardio training, crossfit, HIIT and jump rope.

So `run`, `bike`, `swim` and `walk` mean a group of types in the stats and in the goals, while the activity type `run` is only plain running.

## Activity text

An activity's `description` and `private_notes` are stored sanitized: HTML outside a small set of formatting tags is removed and the rest is kept as written, so `->`, `&` and a Markdown quote's `>` come back as they were sent. A `<` or `&` that an HTML parser would read as markup stays escaped (`&lt;`, `&amp;`). The text is Markdown that can hold HTML, so a client that turns it into HTML must sanitize the result. Each holds at most 2500 characters after sanitizing. A `PATCH /activities/{activity_id}` whose `description` or `private_notes` is longer than that once sanitized is refused with `422`, even when the text sent is within 2500 characters.

## Multisport activities

A multisport activity, such as a triathlon, is stored as one activity of type `multisport` and its legs: ordinary activities (swim, transition, bike, transition, run) whose `parent_activity_id` is the id of the multisport activity. Every other activity has `parent_activity_id` `null`, and a leg of a leg does not exist. `parent_activity_id` is read-only: no request carries it. The multisport activity holds the sums of its legs and has no streams, laps, sets, workout steps or gear of its own.

An upload, a Garmin Connect sync or a bulk import of a FIT file the device recorded as one multisport activity creates the multisport activity and all its legs together, or none of them. The legs are named for their sport (`Run`, `Transition`, ...), take the multisport activity's privacy, and the multisport activity's map thumbnail and location come from its legs. The owner gets one new-activity notification, for the multisport activity. A Garmin Connect sync lists a multisport activity once, so it syncs as one multisport activity with its legs, and each leg takes its own Garmin Connect gear (the multisport activity has none); a leg without gear takes the owner's default gear for its sport. A Strava export lists such a file once per leg; it imports once, under the listing whose start is the first leg's, and that listing's name, description and photos go to the multisport activity. When the owner already has activities of some legs' efforts stored on their own (a Strava ride), each of them becomes its leg, with its own `id`, a new `version` and its `parent_activity_id`, and the multisport activity and every leg take the most private combination of their privacy and the owner's defaults; the legs the owner did not have are created.

- **Lists show the multisport activity, not its legs.** `GET /activities`, `GET /users/{user_id}/activities`, `GET /activities/feed`, their `total` and the profile overview count, the name search and `GET /activities/types` leave the legs out, so a triathlon counts once. A list filtered by `gear_id` holds the legs on that gear, since a multisport activity carries no gear. `GET /activities/{activity_id}` and the routes under it read a leg like any activity, under the leg's own visibility, and `GET /sync` carries every leg with its `parent_activity_id`.
- **Sums run over the legs.** The stats, the summaries, the goals and the gear usage add up distance, time, calories and elevation over the legs and never over the multisport activity, so nothing is counted twice. A leg counts as an activity of its own sport in per-type and per-sport counts (a run leg is a run), the activity count of a summary without a type filter counts the multisport activity once, and a summary filtered to `multisport` adds up the multisport activities and not their legs.
- **The legs have a route.** `GET /activities/{activity_id}/legs` and `GET /public/activities/{activity_id}/legs` return a page of the multisport activity's legs, earliest start first, as the list rows `GET /activities` returns, masked for the caller the same way; the page size is that of a child collection (200 by default). Like the other child collections they answer an empty page (`200`, `total` `0`) for an activity that has no legs, and `404` for an activity that does not exist or is not visible to the caller. The `legs` of `GET /activities/{activity_id}/detail` and of the public detail is the first page of the same list, empty for any other activity. A leg whose data comes only from Strava is listed, and counted in `total`, only for its owner, as every such activity is visible only to its owner, and the multisport activity's map thumbnail leaves its route out for everyone.
- **A client cannot set `multisport`.** `PATCH /activities/{activity_id}` with `activity_type` `multisport` is `422`.
- **The type and gear of a multisport activity are its legs'.** `PATCH` with `activity_type` or `gear_ids` on a multisport activity is `409`. Name, description and notes edit as usual, and each leg keeps its own type, gear, name and notes.
- **Each leg is left out of the thresholds on its own.** `PATCH` with `excluded_from_thresholds` on a multisport activity is `409`; set it on the legs. See [Detected values](training.md#detected-values).
- **Privacy belongs to the multisport activity.** `visibility`, `is_hidden` and every `hide_*` field of a leg are those of its parent: a `PATCH` that sets one on a leg is `409`. Setting one on the multisport activity gives the same values to every leg in the same transaction: each leg that changed gets a new `version` and `ETag`, and an `activity.updated` event. `PATCH /activities` with a `visibility` (the bulk edit) changes the legs of every multisport activity it changes and never a leg by itself.
- **A leg is deleted with its multisport activity.** `DELETE /activities/{activity_id}` on a leg is `409`. On the multisport activity it deletes the legs too, and `GET /sync` lists a deletion for the multisport activity and for each leg.

## Trim window

A trimmed activity keeps only the stretch of its recording between `trim_start_ms` and `trim_end_ms`: the first and last sample offsets to keep, in milliseconds measured from the recording's start. Both are `null` for an activity that is not trimmed. Every read of an activity's samples serves the kept stretch, so its streams, its heart rate zones and its exported file are those of the kept samples. The served offsets and the served distance count from the first kept sample, so a trimmed activity's series starts at 0 like any other.

`start_time` is served as the instant of that first kept sample, never as the recording's own start: `start_time` plus a served offset is when the sample was recorded. `end_time` is the kept stretch's end. The row keeps the instant the recording began, so clearing the window serves that start again. Neither field is set by an activity edit: `PATCH /activities/{activity_id}` refuses both.

A trim rewrites what the activity says about itself from the samples it keeps — its totals, its calories, its route — and its laps with it: a lap the stretch cuts into keeps its start and takes the values of the samples left inside it, and a lap wholly outside is dropped. That is the one thing a clear cannot undo. Clearing the window reads the activity's own values from every sample again, but leaves the lap rows as the trim wrote them, since a lap's start is the one thing samples cannot speak for.

A trimmed activity is not recomputed from its source: a better source of the same effort is recorded as a source and its file kept, and an upgrade that re-analyses activities leaves it alone, so its values stay those of the stretch. Clearing the window recomputes them from every sample that comes back.

## Calories

An activity's `calories` are kilocalories, and `calories_method` says where they came from: `recorded` (the file, Strava or the athlete who entered it), or an estimate the server made because the source recorded none, from `power`, `heart_rate` or `met` (the activity type's metabolic equivalent). Both are `null` when the activity has no calories. An estimate uses the owner's weight, birthdate and sex, so it changes when they change: the server writes it again, `updated_at` moves and `version` stays, as for any value the server computes. A multisport activity's calories are the sum of its legs', and its `calories_method` is the least direct of theirs (`recorded`, then `power`, `heart_rate` and `met`). Show an estimate as one, for example with "≈". Neither field can be set by a client.

`hide_calories` hides `calories` and `calories_method` from everyone but the owner, in the activity, its laps (`total_calories`), the list sort and the stats of the owner's profile. An estimate gives away what it was worked out from, so `hide_power` hides one made from `power` and `hide_hr` one made from `heart_rate` in the same places. A multisport activity's sum is hidden when any of its legs' calories could be such an estimate: with `hide_power` unless its `calories_method` is `recorded`, and with `hide_hr` when it is `heart_rate` or `met`. The owner's default for new activities is `hide_activity_calories` in `/profile/privacy`; it is `false`.

## Cadence

`hide_cadence` hides more than the cadence itself from everyone but the owner, because these give it away: `total_cycles` in the activity and its laps, and a lap's `avg_step_length`, `avg_vertical_oscillation` and `avg_vertical_ratio`.

## Heart-rate source

An activity's `heart_rate_source` says which heart-rate sensors its FIT file names: `external` (a sensor paired with the recording device), `wrist` (the device's own optical sensor alone) or `mixed` (an external sensor for part of the file and the device's own sensor alone for another part). It is what the file names, not where each heartbeat was read from: a file that names a paired sensor throughout is `external`, even when it also names the device's own sensor. It is `null` when the activity has no heart rate, when the file names no heart-rate sensor, and when the source cannot say, such as a TCX or GPX file or Strava; `null` means unknown, never `wrist`. The value is that of the whole file, so a multisport activity and the legs its file creates carry the same one when they have a heart rate; a leg that was already stored on its own can keep the one it had. `hide_hr` hides it from everyone but the owner, with `average_hr` and `max_hr`. It is read-only: an edit that names it is refused, and only the restore of a profile archive brings a stored one back.

Activities stored before v2027.1 start with `null`. A background step that runs after the first start of v2027.1, with the API open, reads each original FIT file the server kept and stores the source it names, on its activity and on the legs of a multisport activity that have no file of their own. `updated_at` moves and `version` stays, as for any value the server computes, so `GET /sync` returns the activity again. An activity with no original FIT file kept, or whose file cannot be read or names no heart-rate sensor, stays `null`, with its `updated_at` unchanged.

## Units and money

- **A measurement states its unit** in the field description of the OpenAPI document: meters for distance and elevation, seconds for time, meters per second for speed, seconds per meter for pace, watts for power, beats per minute for heart rate. Where the name can carry the unit it does (`weight_kg`, `amount_ml`, `total_sleep_seconds`, `body_fat_percent`).
- **A gear's distances are meters.** `initial_distance` (the distance the gear had before it was tracked) uses the same unit as `total_distance`, which includes it. A component's `expected_usage` is the wear threshold in meters of activity distance for a distance-tracked gear and in seconds of activity time for a time-tracked one (racquets).
- **A price is a decimal string.** `purchase_value` of a gear or a component, and the gear's `total_components_cost`, are strings with two decimals such as `"129.90"`, in the owner's `currency` user setting; the API does not convert between currencies. A JSON number (`129.9`) or a string with another shape (`"129.9"`, `"129,90"`) is refused with `422`.

## Goals

A goal's target (`goal_calories`, `goal_activities_number`, `goal_distance`, `goal_elevation`, `goal_duration`) must be above zero: `0` is refused with `422`. The progress of a goal (`GET /profile/goals/results`) names its period with `start_date` and `end_date`, which are dates (`YYYY-MM-DD`), and its `percentage_completed` is a whole number, rounded down, that is `100` only when the target is reached.
