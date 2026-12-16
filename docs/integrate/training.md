# Training

How to read and write an athlete's training thresholds, how Endurain picks the value in force on a day, and how to read the athlete's training load. [Training load](#training-load) is further down. All paths are under `/api/v1`. The exact schemas are in the [API reference](api-reference.md).

## Training thresholds

### What a threshold is

A threshold is a physiological value that marks a limit of the athlete's effort, recorded per sport and dated. Endurain keeps six.

| `metric` | Meaning | Unit | `sport` it allows |
| -------- | ------- | ---- | ----------------- |
| `max_hr` | Maximum heart rate | bpm | `null` (all sports) or any sport |
| `resting_hr` | Resting heart rate | bpm | `null` only |
| `threshold_hr` | Lactate threshold heart rate | bpm | `null` or any sport |
| `ftp` | Functional threshold power | watts | any sport; `null` is refused |
| `threshold_pace` | Threshold pace | seconds per kilometer | any sport except `swim`; `null` is refused |
| `css` | Critical swim speed, as a pace | seconds per 100 meters | `swim` only |

- **Values are whole numbers.** Convert a pace given in miles to seconds per kilometer and round it to the nearest second.
- **`sport` is one of** `run`, `bike`, `swim`, `walk`, `hike`, `rowing`, `snow_ski`, `snowboard`, `windsurf`, `stand_up_paddling`, `surf`, `kayaking`, `sailing`, `snow_shoeing` and `inline_skating`. `null` means all sports.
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

Another athlete's value is `404`. A body field the server owns (`id`, `user_id`, `version`) is `422`.

#### List

`GET /training/thresholds?metric=ftp` answers a page, as other collections do (see [Data conventions](data-conventions.md)). The values are ordered by metric, then by sport with all sports first, then newest `effective_from` first. An unknown `metric` is `422`.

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

`DELETE` also needs `If-Match`: missing is `428` and stale is `412`.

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
  "threshold_hr": null,
  "ftp": { "value": 250.0, "source": "entered", "as_of": "2026-03-01" },
  "threshold_pace": null,
  "css": null
}
```

A metric with no known value is `null`. `value` is a number that can have a fraction, because a measured resting heart rate can end in `.5`. This route has a rate limit of its own; see [Errors, concurrency and rate limits](errors-and-limits.md).

### How the value in force is chosen

Endurain tries three steps in order and returns the first value it finds.

1. **Entered.** The value the athlete recorded. `source` is `entered` and `as_of` is its `effective_from`.
2. **Measured.** Only for `resting_hr`. The median resting heart rate of the athlete's sleep records from the 14 days up to and including the date, counting only the nights that have one. It needs at least 3 such nights. `source` is `measured` and `as_of` is the latest night counted. The median is not rounded: 50 and 53 give 51.5.
3. **Estimated.** Only for `max_hr`. 220 minus the athlete's age in completed years on the date asked, not today. It needs a birthdate. `source` is `estimated` and `as_of` is the date asked.

`threshold_hr`, `ftp`, `threshold_pace` and `css` stop after step 1. An entered value always wins. To go back to the measured or estimated value, delete the entered rows.

#### Which entered value applies

For a metric, sport and date, the first of these that has a value applies. When no sport is given, only the values for all sports count, so only steps 2 and 4 apply.

1. **In force for the sport.** The value for the sport with the latest `effective_from` on or before the date.
2. **In force for all sports.** The value for all sports with the latest `effective_from` on or before the date.
3. **Before the first value for the sport.** The value for the sport with the earliest `effective_from`.
4. **Before the first value for all sports.** The value for all sports with the earliest `effective_from`. A value entered today then still holds for older activities.

A value for a sport never changes the value that was in force on dates before it. If there is no entered value at all, the measured or estimated value above follows.

### Scopes

| Scope | Allows |
| ----- | ------ |
| `training:read` | Read the thresholds, the effective values and the training load |
| `training:write` | Create, change and delete thresholds |

Every user holds both. An [API key](api-keys.md) holds them only when it was created with them.

### Where thresholds are used

The maximum heart rate in force on an activity's day and sport sets the boundaries of its heart-rate zones; see [Health data and activity streams](health-and-streams.md#activity-streams). The thresholds in force on an activity's day set its training load; see [Training load](#training-load). A [profile export](../features/export-import.md) carries the thresholds.

## Training load

Training load measures how hard an activity was against the athlete's thresholds, with 100 for one hour at threshold, and builds the daily load, fitness, fatigue and form from it. Both routes act on the signed-in athlete only, need `training:read`, are limited like other expensive reads (see [Errors, concurrency and rate limits](errors-and-limits.md)) and set no `ETag`: they are computed from the stored activities and the thresholds when asked, so back-dating a threshold changes the answers.

| Method and path | Purpose | Success |
| --------------- | ------- | ------- |
| `GET /training/load` | The daily load, fitness, fatigue and form of a window. | `200` |
| `GET /training/load/activities/{activity_id}` | The load of one activity and how it was computed. | `200` |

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
    { "date": "2026-03-01", "load": 0.0, "fitness": 41.2, "fatigue": 35.0, "form": 6.5 },
    { "date": "2026-03-02", "load": 84.3, "fitness": 42.1, "fatigue": 41.9, "form": 6.2 },
    { "date": "2026-03-03", "load": 55.0, "fitness": 42.4, "fatigue": 43.6, "form": 0.2 }
  ]
}
```

| Field | Meaning |
| ----- | ------- |
| `load` | The sum of the loads of the day's activities, by local date. 0 when there are none. |
| `fitness` | At the end of the day, an exponentially weighted average of the daily load with a 42-day time constant. |
| `fatigue` | At the end of the day, the same with a 7-day time constant. |
| `form` | The previous day's fitness minus its fatigue. |

All four are numbers rounded to one decimal. Fitness and fatigue start at 0 the day before the athlete's first activity with a load and run over the whole history, not from the start of the window, so a window carries the values of the full series.

### One activity

`GET /training/load/activities/{activity_id}` answers how the load of one activity was computed.

```json
{
  "activity_id": "2f6c1c0e-5a0b-4f56-a3c4-6d3c0a1f7d10",
  "load": 84.3,
  "intensity_factor": 0.92,
  "method": "power",
  "threshold_metric": "ftp",
  "threshold_value": 250.0,
  "threshold_source": "entered",
  "missing_thresholds": [],
  "sport": "bike"
}
```

| Field | Meaning |
| ----- | ------- |
| `load` | The load, rounded to one decimal; `null` when no method applies. |
| `intensity_factor` | Intensity as a fraction of the threshold, rounded to two decimals; `null` for the heart-rate method and when there is no load. |
| `method` | `power`, `swim`, `pace` or `heart_rate`; `null` when there is no load. |
| `threshold_metric` | The threshold the load was measured against: `ftp`, `css`, `threshold_pace` or `threshold_hr`; `null` when there is no load. |
| `threshold_value` | That threshold's value on the activity's day, in the unit of its metric (watts, seconds per 100 meters, seconds per kilometer or bpm). |
| `threshold_source` | `entered`, `measured` or `estimated`, as in the [effective values](#effective-values). |
| `missing_thresholds` | When `load` is `null`, the thresholds that would give it one, in method order, for the methods the activity has data for. Empty otherwise. |
| `sport` | The activity's training sport, which sets the unit of a pace threshold (seconds per 500 meters for rowing and stand-up paddling); `null` for a type without a sport and for a multisport activity. Set also when there is no load. |

The method is the first of power, swim, pace and heart rate whose data the activity has and whose thresholds resolve. Power needs `normalized_power` and an activity with a sport; swim needs a swimming activity with a distance; pace needs a sport other than swimming and a speed; heart rate needs a heart-rate histogram or an average heart rate. A threshold that resolves but cannot be used, such as a threshold heart rate not above the resting one, is not listed as missing, and the next method is tried. Every method except heart rate from samples needs the activity's timer time.

A multisport activity answers the sum of the loads of its legs as `load`, with every other member, `sport` included, `null` and `missing_thresholds` empty. A leg answers as any activity.

- **Another athlete's activity is `404`**, even if it is public or the caller follows its owner, and so is an activity that does not exist.

The load of an activity stored before v0.23 is computed from its summary until a background step stores the detail of its samples: its heart-rate load then uses the average heart rate and its pace load uses distance over time, without the slope adjustment. See [Training](../features/training.md#activities-stored-before-v023).
