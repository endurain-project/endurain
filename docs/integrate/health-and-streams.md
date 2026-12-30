# Health data and activity streams

How to write health records, how to read the health lists and charts for a date range, and what an activity stream carries. All paths are under `/api/v1`. The exact schemas are in the [API reference](api-reference.md).

## Writing health records

Weight, steps, sleep, water, poop and fasting are written the same way. All paths are under `/health/{metric}`.

- **One record per day and data source** for weight, steps, sleep and water (see [Data sources](#data-sources)). A `POST` for a day your source already has is `409`, and the record is changed with `PATCH /health/{metric}/{id}`. Water does not add to the day: send your source's new total.
- **A date is not in the future.** A record dated after the athlete's own today is `400`, on create and on a `PATCH` that moves it. A poop or fasting time counts as the day it falls on in the athlete's time zone.
- **`date` may be left out** on weight, steps, sleep and water: the record is for the athlete's today. A weight read back always has its `date`.
- **`source` is read-only.** Every record answers it: `manual` for what a person entered, the provider's name (such as `garmin`) for what a provider's sync wrote and, for weight, steps, sleep and water, `client` for what an app or an API key wrote. A request cannot set it. A new provider adds a value, so show one you do not know as it is.
- **The unit is in the name** of a measurement: mass `_kg`, duration `_seconds`, volume `_ml` and a percentage `_percent`. Counts, scores and rates keep a plain name.

| Metric | Fields with a unit |
| ------ | ------------------ |
| Weight | `weight_kg`, `bone_mass_kg`, `muscle_mass_kg`, `body_fat_percent`, `body_water_percent` |
| Sleep | `total_sleep_seconds` and the other `*_seconds` durations, `avg_spo2_percent`, `lowest_spo2_percent`, `highest_spo2_percent`, `overnight_hrv_ms` (rMSSD), `overnight_hrv_sdnn_ms` (SDNN), `avg_skin_temp_celsius` |
| Water | `amount_ml` |
| Fasting | `target_duration_seconds`, `actual_duration_seconds` |
| Targets (`/health/targets`) | `weight_kg`, `sleep_seconds`, `fasting_seconds`, `water_ml`; `steps` and `poop_count` are counts |

A profile export writes these names.

### What each value means

Send a value only when it has this meaning, and leave the field out otherwise. The provider syncs follow the same table.

| Value | Meaning |
| ----- | ------- |
| `date` of a sleep record | The local date on which the sleep ended |
| `sleep_start_time_gmt`, `sleep_end_time_gmt` | The instant, with a UTC offset |
| `sleep_start_time_local`, `sleep_end_time_local` | The clock time where the person slept, without an offset. On a night across time zones the end can be before the start; send both GMT times with it, or it is refused |
| `total_sleep_seconds` | Time asleep in the main sleep, without awake time and naps |
| `sleep_stages` | `deep`, `light`, `rem` and `awake`. Apple's "core" sleep is `light`. A source that detects no stages sends the total and no stages |
| `resting_heart_rate` | The device's resting heart rate for that day or night, in beats per minute |
| `overnight_hrv_ms` | The average rMSSD of the night, or of the part of it the device measures, in milliseconds |
| `overnight_hrv_sdnn_ms` | The same as SDNN, for a source that has no rMSSD, such as Apple Health. Never convert one into the other |
| `avg_respiration`, `lowest_respiration`, `highest_respiration` | Breaths per minute during sleep, with one decimal |
| `avg_spo2_percent` | Average oxygen saturation during sleep, with one decimal |
| `avg_skin_temp_deviation` | The difference from the source's own baseline, in degrees Celsius |
| `avg_skin_temp_celsius` | The skin temperature itself during sleep, in degrees Celsius. A source that has both sends both |
| `sleep_score_origin` | Read-only. Whose the sleep scores are: `provider`, the source of the record, or `endurain`. `null` without a score |
| `steps`, `weight_kg`, `amount_ml` | The day's total, the weight measured, and the day's total |

**Sleep scores.** An app or an API key that sends `sleep_score_overall` keeps the scores it sends. Without one, Endurain works them out when the night has a `total_sleep_seconds`.

## Data sources

A day can have weight, steps, sleep and water from several places: the user, a provider such as Garmin Connect, an app the user signed in to and an API key. Each of them is a data source, each keeps its own record of the day, and none overwrites another's. Poop and fasting have no data sources.

**The source follows the credential.** You never name it in a request:

| Credential | The record belongs to |
| ---------- | --------------------- |
| A session of Endurain's web app, or one that [names no app](authentication.md#naming-your-app) | the user's `manual` source |
| A session of the Endurain mobile app | the user's `manual` source, and the app's own `client` source for what it [imports](#importing-a-batch) |
| A session of any other app | that app's own `client` source, the same one on every phone and after every sign-in |
| An API key | that key's own `client` source |
| A provider's sync | the user's `provider` source for that provider |

A `client` source is created with the first record it writes. The server keeps no list of apps: [name your app](authentication.md#naming-your-app) when you sign in and it has a source. Two builds of an app with different ids are two apps with a source each, so give every build the same `app_id`. Gadgetbridge is the exception: all its versions share one source, under `nodomain.freeyourgadget.gadgetbridge`.

A data source has a `kind` (`manual`, `provider` or `client`) and says whose it is:

| Member | Set on | Holds |
| ------ | ------ | ----- |
| `provider` | A `provider` source | The provider's name, such as `garmin` |
| `app_id` | A `client` source of an app | The app's id |
| `app_name` | A `client` source | The name the app gave itself, which the server does not verify; for an API key, the name the key had when the source was created. `null` when it gave none |
| `api_key_id` | A `client` source of an API key | The key, or `null` once it is deleted |
| `name` | A `client` source | The user's own label, `null` until they set one. Show it first, then `app_name`, with the `app_id` beside a name you do not know |
| `origin_app`, `origin_name` | A `client` source that relays another app's data | The app the data was read from |

- **Every weight, steps, sleep and water record carries `data_source_id`**, next to `source`.
- **A user has at most 40 `client` sources.** A write that needs one more is `409` with `urn:endurain:error:health-data-source-limit` and stores nothing. The sources that exist go on working.
- **A conflict is within a source.** A `POST /health/{metric}` for a date your source already has is `409`; another source's record of that date does not matter.
- **You edit only your own source's records.** `PATCH /health/{metric}/{id}` on another source's record is `403`: `POST` a record of your own for the day instead. `DELETE` works on any of the user's records.

`GET /health/{metric}` lists every record, so a date can appear more than once. `GET /health/{metric}/days` lists one item per day, `{"date": ..., "records": [...]}`, with the record used for the day first; it takes the same window parameters, and its `total` counts days.

### Importing a batch

`POST /health/import` (`health:write`) stores up to 31 days of sleep, steps, weight and water in one request. Use it to sync what a phone or a watch holds; the single-record routes are for one entry at a time.

```json
{
  "origin_app": "com.example.ring",
  "origin_name": "Example Ring",
  "sleep": [{ "date": "2026-12-20", "total_sleep_seconds": 27000, "resting_heart_rate": 52 }],
  "steps": [{ "date": "2026-12-20", "steps": 8200 }]
}
```

- **It writes as your app or API key**, never as `manual`. Endurain's web app and a session that names no app are `403` with `urn:endurain:error:app-identity-required`: ask the user to sign in again with an `app_id`.
- **Send the same day again to update it.** The fields you send replace the stored ones and the fields you leave out stay, so repeating a batch is safe. It takes no `If-Match`: of two batches, the last one received wins.
- **All or nothing.** One record that cannot be stored refuses the batch. A day in the future, a day before the earliest one the account can import, or a night that contradicts itself or, with only some fields sent, the stored one is `400`, and its `record` member names the first one found, such as `{"kind": "sleep", "date": "2026-12-20"}`: leave it out and send the rest again. A field that is missing, unknown or out of range, a night that starts after it ends, or a second record of a kind for one day, is `422`.
- **How far back.** As far as a provider's date-range sync: from 2000-01-01, or fewer days for an account that [may not import in bulk](api-reference.md#account-limits).
- **`origin_app` names the app the data was read from**, as a package name or a bundle id, when you relay it for another, for example from Health Connect or Apple Health. `origin_name` is its readable name. Each origin has a data source of its own, so send one batch per origin. The records of an origin are changed only by importing them again, not with `PATCH`.
- **The answer is `200` with counts**: `created`, `updated` and `unchanged` for each kind. It holds no stored value.

### Which source a day uses

The user has an order of data sources for each metric. The first source in the order that has a record for a day gives that day's value in the dashboard, in the chart and as the first record of `/health/{metric}/days`. The whole record is used, never a mix: a night whose first source has no resting heart rate has none, even if another source measured it. Calorie estimates read the weight used, and the training load and thresholds read the resting heart rate of the night used. By default the order is `manual`, then the `provider` sources, then the `client` sources, each oldest first. The order applies to past days too, and changing it changes no record, so `GET /sync` reports nothing.

| Route | Does | Scope |
| ----- | ---- | ----- |
| `GET /health/data-sources` | Lists the user's data sources, oldest first | `health:read` |
| `GET /health/data-sources/{data_source_id}` | Reads one, with its `ETag` | `health:read` |
| `PATCH /health/data-sources/{data_source_id}` | Changes the `name` or `api_key_id` of a `client` source, with `If-Match` | `health:write` |
| `GET /health/data-sources/priorities` | Lists the order for every metric | `health:read` |
| `GET /health/data-sources/priorities/{metric}` | Reads the order for one metric, with its `ETag` | `health:read` |
| `PUT /health/data-sources/priorities/{metric}` | Replaces it with `{"data_source_ids": [...]}`, with `If-Match` | `health:write` |

- **A source outlives its key.** Deleting an API key keeps the source and its records, with `api_key_id: null`. When you replace a key, set the new one's id as the source's `api_key_id` before it writes its first record, and it goes on writing to the same source. A key that already wrote has a source of its own, whose records stay there.
- **A key writes with one source**, and one more for each origin it relays. Setting a key that another source of the same origin has moves it.
- **An app's source has no key.** Its `name` can be changed; an `api_key_id` is `400`.
- **A source left out of a `PUT` is still used**, after the ones you named, in the default order. The answer lists them all.

!!! warning "An app or a bridge that wrote health records before v2027.1"
    Weight, steps, sleep and water an app or an API key wrote before v2027.1 are stored as `manual`, because the writer was not recorded. A key, or an app whose session has an `app_id`, can no longer `PATCH` them (`403`), only delete them. A native app that signs in with SSO can have an `app_id` without sending one, because its [redirect address](authentication.md#naming-your-app) gives it. What the app or the key writes from now on forms its own source, and `manual` comes first by default, so an old record hides the new one on the same day. Delete the old records of those days, or have the user move the source above **Entered in Endurain** under **Health → Sources**.

## Health lists and charts

Weight, steps, sleep, water, poop and fasting each have a list (`GET /health/{metric}`) and, except for fasting, a chart (`GET /health/{metric}/chart`; sleep also has `GET /health/sleep/chart/resting-heart-rate` and `GET /health/sleep/chart/overnight-hrv`). They take the same window parameters.

| Parameter | Meaning |
| --------- | ------- |
| `interval` | A window that looks back from today: `last_7_days`, `last_30_days`, `last_90_days`, `last_year` or `all_time`. A list without it returns every record. A chart without it uses `last_7_days`. |
| `start_date` | The first day to include, as `YYYY-MM-DD`. |
| `end_date` | The last day to include, as `YYYY-MM-DD`. |

- **Both dates are inclusive.** `start_date=2025-03-01&end_date=2025-03-01` is that one day.
- **One date leaves the other side open.** With only `start_date` the window runs to the newest record, and with only `end_date` it starts at the oldest.
- **A date replaces `interval`.** When either date is given, `interval` is ignored: it always looks back from today, so combining it with a past range would leave nothing.
- **A start after the end is refused** with `422`, whose `errors` name `end_date`.
- **Without any of the three parameters nothing changes.** A list returns every record and a chart covers the last 7 days.
- **Days are the athlete's own.** Poop records belong to the day they happened in the user's time zone. Fasting sessions belong to the day they started on in the user's time zone.
- **A list's `total` counts the window**, not only the records on the page.
- **The weight, steps, sleep and water lists can hold several records of one day**, one per [data source](#data-sources). `GET /health/{metric}/days` groups them by day, and the charts count one per day.
- **The sleep list leaves out the sleep stages.** A night in `GET /health/sleep` has every field of the record except `sleep_stages`, and `has_sleep_stages` says whether it has any. `GET /health/sleep/{health_sleep_id}` returns the night with its stages; read it before editing them. A night holds at most 1440 stages, one per minute of a day; more is `422`.
- **The sleep list can keep only the nights with a resting heart rate or an overnight HRV.** `GET /health/sleep?has_resting_heart_rate=true` returns those nights, and `false` the nights without one; the `total` counts the same nights. `has_overnight_hrv` does the same for the nights with an `overnight_hrv_ms`, and with both filters a night must match both. On `GET /health/sleep/days` the filters look at the night used for each day.
- **A chart is aggregated.** It answers with a `bucket` (`day`, `week` or `month`, the finest that keeps it to 366 points) and one point per bucket that holds a value, so a long range stays small.

## The daily dashboard

`GET /health/stats/daily` answers the athlete's today in one read: the night's sleep, today's steps, water and bowel movements, the running fast and the latest weight. `date` is the day it is of, today in the timezone of the athlete's profile, which can differ from the day on the device. A metric without data is `null`. The weight is the latest on or before today, so it carries the `date` it was measured on. `targets` is `null` unless the caller holds `health-targets:read`.

## Activity streams

`GET /activities/{activity_id}/streams` returns the activity's streams as one object, and the public activity has the same route under `/public`. The samples sit on one timeline: `offsets_ms` holds each sample's time in milliseconds from the start of the activity, and every other field is a list with one value per sample, in the same order.

| Field | Holds | Unit |
| ----- | ----- | ---- |
| `offsets_ms` | Each sample's time from the activity start | milliseconds |
| `latitude`, `longitude` | The position | decimal degrees |
| `elevation` | Elevation | meters |
| `heart_rate` | Heart rate | beats per minute |
| `power` | Power | watts |
| `cadence` | Cadence | rpm (spm for running, walking, hiking, mountaineering and snowshoeing) |
| `speed` | Speed | m/s |
| `pace` | Pace, derived from `speed` | s/m; `null` where the speed is not above 0 |
| `temperature` | Temperature | degrees Celsius |
| `distance` | Distance from the activity start, from 0 up to the activity's `distance` | meters |
| `heart_rate_zones` | Time in each heart-rate zone | see [Zones](#zones) |
| `power_zones` | Time in each power zone | see [Zones](#zones) |
| `pace_zones` | Time in each pace zone, binned by `speed` | see [Zones](#zones) |
| `decoupling_percent` | Aerobic decoupling of a long, steady effort | percent; see [Aerobic decoupling](#aerobic-decoupling) |

- **A channel is `null`** when the activity has none or hides it from the viewer: the list is not there, and the field is `null`. Inside a list, a value is `null` where a sample has none, such as a heart-rate dropout. The position is `null` as a pair. The owner hides the map, heart rate, power, cadence and elevation one by one, and the speed and pace together, since each gives the other away: hiding either one nulls both, and `distance` with them, whose change over the offsets is the speed; the same holds for the activity's `average_speed`, `max_speed` and `pace` and for its laps' speed and pace fields. The temperature is never hidden. `distance` is also `null` for an activity that covers none, and for one whose distance per sample is not known: an activity without its original file whose source sent none, such as one synced from Strava before v0.22.
- **`hide_start_time` removes nothing from the streams.** `offsets_ms` counts from the start and shows only the duration, which the activity shows anyway. The route and its other values are served as the other flags allow.
- **An activity with no samples** answers `200` with an empty `offsets_ms` and every channel `null`. An activity that does not exist, or that you may not read, is `404` with `urn:endurain:error:not-found`, the same answer for both.
- **An activity can be locked.** With `detail_locked` `true`, the activity is older than the days an administrator lets its owner's account see in detail (see [Account limits](api-reference.md#account-limits)), and it is answered as one with no samples. Otherwise `detail_locked` is `false`.
- **`max_points` reduces a long activity.** An integer from 2 to 10000. When the activity has more samples, its time from the first to the last sample is split into `max_points` equal buckets, and each bucket that holds a sample becomes one: its offset is the mean of the offsets (a whole number of milliseconds) and a channel is the mean of its values that exist (`null` when none does). A pause leaves empty buckets, so fewer samples can come back. The position is averaged over the samples that have both coordinates, and `pace` comes from the bucket's mean speed. Omitted, it is 10000, except on `GET /public/activities/{activity_id}/streams`, where an omitted `max_points` is 2000, so no response carries every sample of a very long activity. A value out of range is `422`.
### Zones

`heart_rate_zones`, `power_zones` and `pace_zones` have the same shape: `null`, or an object with the `method` the edges were read with and the `zones`, from the easiest to the hardest.

```json
{
  "method": "percent_max_hr",
  "zones": [
    { "zone": 1, "low": null, "high": 114.0, "time_seconds": 312, "percent": 8.4 },
    { "zone": 2, "low": 114.0, "high": 133.0, "time_seconds": 1480, "percent": 39.9 },
    { "zone": 3, "low": 133.0, "high": 152.0, "time_seconds": 1210, "percent": 32.6 },
    { "zone": 4, "low": 152.0, "high": 171.0, "time_seconds": 590, "percent": 15.9 },
    { "zone": 5, "low": 171.0, "high": null, "time_seconds": 118, "percent": 3.2 }
  ]
}
```

| Member | Holds |
| ------ | ----- |
| `method` | How the edges were read: `percent_max_hr`, `percent_hrr`, `percent_threshold_hr`, `percent_ftp`, `percent_threshold_pace` or `percent_css`. See [Zones](training.md#zones). |
| `zones` | 3 to 10 entries, one per zone, easiest first. |
| `zone` | The position, counting from 1. It is a position, not a measurement: Friel's zones 5a, 5b and 5c are 5, 6 and 7. |
| `low` | The lower bound of the zone, inclusive; `null` for zone 1, and in every zone when the caller is not the owner. |
| `high` | The upper bound of the zone, exclusive; `null` for the last zone, and in every zone when the caller is not the owner. |
| `time_seconds` | The time spent in the zone, in whole seconds. |
| `percent` | The share of the counted time spent in the zone, 0 to 100, two decimals. |

- **Only the owner gets the bounds.** Any other caller, a follower or an unauthenticated reader of a public activity, gets `method`, `zone`, `time_seconds` and `percent`, with `low` and `high` `null` in every zone, because the bounds would reveal the owner's thresholds, which only the owner can read.
- **The unit of `low` and `high` follows the channel:** beats per minute for `heart_rate_zones`, watts for `power_zones`, metres per second for `pace_zones`. The bounds are numbers, not display strings. They are the edges applied to the thresholds in force on the activity's day, so they are not whole numbers in general; a value equal to a bound is in the zone that starts there.
- **Pace bounds are speeds, ascending.** `pace_zones` bins the `speed` channel, so `low` is below `high` in every zone and zone 1 is the slowest. Convert a bound to a pace as `1 / speed` seconds per metre, for example `1000 / speed` seconds per kilometre.
- **Zones are computed when you ask and always count every sample**, whatever `max_points` says. They are never stored, so they follow a threshold or a set of zones the owner changes, also for old activities. The edges are the owner's set of zones for the activity's sport, else for all sports (heart rate and power), else the default, applied to the thresholds in force on the activity's day and sport; see [Zones](training.md#zones) and [Training thresholds](training.md#how-the-value-in-force-is-chosen).
- **What counts.** A sample counts the time it holds until the next one, at most the pause threshold of its own channel, so a pause does not inflate a zone. A `null` value is another channel's sample. A heart rate of `0` is a dropout and adds no time. A power of `0` counts, in zone 1. A speed of `0` adds no time, as `pace` is `null` there.
- **A kind is `null`** when no zone holds any time, when the activity has no such channel, when a threshold the method needs is unknown on the day (no other method is used instead), when the owner has no set and there is no default (power zones for any sport but cycling and running, pace zones for any sport but running), and when the channel is hidden from you. Heart-rate zones follow `hide_hr`, power zones `hide_power`, and pace zones `hide_speed` and `hide_pace`, either of which hides them. The owner always reads their own.

### Aerobic decoupling

`decoupling_percent` is the share of its output per heartbeat that an effort lost from its first half to its second, in percent with two decimals: `(first - second) / first * 100`, where each half is its normalized output over its average heart rate. It is negative when the second half gave more. The output is the power, or for a run without power the speed adjusted for the slope.

- **It is `null`** when the activity has no heart rate or no such output, when less than 60 minutes with both remain after the first 10, or when the effort is uneven: its normalized output is more than 1.10 times the average. See [how it is computed](../features/activities.md#aerobic-decoupling-and-efficiency).
- **It is `null` for a caller other than the owner** when the owner hides a channel it is made from: the heart rate or the power, or for a run without power the heart rate, the speed, the pace or the elevation.
- **It always counts every sample**, whatever `max_points` says, and is never stored.

## Activity heatmap

`GET /activities/heatmap` adds up activity routes into a density grid for one map view, so a client can draw which places are visited and how often. It needs the `activities:read` scope. It adds up the caller's own activities, and with `scope=visible` also the ones of other users whose map the caller may see. The answer never says whose activities a cell counts, and no route shows the heatmap of one other user.

Query parameters:

| Parameter | Holds | Bounds |
| --------- | ----- | ------ |
| `zoom` | The map zoom of the view, Web Mercator with 256-pixel tiles | 0 to 19 |
| `west`, `east` | The western and eastern edges of the view | -180 to 180 degrees, `east` greater than `west` |
| `south`, `north` | The southern and northern edges of the view | -85.0511 to 85.0511 degrees, `north` greater than `south` |
| `scope` | Optional: whose activities count | `mine` (default) or `visible` |
| `type` | Optional, repeatable: keep these activity types | the [supported types](supported-types.md); `GET /activities/types` lists the ones the caller has recorded |
| `start_date`, `end_date` | Optional inclusive range of local dates | `YYYY-MM-DD` |

The answer:

| Field | Holds |
| ----- | ----- |
| `zoom` | The zoom asked for |
| `cell_size_px` | The side of one cell, in screen pixels at `zoom`: 8 up to zoom 16, then 16, 32 and 64 at zooms 17, 18 and 19 |
| `max_count` | The largest `count` among the cells; `0` when there are none |
| `bounds` | `south`, `west`, `north` and `east` in degrees: the box holding every matching route, whatever the view; `null` when no matching activity has a route |
| `cells` | One entry per cell of the view with a route through it: the `latitude` and `longitude` of its centre in degrees, and `count` |

- **A cell counts activities, not points.** `count` is the number of activities with a route through the cell. An activity that passes a cell several times, such as an out-and-back run, counts once, and a slow or densely recorded activity weighs no more than a fast one.
- **Cells stop shrinking at zoom 16.** A cell is then about 19 m wide at the equator and 10 m at 60 degrees of latitude, about as fine as GPS positions are. Above it the answer holds the cells of zoom 16, so scale what you draw by `cell_size_px`.
- **The grid is the map's own.** Cells are aligned with the map tiles of `zoom`, so a cell stays where it is when the map pans, and a client can cache by tile. A cell the view cuts at its edge is returned and counted whole.
- **Which activities count.** The activities of the `scope` whose samples have a position, with the legs of a multisport activity counted one by one. Hidden activities and virtual ones (`virtual_run`, `virtual_ride`) never count, whatever the filters ask. A `type` keeps an activity of that type and every leg of a multisport activity of that type, so `type=ride` counts the bike leg of a triathlon. `start_date` and `end_date` are evaluated in each activity's own time zone, as in the activity list.
- **Your own activities always count in full.** Visibility and hide settings do not apply to them, in either scope: a private activity of yours, or one whose map is hidden from others, counts.
- **Another user's activity counts only in `visible`, and only if you may see its map.** It is public, or followers-only and you are an accepted follower; its map is not hidden (`hide_map`); its data is not live Strava data; and its owner is active and approved. With `start_date` or `end_date`, one whose start time is hidden (`hide_start_time`) is left out too, as the range would give the date away.
- **A view cannot cross the antimeridian.** Split it in two, or clamp it to 180 degrees.
- **A view is at most 8192 by 8192 screen pixels at its zoom.** A larger view, edges in the wrong order, or a value out of range is `422`.
- **It is limited to 60 requests per minute**, a [rate limit](errors-and-limits.md) of its own. Fetch a view larger than the screen, fetch again only when the map leaves it, and wait for `Retry-After` on a `429`.

## Activity tracks

`GET /activities/tracks` lists the caller's own activity tracks, newest first, simplified for drawing many on one map, as `{"items": [...], "num_records": <int>, "next_cursor": <string or null>, "detail_days": <int or null>}`. Send the `next_cursor` of a slice as `cursor` to get the following one, and read on until it is `null` to draw them all. The cursor is opaque and names the last activity a slice covered, so a track computed or an activity recorded between two requests does not shift or repeat any track, and the response has no total. Each item has:

| Field | Meaning |
| ----- | ------- |
| `activity_id` | The activity. |
| `activity_type` | The activity's type, as in [Supported types](supported-types.md). |
| `name` | The activity's name. |
| `distance` | The activity's distance in metres. |
| `total_timer_time` | The activity's moving time in seconds. |
| `started_at`, `ended_at` | When the activity started and ended, UTC instants. |
| `start_date`, `end_date` | The local dates it started and ended on, in the activity's own timezone. |
| `track` | The activity's own GPS route as an [encoded polyline](https://developers.google.com/maps/documentation/utilities/polylinealgorithm) with five decimals; `null` for a multisport activity, which its legs draw, and while `detail_locked` is `true`. |
| `detail_locked` | `true` when the activity is older than the days the account sees in [detail](api-reference.md#account-limits). Its `track` and that of each leg are then `null`. |
| `legs` | Every leg of a multisport activity, in start order, each with its `activity_type` and its `track`, encoded the same way, or `null` for a leg without GPS; empty for any other activity. |

- **Only your own activities.** The route needs `activities:read`, and no other user's track is ever listed.
- **Simplified to within 10 metres.** The track keeps only the points it needs to stay within 10 metres of the recorded route, so it suits an overview, not a measurement. Read the activity's streams for every recorded position.
- **Some activities have no track.** An activity without GPS and a virtual activity (its positions describe a platform's synthetic route) are left out. An activity you hide from others is listed, since the tracks are yours alone.
- **A multisport activity is one item, drawn by its legs.** It holds no samples of its own: its `activity_type` is `multisport`, its `track` is `null`, and its `legs` list every leg with the leg's own type, so a client can count each leg in its sport, a pool swim or a transition without GPS included. It is listed when at least one leg has a track. A leg is never an item of its own.
- **An account whose detail is limited** has `detail_days`, the number of days back that its tracks are served; it is `null` without a limit. An older activity stays in the list with its name, distance, moving time and dates, as long as it has a track to withhold.
- **A slice counts activities, not tracks.** `num_records` (1 to 200, default 25) is how many of your activities a slice covers, a multisport activity with its legs counting as one, and one without a track has no item, so a slice can hold fewer items than that, even none, and still carry a `next_cursor`. Keep following it.
- **Existing activities fill in after an upgrade.** The tracks of activities stored before this route existed are computed in the background, so they can appear over the first minutes after an upgrade.
