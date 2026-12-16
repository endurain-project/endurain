# Health data and activity streams

How to write health records, how to read the health lists and charts for a date range, and what an activity stream carries. All paths are under `/api/v1`. The exact schemas are in the [API reference](api-reference.md).

## Writing health records

Weight, steps, sleep, water, poop and fasting are written the same way. All paths are under `/health/{metric}`.

- **One record per day** for weight, steps, sleep and water. A `POST` for a day that already has one is `409`, and the day's record is changed with `PATCH /health/{metric}/{id}`. Water does not add to the day: send the new total.
- **A date is not in the future.** A record dated after the athlete's own today is `400`, on create and on a `PATCH` that moves it. A poop or fasting time counts as the day it falls on in the athlete's time zone.
- **`date` may be left out** on weight, steps, sleep and water: the record is for the athlete's today.
- **`source` is read-only.** Every record answers it: `manual` for what a person entered, `garmin` for what the Garmin sync wrote. A request cannot set it.
- **The unit is in the name** of a measurement: mass `_kg`, duration `_seconds`, volume `_ml` and a percentage `_percent`. Counts, scores and rates keep a plain name.

| Metric | Fields with a unit |
| ------ | ------------------ |
| Weight | `weight_kg`, `bone_mass_kg`, `muscle_mass_kg`, `body_fat_percent`, `body_water_percent` |
| Sleep | `total_sleep_seconds` and the other `*_seconds` durations, `avg_spo2_percent`, `lowest_spo2_percent`, `highest_spo2_percent` |
| Water | `amount_ml` |
| Fasting | `target_duration_seconds`, `actual_duration_seconds` |
| Targets (`/health/targets`) | `weight_kg`, `sleep_seconds`, `fasting_seconds`, `water_ml`; `steps` and `poop_count` are counts |

A profile export writes these names.

## Health lists and charts

Weight, steps, sleep, water, poop and fasting each have a list (`GET /health/{metric}`) and, except for fasting, a chart (`GET /health/{metric}/chart`; sleep also has `GET /health/sleep/chart/resting-heart-rate`). They take the same window parameters.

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
- **The sleep list leaves out the sleep stages.** A night in `GET /health/sleep` has every field of the record except `sleep_stages`, and `has_sleep_stages` says whether it has any. `GET /health/sleep/{health_sleep_id}` returns the night with its stages; read it before editing them. A night holds at most 1440 stages, one per minute of a day; more is `422`.
- **The sleep list can keep only the nights with a resting heart rate.** `GET /health/sleep?has_resting_heart_rate=true` returns those nights, and `false` the nights without one; the `total` counts the same nights.
- **A chart is aggregated.** It answers with a `bucket` (`day`, `week` or `month`, the finest that keeps it to 366 points) and one point per bucket that holds a value, so a long range stays small.

## Activity streams

`GET /activities/{activity_id}/streams` returns the activity's streams as one object, and the public activity has the same route under `/public`. The samples sit on one timeline: `offsets_ms` holds each sample's time in milliseconds from the start of the activity, and every other field is a list with one value per sample, in the same order.

| Field | Holds | Unit |
| ----- | ----- | ---- |
| `offsets_ms` | Each sample's time from the activity start | milliseconds |
| `latitude`, `longitude` | The position | decimal degrees |
| `elevation` | Elevation | meters |
| `heart_rate` | Heart rate | beats per minute |
| `power` | Power | watts |
| `cadence` | Cadence | rpm (spm for running, walking, hiking and snowshoeing) |
| `speed` | Speed | m/s |
| `pace` | Pace, derived from `speed` | s/m; `null` where the speed is not above 0 |
| `temperature` | Temperature | degrees Celsius |
| `distance` | Distance from the activity start, from 0 up to the activity's `distance` | meters |
| `heart_rate_zones` | Time in each heart-rate zone | see below |

- **A channel is `null`** when the activity has none or hides it from the viewer: the list is not there, and the field is `null`. Inside a list, a value is `null` where a sample has none, such as a heart-rate dropout. The position is `null` as a pair. The owner hides the map, heart rate, power, cadence and elevation one by one, and the speed and pace together, since each gives the other away: hiding either one nulls both, and `distance` with them, whose change over the offsets is the speed; the same holds for the activity's `average_speed`, `max_speed` and `pace` and for its laps' speed and pace fields. The temperature is never hidden. `distance` is also `null` for an activity that covers none, and for one whose distance per sample is not known: an activity without its original file whose source sent none, such as one synced from Strava before v0.22.
- **`hide_start_time` removes nothing from the streams.** `offsets_ms` counts from the start and shows only the duration, which the activity shows anyway. The route and its other values are served as the other flags allow.
- **An activity with no samples** answers `200` with an empty `offsets_ms` and every channel `null`. An activity that does not exist, or that you may not read, is `404` with `urn:endurain:error:not-found`, the same answer for both.
- **`max_points` reduces a long activity.** An integer from 2 to 10000. When the activity has more samples, its time from the first to the last sample is split into `max_points` equal buckets, and each bucket that holds a sample becomes one: its offset is the mean of the offsets (a whole number of milliseconds) and a channel is the mean of its values that exist (`null` when none does). A pause leaves empty buckets, so fewer samples can come back. The position is averaged over the samples that have both coordinates, and `pace` comes from the bucket's mean speed. Omitted, it is 10000, except on `GET /public/activities/{activity_id}/streams`, where an omitted `max_points` is 2000, so no response carries every sample of a very long activity. A value out of range is `422`.
- **`heart_rate_zones` always counts every sample**, whatever `max_points` says, and is computed when you ask. The zone boundaries are 60, 70, 80 and 90 % of the owner's maximum heart rate in force on the activity's day and sport, from [training thresholds](training.md), which falls back to 220 minus the owner's age on that day. Each zone has `time_seconds`, the time spent in the zone, and `percent`, its share of the recorded heart-rate time. A sample counts the time it holds until the next one, at most the pause threshold, so a pause does not inflate a zone; a heart rate of `0` is a dropout and adds no time. It is `null` when no zone holds any time, when the owner's maximum heart rate is unknown, and when the heart rate is hidden from you.

## Activity heatmap

`GET /activities/heatmap` adds up the routes of your own activities into a density grid for one map view, so a client can draw where you have been and how often. It needs the `activities:read` scope and reads only the caller's activities: no route shows another user's heatmap.

Query parameters:

| Parameter | Holds | Bounds |
| --------- | ----- | ------ |
| `zoom` | The map zoom of the view, Web Mercator with 256-pixel tiles | 0 to 19 |
| `west`, `east` | The western and eastern edges of the view | -180 to 180 degrees, `east` greater than `west` |
| `south`, `north` | The southern and northern edges of the view | -85.0511 to 85.0511 degrees, `north` greater than `south` |
| `type` | Optional, repeatable: keep these activity types | the keys of `GET /activities/types` |
| `start_date`, `end_date` | Optional inclusive range of local dates | `YYYY-MM-DD` |

The answer:

| Field | Holds |
| ----- | ----- |
| `zoom` | The zoom asked for |
| `cell_size_px` | The side of one cell, in screen pixels at `zoom`: 8 up to zoom 16, then 16, 32 and 64 at zooms 17, 18 and 19 |
| `max_count` | The largest `count` among the cells; `0` when there are none |
| `bounds` | `south`, `west`, `north` and `east` in degrees: the box holding every matching route, whatever the view; `null` when no matching activity has a route |
| `cells` | One entry per cell of the view with a route through it: the `latitude` and `longitude` of its centre in degrees, and `count` |

- **A cell counts activities, not points.** `count` is the number of your activities with a route through the cell. An activity that passes a cell several times, such as an out-and-back run, counts once, and a slow or densely recorded activity weighs no more than a fast one.
- **Cells stop shrinking at zoom 16.** A cell is then about 19 m wide at the equator and 10 m at 60 degrees of latitude, about as fine as GPS positions are. Above it the answer holds the cells of zoom 16, so scale what you draw by `cell_size_px`.
- **The grid is the map's own.** Cells are aligned with the map tiles of `zoom`, so a cell stays where it is when the map pans, and a client can cache by tile. A cell the view cuts at its edge is returned and counted whole.
- **Which activities count.** Your activities whose samples have a position, with the legs of a multisport activity counted one by one. Hidden activities and virtual ones (`virtual_run`, `virtual_ride`) never count, whatever the filters ask. A `type` keeps an activity of that type and every leg of a multisport activity of that type, so `type=ride` counts the bike leg of a triathlon. `start_date` and `end_date` are evaluated in each activity's own time zone, as in the activity list.
- **Visibility and hide settings do not apply**, because only you read your own heatmap: a private activity, or one whose map is hidden from others, counts.
- **A view cannot cross the antimeridian.** Split it in two, or clamp it to 180 degrees.
- **A view is at most 8192 by 8192 screen pixels at its zoom.** A larger view, edges in the wrong order, or a value out of range is `422`.
- **It is limited to 60 requests per minute**, a [rate limit](errors-and-limits.md) of its own. Fetch a view larger than the screen, fetch again only when the map leaves it, and wait for `Retry-After` on a `429`.
- **The heatmap is complete when the API opens after an upgrade from v0.21**, as the recompute of the stored activities builds it (see [Changes from v0.21 to v0.22](changes-v0.21-to-v0.22.md)). On an install that ran a v0.22 beta, a background data migration builds what the activities stored by the beta add to the heatmap; until it has visited an activity, that activity adds nothing.

## Activity tracks

`GET /activities/tracks` lists the caller's own activity tracks, newest first, simplified for drawing many on one map, as `{"items": [...], "num_records": <int>, "next_cursor": <string or null>}`. Send the `next_cursor` of a slice as `cursor` to get the following one, and read on until it is `null` to draw them all. The cursor is opaque and names the last activity a slice covered, so a track computed or an activity recorded between two requests does not shift or repeat any track, and the response has no total. Each item has:

| Field | Meaning |
| ----- | ------- |
| `activity_id` | The activity. |
| `activity_type` | The activity's type, as in [Supported types](supported-types.md). |
| `name` | The activity's name. |
| `distance` | The activity's distance in metres. |
| `total_timer_time` | The activity's moving time in seconds. |
| `started_at`, `ended_at` | When the activity started and ended, UTC instants. |
| `start_date`, `end_date` | The local dates it started and ended on, in the activity's own timezone. |
| `track` | The activity's own GPS route as an [encoded polyline](https://developers.google.com/maps/documentation/utilities/polylinealgorithm) with five decimals; `null` for a multisport activity, which its legs draw. |
| `legs` | Every leg of a multisport activity, in start order, each with its `activity_type` and its `track`, encoded the same way, or `null` for a leg without GPS; empty for any other activity. |

- **Only your own activities.** The route needs `activities:read`, and no other user's track is ever listed.
- **Simplified to within 10 metres.** The track keeps only the points it needs to stay within 10 metres of the recorded route, so it suits an overview, not a measurement. Read the activity's streams for every recorded position.
- **Some activities have no track.** An activity without GPS and a virtual activity (its positions describe a platform's synthetic route) are left out. An activity you hide from others is listed, since the tracks are yours alone.
- **A multisport activity is one item, drawn by its legs.** It holds no samples of its own: its `activity_type` is `multisport`, its `track` is `null`, and its `legs` list every leg with the leg's own type, so a client can count each leg in its sport, a pool swim or a transition without GPS included. It is listed when at least one leg has a track. A leg is never an item of its own.
- **A slice counts activities, not tracks.** `num_records` (1 to 200, default 25) is how many of your activities a slice covers, a multisport activity with its legs counting as one, and one without a track has no item, so a slice can hold fewer items than that, even none, and still carry a `next_cursor`. Keep following it.
- **Existing activities fill in after an upgrade.** An activity stored before v0.22 gets its track when the upgrade's reprocess reaches it, and the tracks of other activities stored before this route existed are computed in the background, so they can appear over the first minutes after an upgrade.
