# Training

How to read and write an athlete's training thresholds and zones, how Endurain picks the value in force on a day, and how to read the athlete's training load. [Training load](#training-load) is further down. All paths are under `/api/v1`. The exact schemas are in the [API reference](api-reference.md).

## Training thresholds

### What a threshold is

A threshold is a physiological value that marks a limit of the athlete's effort, recorded per sport and dated. Endurain keeps six. The athlete enters them, and Endurain also detects four of them from the athlete's activities (see [Detected values](#detected-values)).

| `metric` | Meaning | Unit | `sport` it allows |
| -------- | ------- | ---- | ----------------- |
| `max_hr` | Maximum heart rate | bpm | `null` (all sports) or any sport |
| `resting_hr` | Resting heart rate | bpm | `null` only |
| `threshold_hr` | Lactate threshold heart rate | bpm | `null` or any sport |
| `ftp` | Functional threshold power | watts | `bike` or `run`; `null` is refused |
| `threshold_pace` | Threshold pace | seconds per kilometer | `run` only; `null` is refused |
| `css` | Critical swim speed, as a pace | seconds per 100 meters | `swim` only |

- **Values are whole numbers.** Convert a pace given in miles to seconds per kilometer and round it to the nearest second.
- **`sport` is one of** `run`, `bike`, `swim`, `walk`, `hike`, `rowing`, `snow_ski`, `snowboard`, `windsurf`, `stand_up_paddling`, `surf`, `kayaking`, `sailing`, `snow_shoeing`, `inline_skating`, `climbing` and `kitesurf`. `null` means all sports.
- **A `metric` recorded for a `sport` it does not allow is `422`.** For example `ftp` for `swim` or `rowing`, and `threshold_pace` for `bike`.
- **A value has a start date.** `effective_from` is the first day the value applies, as a local date `YYYY-MM-DD`. It is not in the future: a date after the athlete's own today is `400`, on create and on a `PATCH` that moves it. A date before 1900 or more than a day ahead of UTC is `422`.
- **One value per day.** An athlete has one value for each `metric`, `sport` and `effective_from`. A second one is `409`.

| `metric` | Lowest | Highest |
| -------- | ------ | ------- |
| `max_hr` | 30 | 250 |
| `resting_hr` | 20 | 150 |
| `threshold_hr` | 30 | 250 |
| `ftp` | 1 | 2500 |
| `threshold_pace` | 60 (1:00 per km) | 1800 (30:00 per km) |
| `css` | 30 (0:30 per 100 m) | 600 (10:00 per 100 m) |

### Routes

All routes act on the signed-in athlete's own values. They need `training:read` to read and `training:write` to change; see [Scopes](#scopes).

| Method and path | Purpose | Success |
| --------------- | ------- | ------- |
| `GET /training/thresholds` | List the recorded values, a page at a time. `metric` keeps one metric. | `200` |
| `POST /training/thresholds` | Record a value. Takes an [`Idempotency-Key`](idempotency.md). | `201` |
| `GET /training/thresholds/{threshold_id}` | Read one value. | `200` |
| `PATCH /training/thresholds/{threshold_id}` | Change `value` or `effective_from`. Needs `If-Match`. | `200` |
| `DELETE /training/thresholds/{threshold_id}` | Delete a value. Needs `If-Match`. | `204` |
| `GET /training/thresholds/effective` | The value in force for each metric, and where it came from. | `200` |

A detected value is listed and read like an entered one, but it cannot be changed or deleted; see [Detected values](#detected-values). Another athlete's value is `404`. A body field the server owns (`id`, `user_id`, `version`) is `422`.

#### List

`GET /training/thresholds?metric=ftp` answers a page, as other collections do (see [Data conventions](data-conventions.md)). The values are ordered by metric, then by sport with all sports first, then newest `effective_from` first. An unknown `metric` is `422`.

Each value carries two members that say where it came from.

| Member | Meaning |
| ------ | ------- |
| `source` | `entered` for a value the athlete recorded, `detected` for a value Endurain detected from an activity. |
| `activity_id` | The activity a detected value came from, or `null` for an entered value. |

`value` is the value as it was entered or detected on `effective_from`. For a detected `max_hr` or `threshold_hr`, the value in force later is lower: read it from [`/effective`](#effective-values).

```json
{
  "items": [
    {
      "id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
      "user_id": "0b1f4c52-8a3e-4d6b-9f2a-1c5d7e9a3b64",
      "metric": "ftp",
      "sport": "bike",
      "value": 250,
      "effective_from": "2026-03-01",
      "source": "entered",
      "activity_id": null,
      "version": 1
    }
  ],
  "total": 1,
  "page": 1,
  "num_records": 25,
  "next": null
}
```

#### Create

```http
POST /api/v1/training/thresholds
Content-Type: application/json
```

```json
{
  "metric": "ftp",
  "sport": "bike",
  "value": 250,
  "effective_from": "2026-03-01"
}
```

The answer is `201` with the value as in the list, a `Location` header and an `ETag`. `sport` may be left out, which means all sports.

- **An invalid create is `422`.** That covers a sport the metric does not allow, a value outside its bounds, an unknown metric or sport, a non-integer value and a field the request may not carry.
- **A date in the future is `400`.**
- **A value already recorded** for the same `metric`, `sport` and `effective_from` is `409`. Change that one with `PATCH`.
- **The body does not accept `source` or `activity_id`.** A value created through the API is always `entered`; either member in a request is `422`.

#### Change

`PATCH` changes `value`, `effective_from` or both. The metric and the sport cannot change, because that is a different threshold: delete the value and record a new one. Send the `ETag` you read as `If-Match`.

```http
PATCH /api/v1/training/thresholds/7c9e6679-7425-40de-944b-e07fc1f90ae7
If-Match: "1"
Content-Type: application/json
```

```json
{ "value": 255 }
```

The answer is `200` with the value, its new `version` and the new `ETag`.

- **A missing `If-Match` is `428`.** A stale one is `412`. `*` is never accepted. See [Errors, concurrency and rate limits](errors-and-limits.md).
- **A value outside the bounds of the stored metric is `400`.** The body has no `metric`, so the server checks the value against the one stored.
- **A date in the future is `400`.** A new date that another value of the same metric and sport already has is `409`.
- **A field set to `null` is `422`.** Leave a field out to keep it.
- **A detected value is `409`.** Only entered values can be changed.

`DELETE` also needs `If-Match`: missing is `428` and stale is `412`. A detected value is `409`.

#### Effective values

`GET /training/thresholds/effective` answers the value in force for every metric on a date and sport. It takes two optional query parameters.

| Parameter | Meaning |
| --------- | ------- |
| `sport` | The sport to look up. Without it, the values for all sports. |
| `date` | The local date, as `YYYY-MM-DD`. Without it, the athlete's today. A date after today is `400`. |

```json
{
  "date": "2026-04-12",
  "sport": "bike",
  "max_hr": { "value": 188.0, "source": "entered", "as_of": "2026-01-10" },
  "resting_hr": { "value": 51.5, "source": "measured", "as_of": "2026-04-11" },
  "threshold_hr": { "value": 170.98275154004105, "source": "detected", "as_of": "2026-04-02" },
  "ftp": { "value": 250.0, "source": "entered", "as_of": "2026-03-01" },
  "threshold_pace": null,
  "css": null
}
```

A metric with no known value is `null`. `value` is a number that can have a fraction, because a measured resting heart rate can end in `.5` and a detected `max_hr` or `threshold_hr` is lowered for the time since it was measured (above, 171 bpm ten days earlier). It is not rounded: round it for display. This route has a rate limit of its own; see [Errors, concurrency and rate limits](errors-and-limits.md).

### How the value in force is chosen

Endurain tries three steps in order and returns the first value it finds.

1. **Recorded.** The value the athlete entered or Endurain detected. `source` is `entered` or `detected` and `as_of` is its `effective_from`. A detected `max_hr` or `threshold_hr` is lowered for the days from `as_of` to the date asked, by 0.7 bpm a year for 190 bpm and in proportion for other values; a date before `as_of` gets it unchanged. An entered value is returned as it is.
2. **Measured.** Only for `resting_hr`. The median resting heart rate of the athlete's sleep records from the 14 days up to and including the date, counting only the nights that have one. It needs at least 3 such nights. `source` is `measured` and `as_of` is the latest night counted. The median is not rounded: 50 and 53 give 51.5.
3. **Estimated.** Only for `max_hr`. 220 minus the athlete's age in completed years on the date asked, not today. It needs a birthdate. `source` is `estimated` and `as_of` is the date asked.

`threshold_hr`, `ftp`, `threshold_pace` and `css` stop after step 1. A recorded value always wins. The measured or estimated value applies only while the athlete has no recorded value, entered or detected, in scope.

#### Which recorded value applies

For a metric, sport and date, the first of these that has a value applies. Entered and detected values count alike, with one exception below. When no sport is given, only the values for all sports count, so only steps 2 and 4 apply.

1. **In force for the sport.** The value for the sport with the latest `effective_from` on or before the date.
2. **In force for all sports.** The value for all sports with the latest `effective_from` on or before the date.
3. **Before the first value for the sport.** The value for the sport with the earliest `effective_from`.
4. **Before the first value for all sports.** The value for all sports with the earliest `effective_from`. A value entered today then still holds for older activities.

A value for a sport never changes the value that was in force on dates before it. If there is no recorded value at all, the measured or estimated value above follows.

**Entered wins.** A detected value for a sport does not count on a date once the athlete has an entered value for all sports in force on that date (an `effective_from` on or before it). Take a detected `threshold_hr` for `run` from March and an entered `threshold_hr` for all sports from June: a run in June uses the entered value, and a run in April still uses the detected one.

### Detected values

Endurain detects a value from the athlete's activities in the background and records it with `source` `detected` and the `activity_id` of the activity that set it. This is what it detects.

| `metric` | `sport` | Rule |
| -------- | ------- | ---- |
| `max_hr` | `null` | The best mean heart rate over 5 seconds, from every activity except a multisport transition. Before the first value for all sports, entered or detected, takes effect, recorded only above the `220 - age` estimate on its day when the athlete has a birthdate |
| `threshold_hr` | `run`, `bike` | The higher of the best 60-minute mean heart rate and 95 % of the best 20-minute one, except from an activity whose `activity_type` is `trail_run` |
| `ftp` | `bike`, `run` | The higher of the best 60-minute normalized power and 95 % of the best 20-minute mean power |
| `threshold_pace` | `run` | The pace at the `threshold_hr` in force for `run`, deduced from the `run` and `track_run` activities of the last 90 days that are not legs of a multisport activity, or the best 45-minute mean pace of a `run` or `track_run` that day when it is faster. Without enough data, the best 45-minute mean pace, except from an activity whose `activity_type` is `trail_run` |

- **`ftp` only gets better by itself.** A new detected value is recorded only when it beats the value in force on its day, entered or detected.
- **`threshold_pace` is deduced from the heart rate and can get slower.** On a day with a `run` or `track_run` activity whose samples give a speed at each heart rate, and which is not a leg of a multisport activity (its `parent_activity_id` is `null`), Endurain adds up the time and the grade-adjusted distance at each bpm over those activities of the 90 days ending that day. Once one of them has the `heart_rate_source` `external`, only those that do count. It fits a line of speed against heart rate, weighted by time, on the bpm from 30 below to 5 above the threshold heart rate in force for `run` on that day (entered or detected, resolved as in [effective values](#effective-values)), and reads the pace at that threshold heart rate. The pace of the day is recorded when it is at least 2 seconds per kilometer from the detected one in force, faster or slower, with the `activity_id` of an activity of that day. A deduced pace outside the bounds above counts as missing data.
- **A faster 45 minutes takes the place of the deduced `threshold_pace`.** On a day when a pace can be deduced, the best 45-minute mean pace of a `run` or `track_run` of that day, with or without a heart rate, is the pace of the day when it is faster than the deduced one, and `activity_id` is that activity. It is not grade-adjusted. It is recorded under the same conditions: at least 2 seconds per kilometer from the detected value in force, and faster than the entered one. A day whose only activities have no speed at each heart rate records nothing unless its 45 minutes are faster than the deduced pace. The next day with a run that has one goes back to the deduced pace, so the value can get slower again, unless the athlete entered a pace that the deduced one does not beat: the last value then stays until they enter another. A leg of a multisport activity counts here; `treadmill_run`, `virtual_run` and `trail_run` do not.
- **Without enough data, `threshold_pace` is the best 45 minutes alone.** A line needs a threshold heart rate for `run`, at least 8 bpm held 120 seconds or more each, at least 60 minutes on those bpm, at least 20 minutes from 10 bpm below the threshold heart rate to 5 above it, and a speed that rises with the heart rate. While one is missing, or when the deduced pace is outside the bounds above, the best 45-minute mean pace of the day is recorded instead, `treadmill_run` and `virtual_run` included, and only when it is faster than the value in force. An athlete who stops running for long therefore keeps the last pace until a faster one.
- **A heart rate is confirmed by another activity.** A `max_hr` or `threshold_hr` counts only when another activity, of an earlier day, gave a value within 3 bpm of it for the same metric and sport, from a source at least as high. An activity whose [`heart_rate_source`](data-conventions.md#heart-rate-source) is `external` ranks above every other, and `wrist`, `mixed` and `null` rank the same. Of each day, only the highest value of each of these two ranks counts for a metric and sport, both to be recorded and to confirm one of a later day, whether or not it is itself confirmed.
- **A confirmed heart rate replaces the detected one in force by rank.** At the same rank, when it is above the value in force lowered to its day, so a detected heart rate can be lower than the one before it. From an `external` source over another, when it is at least 90 % of that lowered value. From another source over an `external` one, never.
- **The 3 bpm, the 90 % and the 0.7 bpm a year are chosen values,** and so are the numbers of the `threshold_pace` rule. They can change. Read the value in force from `/effective` instead of computing it.
- **What every detected value shares.** There is at most one per metric, sport and day. A window never spans a pause, a heart rate of 0 is a dropout, and a value outside the bounds above is ignored. `resting_hr` and `css` are never detected.
- **A client cannot change a detected value.** `PATCH` and `DELETE` answer `409` with `urn:endurain:error:conflict`. Record an entered value instead.
- **An entered value resets the baseline.** The baseline of a sport is its latest value, entered or detected, or the latest entered value for all sports only when the sport has none of its own. The first value detected after an entered baseline must beat it. Every later heart rate must be above it too, and every later `threshold_pace` faster than it, until the athlete enters another for the same metric and sport. An entered value does not decline. Detection does not apply the exception [Entered wins](#which-recorded-value-applies): while an entered value for all sports is in force, a detected value for a sport can be in the list without being in force. An athlete who enters a lower value sees their progression from it detected. No detected value is recorded on the date of an entered value of the same metric and sport. Recording an entered value, or moving its `effective_from`, deletes the detected values on or after its date (for an entered value for all sports, those of every sport), and detection runs again in the background whenever the athlete records, changes or deletes an entered value, which can record detected values after it again. A list read before the change can therefore hold rows that no longer exist.
- **A hidden activity does not count.** Detection leaves out the activities with `is_hidden`, so a value one of them set goes away after a `PATCH` hides it, and comes back after a `PATCH` shows it again.
- **The athlete can leave an activity out.** `PATCH /activities/{activity_id}` with `excluded_from_thresholds` `true` leaves the activity out of the detection of every metric, and `false` counts it again. The values it set follow, as for a hidden activity, but it still counts in the stats and the training load. Only the owner reads the field.
- **Detection is asynchronous.** It runs shortly after an activity is created or a `PATCH` changes its `activity_type`, `is_hidden` or `excluded_from_thresholds`, and a daily pass catches what that missed. A new detected value is not in the answer of the request that imported the activity. A new run can count towards `threshold_pace` only from the daily pass, as the detail of its samples is stored separately.

A detected value can be replaced or deleted as the activities change, so keep its `id` only for as long as it is in a list.

## Zones

A set of zones is the athlete's choice of a method and the edges between the zones, for one kind of zones and one sport. The edges are whole percentages of a threshold, so the zones follow the thresholds in force on each day. The time an activity spent in its zones is in its [streams](health-and-streams.md#zones).

| `kind` | `method` | Edges are a percentage of | `sport` it allows | Edge bounds |
| ------ | -------- | ------------------------- | ----------------- | ----------- |
| `heart_rate` | `percent_max_hr` | `max_hr` | `null` or any sport | 1 to 100 |
| `heart_rate` | `percent_hrr` | heart-rate reserve: `resting_hr` plus that share of (`max_hr` minus `resting_hr`) | `null` or any sport | 1 to 100 |
| `heart_rate` | `percent_threshold_hr` | `threshold_hr` | `null` or any sport | 1 to 300 |
| `power` | `percent_ftp` | `ftp` | `null`, `bike` or `run` | 1 to 300 |
| `pace` | `percent_threshold_pace` | `threshold_pace`, as a time per kilometer | `run` only; `null` is refused | 1 to 300 |
| `pace` | `percent_css` | `css`, as a time per 100 meters | `swim` only | 1 to 300 |

- **An athlete has one set per `kind` and `sport`.** `sport` is `null` for all sports.
- **`edges_percent` has 2 to 9 whole numbers**, so 3 to 10 zones. The edges of the heart-rate and power methods strictly increase. The edges of the pace methods strictly decrease, because they are percentages of a pace (a time): a harder zone has a smaller percentage, so zone 1 is always the easiest. X % of a pace is not X % of a speed.
- **A value on an edge goes to the harder zone.** An edge is the easiest whole percentage of the harder zone.
- **Which set applies to a sport.** The set for the sport, else for heart rate and power the set for all sports, else the default for the sport. A pace set never falls back to all sports. Without a set:

| `kind` | Default | `edges_percent` | `sport` it applies to | Source |
| ------ | ------- | --------------- | --------------------- | ------ |
| `heart_rate` | `percent_max_hr` | 60, 70, 80, 90 | `null` and every sport | Garmin and Polar |
| `power` | `percent_ftp` | 56, 76, 91, 106, 121, 151 | `bike` only | Coggan |
| `power` | `percent_ftp` | 80, 90, 100, 115 | `run` only | Stryd |
| `pace` | `percent_threshold_pace` | 129, 113, 105, 100, 96, 89 | `run` only | Friel |

There is no default power for `swim`, the other sports or `null`, and no default pace for `swim`, the other sports or `null`. The `run` power default is read from the athlete's `run` FTP, so a run FTP of 300 W gives `edges` 240, 270, 300 and 345.

- **A method whose threshold is unknown on the day gives no zones.** Endurain never falls back to another method. For `percent_hrr` the resting heart rate is the one in force, else the one measured from sleep in the 14 nights before (see [How the value in force is chosen](#how-the-value-in-force-is-chosen)), so an activity older than the athlete's sleep data can have no heart-rate reserve zones until a resting heart rate is entered.

### Zone routes

All routes act on the signed-in athlete's own sets and need `training:read` to read and `training:write` to change; see [Scopes](#scopes).

| Method and path | Purpose | Success |
| --------------- | ------- | ------- |
| `GET /training/zone-sets` | List the sets, a page at a time. `kind` keeps one kind. | `200` |
| `POST /training/zone-sets` | Save a set. Takes an [`Idempotency-Key`](idempotency.md). | `201` |
| `GET /training/zone-sets/{zone_set_id}` | Read one set. | `200` |
| `PUT /training/zone-sets/{zone_set_id}` | Replace `method` and `edges_percent`. Needs `If-Match`. | `200` |
| `DELETE /training/zone-sets/{zone_set_id}` | Delete a set, so the next one in force applies: the set for all sports, else the default, when there is one. Needs `If-Match`. | `204` |
| `GET /training/zone-sets/effective` | The zones in force for a sport and date. | `200` |

The sets are ordered by `kind`, then by sport with all sports first. An unknown `kind` is `422`. Another athlete's set is `404`. A body field the server owns (`id`, `user_id`, `version`) is `422`.

A set is versioned: a read answers an `ETag`, and `PUT` and `DELETE` need it as `If-Match`. A missing `If-Match` is `428` and a stale one is `412`; `*` is never accepted. See [Errors, concurrency and rate limits](errors-and-limits.md).

```json
{
  "id": "5b0f6c1e-3a77-4a9e-8d14-0e6f2c9b7a31",
  "user_id": "0b1f4c52-8a3e-4d6b-9f2a-1c5d7e9a3b64",
  "kind": "heart_rate",
  "sport": "run",
  "method": "percent_threshold_hr",
  "edges_percent": [85, 90, 95, 100, 103, 107],
  "version": 1
}
```

### Save a set

```http
POST /api/v1/training/zone-sets
Content-Type: application/json
```

```json
{
  "kind": "heart_rate",
  "sport": "run",
  "method": "percent_threshold_hr",
  "edges_percent": [85, 90, 95, 100, 103, 107]
}
```

The answer is `201` with the set, a `Location` header and an `ETag`. `sport` may be left out, which means all sports.

- **An invalid body is `422`.** That covers a method that is not of the kind, a sport the method does not allow, fewer than 2 or more than 9 edges, an edge outside the bounds of the method, edges that do not strictly increase (decrease for a pace method), an edge that is not an integer, an unknown kind, method or sport, and a field the request may not carry.
- **A second set for the same `kind` and `sport` is `409`.** Change the first one with `PUT`.

### Replace a set

`PUT` takes `method` and `edges_percent`, both required, and replaces what the set holds. The `kind` and the `sport` cannot change, because that is a different set: delete it and save a new one. A body with either is `422`. Send the `ETag` you read as `If-Match`.

```http
PUT /api/v1/training/zone-sets/5b0f6c1e-3a77-4a9e-8d14-0e6f2c9b7a31
If-Match: "1"
Content-Type: application/json
```

```json
{
  "method": "percent_threshold_hr",
  "edges_percent": [85, 90, 95, 100, 103, 106]
}
```

The answer is `200` with the set, its new `version` and the new `ETag`.

- **The precondition is checked before the stored `kind` and `sport`.** A stale `If-Match` is `412` whatever method and edges a well-formed body holds. A body that is not well formed is `422` before the precondition is read.
- **A method or edges that do not fit the stored `kind` and `sport` are `400`.** The body has no `kind` or `sport`, so the server checks the same rules against the stored ones. A body that is not well formed (a missing field, an edge that is not an integer, more than 9 edges, an edge outside 1 to 300) is `422`.
- **A field set to `null` is `422`.** Both fields are required.

### Effective zones

`GET /training/zone-sets/effective` answers the zones in force for every kind on a date and sport, as absolute edges. It takes two optional query parameters and has a rate limit of its own; see [Errors, concurrency and rate limits](errors-and-limits.md).

| Parameter | Meaning |
| --------- | ------- |
| `sport` | The sport to look up. Without it, the zones for all sports. An unknown sport is `422`. |
| `date` | The local date, as `YYYY-MM-DD`. Without it, the athlete's today. A date after today is `400`. |

```json
{
  "date": "2026-04-12",
  "sport": "bike",
  "heart_rate": {
    "method": "percent_max_hr",
    "edges_percent": [60, 70, 80, 90],
    "is_default": true,
    "zone_set_id": null,
    "edges": [112.8, 131.6, 150.4, 169.2]
  },
  "power": {
    "method": "percent_ftp",
    "edges_percent": [56, 76, 91, 106, 121, 151],
    "is_default": true,
    "zone_set_id": null,
    "edges": [140.0, 190.0, 227.5, 265.0, 302.5, 377.5]
  },
  "pace": null
}
```

| Member | Meaning |
| ------ | ------- |
| `method`, `edges_percent` | The set in force, or the default. |
| `is_default` | `true` when the athlete has no set in scope and the default applies. |
| `zone_set_id` | The set in force, or `null` for a default. |
| `edges` | The edges between neighbouring zones, ascending, in beats per minute (`heart_rate`), watts (`power`) or meters per second (`pace`). |

- **`edges` is `null`** when a threshold the method needs is unknown on the date: no recorded value and no measured or estimated one. For `run`, an athlete with no threshold pace gets the default `percent_threshold_pace` with `edges` `null`. The `edges_percent` are still returned. A saved `power` set for all sports has `edges` `null` without a `sport`, because an FTP is always for a sport.
- **A kind is `null`** when neither a set nor a default applies: `power` for any sport but `bike` and `run`, and `pace` for any sport but `run`, while the athlete has no set in scope, and both without a `sport`. A saved `power` set for all sports applies to `bike` and `run`.
- **Pace edges are speeds.** The percentages are of a pace, and `edges` is converted to meters per second, so it ascends whatever the method. A pace in seconds per meter is `1 / speed`.

## Scopes

| Scope | Allows |
| ----- | ------ |
| `training:read` | Read the thresholds, the effective values, the zone sets, the effective zones, the training load and its settings |
| `training:write` | Create, change and delete thresholds and zone sets, and change the training load settings |

Every user holds both. An [API key](api-keys.md) holds them only when it was created with them.

## Where thresholds are used

The thresholds in force on an activity's day and sport set the boundaries of its zones, through the athlete's [zones](#zones): the maximum heart rate for the default heart-rate zones, the FTP for the power zones and the threshold pace for the pace zones, a detected heart rate lowered to that day. See [Health data and activity streams](health-and-streams.md#zones). The thresholds in force on an activity's day set its training load; see [Training load](#training-load). A [profile export](../features/export-import.md) carries the thresholds, detected ones too, and the zone sets. An import detects the thresholds again from the activities.

## Training load

Training load measures how hard an activity was against the athlete's thresholds, with 100 for one hour at threshold, and builds the daily load, fitness, fatigue and form from it. The three load routes act on the signed-in athlete only, need `training:read`, are limited like other expensive reads (see [Errors, concurrency and rate limits](errors-and-limits.md)) and set no `ETag`. The load of one activity is computed from the stored activity and the thresholds when asked; the daily series is read from daily loads the server stores and recomputes in the background after a change, so back-dating a threshold changes both answers.

| Method and path | Purpose | Success |
| --------------- | ------- | ------- |
| `GET /training/load` | The daily load, in all and by activity type, fitness, fatigue and form of a window, the load of the last 7 full days and the 4-week trend. | `200` |
| `GET /training/load/activities` | The loads of your activities, a page at a time. | `200` |
| `GET /training/load/activities/{activity_id}` | The load of one activity and how it was computed. | `200` |
| `GET /training/load/settings` | The sports measured by heart rate first. | `200` |
| `PUT /training/load/settings` | Replace them. Needs `If-Match`. | `200` |

### Daily series

`GET /training/load?start_date=2026-03-01&end_date=2026-03-03` answers one entry per local day of the window, oldest first, including days with no activity.

| Parameter | Meaning |
| --------- | ------- |
| `end_date` | Last day, `YYYY-MM-DD`. Without it, the athlete's today. |
| `start_date` | First day. Without it, 89 days before the end, which is a window of 90 days. |

- **The window is refused with `400`** when `end_date` is after the athlete's own today, when it spans more than 1096 days, or when `start_date` alone is after the athlete's today. Given both dates, a `start_date` after the `end_date` is `422`, as on other date ranges (see [Data conventions](data-conventions.md)).

```json
{
  "start_date": "2026-03-01",
  "end_date": "2026-03-03",
  "days": [
    { "date": "2026-03-01", "load": 0.0, "by_type": [], "fitness": 41.2, "fatigue": 35.0, "form": 6.5 },
    {
      "date": "2026-03-02",
      "load": 84.3,
      "by_type": [
        { "activity_type": "run", "load": 60.1 },
        { "activity_type": "strength_training", "load": 24.2 }
      ],
      "fitness": 42.1,
      "fatigue": 41.9,
      "form": 6.2
    },
    {
      "date": "2026-03-03",
      "load": 55.0,
      "by_type": [{ "activity_type": "ride", "load": 55.0 }],
      "fitness": 42.4,
      "fatigue": 43.6,
      "form": 0.2
    }
  ],
  "updating": false,
  "locked_through": null,
  "detail_days": null,
  "week": {
    "detail_locked": false,
    "load": 312.4,
    "change_percent": 8.3,
    "previous_loads": [276.8, 330.5, 241.0, 305.5]
  },
  "trend": { "detail_locked": false, "change_percent": 5.1, "average_load": 42.4 }
}
```

Each entry of `days` has:

| Field | Meaning |
| ----- | ------- |
| `load` | The sum of the loads of the day's activities, by local date, those hidden from everyone (`is_hidden`) excepted. 0 when there are none. |
| `by_type` | The same loads added up by activity type: one entry per type of the day, with its `activity_type` (see [Supported types](supported-types.md)) and its `load`. Each leg of a multisport activity counts under its own type, on its own local date. `[]` when no activity of the day has a load. |
| `fitness` | At the end of the day, an exponentially weighted average of the daily load with a 42-day time constant. |
| `fatigue` | At the end of the day, the same with a 7-day time constant. |
| `form` | The previous day's fitness minus its fatigue. |

All the numbers of a day are rounded to one decimal, each on its own, so the loads of `by_type` can add up to slightly more or less than the `load` of the day: by at most 0.1 per entry. Fitness and fatigue start at 0 the day before the athlete's first activity with a load and run over the whole history, not from the start of the window, so a window carries the values of the full series.

`week` and `trend` are relative to the last day of the window, so to the athlete's today without an `end_date`, and do not depend on `start_date`. They count the loads of every sport. With `detail_locked` `false`, their numbers are:

| Field | Meaning | `null` when |
| ----- | ------- | ----------- |
| `week.load` | The sum of the loads of the 7 days before the last day of the window. | Never; 0 when there are none. |
| `week.change_percent` | The change of `week.load`, in percent, from the average week of the 28 days before those 7 days, or of the days since the first load when there are fewer. | There are fewer than 7 such days, or they have no load. |
| `week.previous_loads` | The load of each of the 4 weeks before those 7 days, oldest first, counting only the weeks that are whole since the first load, so there can be fewer than 4. A week without any load after the first one counts, as 0. | Never; `[]` when no week counts. |
| `trend.change_percent` | The change of the average daily load, in percent, over the 28 days up to the day before the last day of the window. | See below. |
| `trend.average_load` | The average daily load on the last day of the window. | See below. |

The average of `trend` is `fitness` taken over the days since the first load only, without the days before it that count as 0 in `fitness`. The two come together as the history grows: they are about 1 % apart after six months. Both numbers of `trend` are `null` in any of three cases, where E is the last day of the window:

- the first load is less than 42 days before E;
- fewer than 6 of the 42 days from E−42 to E−1 have a load;
- fewer than 6 of the 42 days from E−70 to E−29 have a load, as in the first weeks after a long break.

The numbers of `week` and `trend` are rounded to one decimal too.

`updating` is `true` while the server recomputes the athlete's daily loads after a change of what they read: an activity created, edited in a field a load reads or deleted, a threshold entered or detected, a night's resting heart rate, the birthdate or gender, or the [load settings](#load-settings). The days, `week` and `trend` are then the ones from before the change. The recompute runs in the background, usually within seconds; read the series again until `updating` is `false`. A change that publishes no event, such as a profile import, reaches the series within a day.

`locked_through` is set when the window reaches further back than the days an administrator lets the account see in detail (see [Account limits](api-reference.md#account-limits)). It is the last day left out: `days` starts the day after it, or is empty when the whole window is older. `start_date` and `end_date` stay the window asked for, `detail_days` is how many days back the account sees detail, and the days that are served have the values the whole history gives them. Both are `null` when the whole window is served.

`week` and `trend` follow the same limit, each on its own and whatever the window's `start_date`. One that is withheld has `detail_locked` `true` and all its numbers `null`, `week.load` included:

- `week` is withheld when it reads a day older than the days the account sees in detail. It reads the 7 days and those it compares them with, back to E−35, or to the first load when that is later, and always to E−7.
- `trend` is withheld when the day its numbers compare with, E−29, is older than those days. A `trend` that is `null` for one of the three cases above keeps `detail_locked` `false`, whatever the limit.

Numbers that are served are the same with and without a limit. A short window can have `week` or `trend` withheld while `detail_days` is `null`; `GET /profile/limits` then gives the number of days.

### One activity

`GET /training/load/activities/{activity_id}` answers how the load of one activity was computed.

```json
{
  "activity_id": "2f6c1c0e-5a0b-4f56-a3c4-6d3c0a1f7d10",
  "detail_locked": false,
  "load": 84.3,
  "intensity_factor": 0.92,
  "method": "power",
  "threshold_metric": "ftp",
  "threshold_value": 250.0,
  "threshold_source": "entered",
  "missing_thresholds": []
}
```

| Field | Meaning |
| ----- | ------- |
| `detail_locked` | `true` when the activity is older than the days the account sees in [detail](api-reference.md#account-limits). Every other member is then `null` or empty. |
| `load` | The load, rounded to one decimal; `null` when no method measures it and the activity has no timer time to estimate it from. |
| `intensity_factor` | Intensity as a fraction of the threshold, rounded to two decimals; `null` for the heart-rate method, for an estimated load and when there is no load. |
| `method` | `power`, `swim`, `pace` or `heart_rate` for a measured load, `rpe`, `usual` or `assumed` for an estimated one; `null` when there is no load, and for a multisport activity. |
| `threshold_metric` | The threshold the load was measured against: `ftp`, `css`, `threshold_pace` or `threshold_hr`; `null`, like the two members below, when the load is estimated or there is none. |
| `threshold_value` | That threshold's value on the activity's day, in the unit of its metric (watts, seconds per 100 meters, seconds per kilometer or bpm). A detected `threshold_hr` is lowered to that day as in the [effective values](#effective-values) and not rounded, so it can have a fraction. |
| `threshold_source` | `entered`, `detected`, `measured` or `estimated`, as in the [effective values](#effective-values). |
| `missing_thresholds` | When the load is estimated or `null`, the thresholds that would measure it, in method order, for the methods the activity has data for. Empty otherwise. |

The method is the first of power, swim, pace and heart rate (heart rate first for the sports of the [settings](#load-settings)) whose data the activity has and whose thresholds resolve. Power needs `normalized_power` and a cycling or running activity; swim needs a swimming activity with a distance; pace needs a running activity and a speed; heart rate needs a heart-rate histogram or an average heart rate, and the average does not count when the samples' heart rate was refused, as less than 60 % of the recorded time had a usable reading. When the `max_hr` in force on the activity's day is `entered` or `detected`, the seconds held more than 8 bpm above it are not usable, and heart rate gives no load when less than 60 % of the recorded time is left with a usable reading or when the average heart rate used is above that limit; an `estimated` `max_hr` sets no limit. The limit is applied when the load is read, so a change of `max_hr` can change the `method` of an activity as well as its load. A threshold that resolves but cannot be used, such as a threshold heart rate not above the resting one, is not listed as missing, and the next method is tried. Pace from samples uses the normalized grade-adjusted speed: each moving speed is adjusted for the grade (Minetti et al. 2002), put on a clock of one value per second of moving time, averaged over a rolling 30 seconds, and the 4th root of the mean of the 4th powers of those averages is taken, as for normalized power. Its load lasts the moving time that speed covers, each pause counted up to the pause threshold, not the timer time; a run with less than 30 seconds of moving time, or without samples, uses its distance over its timer time. Every other method except heart rate from samples needs the activity's timer time. Heart rate from samples covers the recorded time instead: the time the samples hold, stops the device records included, each pause counted up to the pause threshold. Recorded time without a usable reading counts at the average load per hour of the rest.

For an activity whose sport has no `threshold_hr` of its own, such as a `walk` when the athlete has one for `run` only, or whose type has no sport, such as `yoga` or `strength_training`, the heart-rate method uses the `threshold_hr` for all sports. When the athlete has none, it uses the highest `threshold_hr` of the sports. Each sport counts with the value that applies to it on the activity's day (see [Which recorded value applies](#which-recorded-value-applies)), so with its earliest one before any is in force, and a detected value is lowered to that day before the values are compared. When several are equally high, the first sport in the list of [`sport` values](#what-a-threshold-is) gives its value. No other threshold is taken from a sport, and a sport with a value of its own never uses the value of another one. `GET /training/thresholds/effective` does not return this value: it answers the values of the sport asked and for all sports only, so its `threshold_hr` is `null` here. Read `threshold_value` for the value the load was measured against.

When none of the four applies, the load is estimated from the timer time, by the first of `rpe`, `usual` and `assumed` that gives one. `rpe` needs the activity's perceived exertion (`workout_rpe`, 10 to 100) and reads the athlete's line of heart-rate load per hour against perceived exertion: a least-squares line over the activities of the 180 days before the activity's day, all sports together, that have a perceived exertion and a heart-rate load computed from their samples (not from their average heart rate), whatever method measured them. It needs at least 10 such activities, more than one level of perceived exertion, a rising line and a positive load per hour at the activity's perceived exertion. The line is read at that perceived exertion even outside the range of the activities that draw it. `usual` is the median load per hour of the athlete's measured activities of the same sport (of the same activity type, for a type without a sport) in the 180 days before the activity's day, times its hours; it needs at least 3 such activities. An estimated load never counts towards `rpe` or `usual`. `assumed` is 50 per hour for running, cycling, swimming and rowing and 20 per hour for anything else. Estimated loads count in the daily series. A client that shows a load should show `method` with it, as an estimate says much less than a measure.

A multisport activity answers the sum of the loads of its legs as `load`, with every other member `null` and `missing_thresholds` empty. A leg answers as any activity.

An activity hidden from everyone (`is_hidden`) answers its load here as any other does. The [daily series](#daily-series) leaves it out, and no `rpe` or `usual` estimate is drawn from it.

- **Another athlete's activity is `404`**, even if it is public or the caller follows its owner, and so is an activity that does not exist.

The load of an activity stored before v2027.1 is computed from its summary until a background step stores the detail of its samples: its heart-rate load then uses the average heart rate and its pace load uses distance over timer time, without the slope adjustment or the normalization. See [Training](../features/training.md#activities-stored-before-v20271).

### Several activities

`GET /training/load/activities?start_date=2026-03-01&end_date=2026-03-31` answers a [page](data-conventions.md) of the loads of the activities that started in those dates, newest first. Read it instead of one request per activity to show the loads of a list.

- **They are the activities `GET /activities` lists for the same dates**, those hidden from everyone included. A multisport activity is one item, on the day it started, and its legs have none.
- **Each item is the answer for [one activity](#one-activity)**, so an activity without a load is listed with `load` `null`, and one older than the days the account sees in detail with `detail_locked` `true`.
- `start_date` and `end_date` are local dates, both included and both optional. `page_number` and `num_records` choose the page, as on other lists.

### Load settings

`GET /training/load/settings` answers the sports the athlete measures by heart rate first, with an `ETag`. Every athlete has settings; the list is empty until they choose a sport.

```json
{ "heart_rate_first_sports": ["run", "bike"], "version": 2 }
```

`PUT /training/load/settings` replaces the list and needs `training:write`. Send the `ETag` you read as `If-Match`.

```http
PUT /api/v1/training/load/settings
If-Match: "2"
Content-Type: application/json
```

```json
{ "heart_rate_first_sports": ["run"] }
```

The answer is `200` with the settings and the new `ETag`. Repeated sports are kept once. The load of an activity is computed when asked, so the change applies to it at once; the daily series answers `updating: true` until its days are recomputed with the new settings.

- **Only `run`, `bike` and `swim` are accepted**, the sports with another method than heart rate. Any other sport, a list of more than 15 entries, a missing list or another field is `422`.
- **A missing `If-Match` is `428`.** A stale one is `412`. See [Errors, concurrency and rate limits](errors-and-limits.md).
