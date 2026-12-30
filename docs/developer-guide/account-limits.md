# Account limits

An administrator can limit what an account stores, imports or sees in detail. This page explains how the limits work in the code, how to decide which of them a new feature must follow, and how to add one. For what each limit does to a user and how an administrator sets it, see [Account limits](../getting-started/advanced-setup.md#account-limits) in the setup guide.

## How a limit is resolved

Each limit has a column on `server_settings`, the default for every account, and a nullable column of the same name on `users`. `null` on a user follows the server default; any other value wins over it. Nothing is limited by default.

`users_integration.get_account_limits(user_id, db)` returns the effective limits as `AccountLimits`, where `None` means no limit. It is the only place that knows the server defaults and that a stored `0` means no limit. Never read the columns to enforce a limit.

| Limit | Covers | Ask through |
| ----- | ------ | ----------- |
| `activity_detail_days` | The detail of activities: samples, route, charts, time in zones, aerobic decoupling, laps, pool lengths, climbs, workout sets and steps, where its photos were taken, best efforts and the places an activity shows (records and ranks are not limited), files, training load | `activity_integration.get_locked_detail_days` for one activity, `ChildCollection` for a list of an activity's own rows, `get_detail_days` with `is_outside_detail_window` for a list, `list_locked_activity_ids` for the activities of several owners, `is_original_file_locked` for the original file |
| `health_detail_days` | Every health record, whole | `health/record_service.py`: `window` and `chart_window` for lists and charts, `require_open` for one record, `first_open_day` elsewhere |
| `media_quota_bytes` | The stored size of activity photos | `activity_media/service.py`, before a photo is stored |
| `bulk_import_allowed` | Importing history in bulk, and how far back a date-range sync or a batch of health data reaches | `users_integration.require_bulk_import_allowed`; `core.sync_runner.validate_range` for a range |

## Which limit a new feature follows

Answer this before writing code, and state the answer with the approach, also when it is "none".

| The feature | What to do |
| ----------- | ---------- |
| Shows or sends something derived from an activity's samples, route or file | Follow `activity_detail_days`. This includes values that would let a client rebuild a hidden chart, one activity or one day at a time |
| Breaks one activity into parts (laps, pool lengths, splits, climbs, intervals, workout sets or steps) | Follow `activity_detail_days`, whether the parts were recorded or calculated |
| Shows only totals, averages, legs, photos, comments or other summary data of an activity | Leave it open, except the position of a photo: it is a point of the route and follows `activity_detail_days` |
| Combines several activities in one answer (a comparison, an overlay) | Apply the limit to each activity on its own, by its own age and owner: leave out the detail of a locked one and mark it, and keep the rest |
| Adds a kind of health record, or a series calculated from health records | Follow `health_detail_days` |
| Sends data to an app or another service (sync API, provider push) | Follow the limit of the data it sends, as a read does |
| Ranks or adds up the whole history (records, streaks, statistics) | Calculate from everything and serve the result; the detail behind an older entry follows its limit |
| Accepts many activities or a whole history in one request, folder or file | Follow `bulk_import_allowed`. Uploading one activity file stays open, however old it is |
| Syncs a date range from a provider | Pass the account's limits to `validate_range`; do not add another range check |
| Stores files for an account | Activity photos count toward `media_quota_bytes`. For any other kind of file, ask whether it should |
| Lets a user create rows without an end (saved routes, keys, templates) | A fixed maximum in the module's `constants.py`, refused with a `409` of its own type, as `MAX_ACTIVE_API_KEYS_PER_USER` does. This is a safeguard for every account, not an account limit |

`backend/tests/architecture/test_account_limits.py` fails a new route until it is listed with the limits it follows, or with why it follows none. The list records the decision; the feature's own tests prove that the limit is applied.

If a feature needs a limit that is not in the table above, or it is not clear which one applies, stop and ask. Do not invent a limit or widen the meaning of an existing one.

Always leave open, whatever the limits say: exporting the profile, deleting data or the account, and undoing an import.

## Enforcing a limit

1. **Limit what is served, never what is calculated.** Training load, thresholds, calories, thumbnails and streaks read the whole history, so a value inside the limit is the same with and without it. Put the check where data leaves for a user, not in `crud` or in an operation that calculations also call.
2. **The owner's limit counts, not the viewer's.** Followers and public links get no more than the owner does.
3. **Age is when it was recorded**, never when it was uploaded or created. Activities count whole UTC days from the stored `start_time`, not from the one the viewer reads, which the owner may hide. A leg follows its multisport activity. Health records count local days in the user's time zone.
4. **Only the owner learns the number of days** or the cutoff. Anyone else gets `detail_locked` alone, because the number bounds a start time the owner may hide.
5. **Say that something was left out.** An activity answers with `detail_locked`, an empty page of its laps, sets or steps with `detail_locked` only when it has rows, a training load series with `detail_days` and `locked_through`, a refused record or file with a `403` of its own problem type. Health lists and charts start at the first open day, and the client reads the number of days from `GET /profile/limits`. Never send `0` or `null` in place of a hidden value where it could be read as a real one.
6. **Filter in the query**, so `total`, page sizes and `has_more` describe what is served.
7. **Check ownership and existence first**, so a refusal does not tell a stranger that something exists. Then check the limit before the expensive work: before reading samples or receiving a file.
8. **Read the limits once per request or page**, not once per row.
9. **Never delete because of a limit.** Lowering one hides or refuses; raising it shows everything again. A sync cursor must therefore expire when it passed over records that are served now, as `sync/service.py` does.
10. **Accepted work finishes.** A limit applies to new requests. Repeating a request that was accepted still returns its job.
11. **A scheduled or automatic job skips the account** and logs it at debug level; it does not fail or retry.

An account without a limit must get the same answers as before the feature or limit existed, apart from new fields.

## In the web app

- Use `LockedPlaceholder` in place of a chart, map or table that is not served. When only the first days of a chart are missing, keep one chart and pass their share and the message as `locked` in its `ChartRenderOptions`: the chart draws a blurred, made-up shape with the message for them on its own axes. Repeat the message as `sr-only` text, because a screen reader cannot read it in a chart. Never blur, dim or hide real values: whatever the API sends can be read in the browser.
- Take the number of days from the answer that was limited, or from `GET /profile/limits` (`useAccountLimitsQuery`) when a list has nowhere to carry it. Never write a number in a component or a text.
- Tell the owner how many days are available. Tell anyone else only that the detail is not available.
- Do not show the "nothing here yet" empty state when a limit is why the list is empty.
- Hide actions the API would refuse, such as an export of a locked activity.
- The limits themselves have no controls in the web app; administrators set them through the API.

## Adding a limit

A new limit needs approval first. It is one column on each side and goes everywhere the existing ones go; search for `health_detail_days` to see all the places.

| Where | What |
| ----- | ---- |
| A new Alembic migration | The `server_settings` column, `NOT NULL` with the "no limit" value as `server_default` and a check constraint; the nullable `users` column. Never edit a released migration |
| `server_settings/models.py`, `schema.py`, `constants.py` | The field, optional on `PUT` and kept when omitted, and its name in `SECURITY_FIELDS`, so changing it needs a step-up. Being optional on `PUT`, it needs an entry in `_PUT_OPTIONAL_FIELDS` (`tests/architecture/test_api_contract.py`) |
| `users/users/models.py`, `schema.py` | The field on `UserRead` and `UserEdit`, where `null` is a valid value. Exclude it from `UserEdit.from_read`, so a sign-in does not restore an old value |
| `users/users/contracts.py`, `service.py` | The field on `AccountLimits`, resolved in `get_account_limits` |
| `users/users_profile/schema.py`, `service.py` | The field on `GET /profile/limits`, and its name in `_NON_EXPORTED_USER_FIELDS` |
| Never | `ProfileUpdate`, `PROFILE_SELF_SERVICE_FIELDS` or `UserPublicRead`: users do not change their own limits or see those of others |
| Documentation | The setup guide, `docs/integrate/` (fields, error types, changes) and the feature's page |

The same test checks each limit against these places, except the migration, `UserEdit.from_read` and the pages under `docs/integrate/`.

The audit trail needs no new action: changing a user or the server settings already records the names of the changed fields, never the values.

Describe a limit by what it does, in code, texts and documentation alike: "an administrator can limit what an account stores, imports or sees in detail". Use the words limit, server default, account and administrator.

## Tests

- Add a new limit to `backend/tests/users/users/test_account_limits.py`: `null` against a set value, `0` lifting a stricter default, no limit by default, and a user who cannot change their own.
- Test a feature that follows a limit on both sides of it, for the owner, a follower and a public link where each can reach it, and with a hidden start time.
- Assert that no value outside the limit appears anywhere in the answer, not only that a flag is set.
- Assert that the values inside the limit, and what is calculated from the history, are equal with and without it.
- Assert that nothing changes for an account without a limit, and for one with `0`.

`backend/tests/activities/test_detail_window.py`, `backend/tests/health/test_detail_window.py` and `backend/tests/training/training_load/test_detail_window.py` are the examples to follow.
