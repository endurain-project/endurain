# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the people who run Endurain and for the clients that call its API. If you only use the Endurain web app on Docker, you need only the first section. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## Before you upgrade

Back up the database first.

- **An activity can carry several pieces of gear.** The upgrade moves the gear of every activity, and the default gear of every activity type, to tables of their own. Nothing is lost and the upgrade needs no action. Downgrading to v0.22 keeps one gear per activity and per default: the one with the lowest id.
- **Default gear covers every activity type that takes gear.** v0.22 offered a default for 15 activity types. v0.23 offers one for every activity type that takes gear (see [Gear an activity type takes](supported-types.md#gear-an-activity-type-takes)). A v0.22 walk default also becomes the default of indoor walks, as before.

## API changes

- **`gear_id` of an activity is replaced by `gear_ids`.** Every activity in an answer (`GET /activities`, `GET /activities/{activity_id}`, `GET /users/{user_id}/activities`, the feed, `GET /sync` and the public routes) carries `gear_ids`, a list of gear ids in id order, empty when the activity has no gear or hides it from you. `gear_id` is gone. **A client that reads `gear_id` must read `gear_ids` instead.**
- **`PATCH /activities/{activity_id}` takes `gear_ids` and refuses `gear_id`.** `gear_ids` replaces the activity's gear; `[]` removes it all; `null` is `422`, and so is a body with `gear_id`. The list holds at most one gear of each gear type, and only gear types the activity type takes (the type the same `PATCH` sets, or else the activity's own); any other gear is `400` with `urn:endurain:error:invalid-input`. Another user's gear is `404`, as before. A `PATCH` that changes only `gear_ids` moves the activity's `version`, so its `ETag` changes. A `PATCH` that sets `activity_type` without `gear_ids` keeps the activity's gear even when the new type does not take it, and gear moved from an earlier version keeps whatever activity type it had; the next `PATCH` that sends `gear_ids` must leave such gear out. **A client that sends `gear_id` must send `gear_ids`.**
- **The default gear has a new shape.** `GET /profile/default-gear` answers `id`, `user_id`, `version` and `assignments`: one entry per activity type that has default gear, each with `activity_type` (the key, such as `treadmill_run`) and `gear_ids`. The 15 fields named after activity types (`run_gear_id`, `ride_gear_id` and the others) are gone. `PATCH /profile/default-gear` takes `{"assignments": [{"activity_type": ..., "gear_ids": [...]}]}`: each listed activity type gets exactly the listed gear, `[]` removes its default, and a type left out keeps its own. An activity type listed twice is `422`, gear the type does not take is `400` with `urn:endurain:error:invalid-input`, and another user's gear is `404`. **A client that reads or writes the old fields must use `assignments`.**
- **Two new gear types.** `gear_type` takes `treadmill` and `bike_trainer`. Neither takes components. `gear_type` is now an [open set](compatibility.md#open-sets).
- **`GET /activities?gear_id=` finds an activity whatever other gear it carries,** and a gear's `total_distance` and `total_time` count every activity that carries it, so an activity with shoes and a treadmill counts in full for both.
- **A profile export lists `gear_ids` for each activity and `assignments` for the default gear.** A profile import reads that shape and the shape v0.22 and earlier wrote (`gear_id`, and the default gear fields named after activity types). Imported default gear that does not fit its activity type is left out.
