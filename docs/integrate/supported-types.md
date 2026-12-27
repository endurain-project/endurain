# Supported types within Endurain

## Supported activity types
The table below details the activity types supported by Endurain. `activity_type` in a response, an activity edit and the `type` filter of the activity lists is the key, a string; the API refuses the number. `multisport` marks an activity made of legs (a triathlon); the server sets it and a client cannot, see [Multisport activities](data-conventions.md#multisport-activities).

| Name | Key |
| ---- | --- |
| Run | `run` |
| Trail run | `trail_run` |
| Track run | `track_run` |
| Treadmill run | `treadmill_run` |
| Virtual run | `virtual_run` |
| Road cycling | `ride` |
| Gravel cycling | `gravel_ride` |
| MTB cycling | `mtb_ride` |
| Commuting cycling | `commuting_ride` |
| Mixed surface cycling | `mixed_surface_ride` |
| Virtual cycling | `virtual_ride` |
| Indoor cycling | `indoor_ride` |
| E-Bike cycling | `ebike_ride` |
| E-Bike mountain cycling | `ebike_mountain_ride` |
| Indoor swimming | `lap_swimming` |
| Open water swimming | `open_water_swimming` |
| General workout | `workout` |
| Walk | `walk` |
| Indoor walk | `indoor_walk` |
| Hike | `hike` |
| Rowing | `rowing` |
| Yoga | `yoga` |
| Alpine ski | `alpine_ski` |
| Nordic Ski | `nordic_ski` |
| Snowboard | `snowboard` |
| Ice Skate | `ice_skate` |
| Transition | `transition` |
| Strength Training | `strength_training` |
| Crossfit | `crossfit` |
| Tennis | `tennis` |
| Table Tennis | `table_tennis` |
| Badminton | `badminton` |
| Squash | `squash` |
| Racquetball | `racquetball` |
| Pickleball | `pickleball` |
| Padel | `padel` |
| Windsurf | `windsurf` |
| Stand up paddling | `stand_up_paddling` |
| Surf | `surf` |
| Soccer | `soccer` |
| Cardio training | `cardio_training` |
| Kayaking | `kayaking` |
| Sailing | `sailing` |
| Snow shoeing | `snow_shoeing` |
| Inline skating | `inline_skating` |
| HIIT | `hiit` |
| Jump rope | `jump_rope` |
| Multisport | `multisport` |
| Rock climbing | `rock_climbing` |
| Indoor climbing | `indoor_climbing` |
| Bouldering | `bouldering` |
| Mountaineering | `mountaineering` |
| Kitesurf | `kitesurf` |


## Supported gear types
The table below details the gear types supported by Endurain. `gear_type` in a gear and the `gear_type` filter of the gear list is the name, a string; the API refuses the number.

| Name               | Notes                                   |
|--------------------|-----------------------------------------|
| bike               | N/A                                     |
| shoes              | N/A                                     |
| wetsuit            | N/A                                     |
| racquet            | N/A                                     |
| ski                | N/A                                     |
| snowboard          | N/A                                     |
| windsurf           | N/A                                     |
| water_sports_board | Example: stand up paddle and surf board |
| treadmill          | N/A                                     |
| bike_trainer       | Example: smart trainer and rollers      |

### Gear an activity type takes

An activity carries the gear in its `gear_ids`, at most one gear of each gear type, and only of the gear types its activity type takes. A default gear assignment (`PATCH /profile/default-gear`) follows the same rule, and so does the `gear_ids` of a manual entry (`POST /activities`), which takes the default gear when it is left out. A gear of another type, or two gears of one type, is `400` with `urn:endurain:error:invalid-input`. Changing only an activity's type removes the gear the new type does not take. Gear moved from v0.22 keeps whatever activity type it had, so such an activity can carry gear its type does not take; a `gear_ids` sent afterwards must leave that gear out. A gear's type cannot change while an activity or default gear holding it would not take the new type (`409`, `urn:endurain:error:gear-type-in-use`). An activity type not listed takes no gear, and a multisport activity carries none of its own: its legs do.

| Activity types | Gear types |
| -------------- | ---------- |
| `run`, `trail_run`, `track_run`, `walk`, `hike`, `mountaineering`, `snow_shoeing` | `shoes` |
| `virtual_run`, `treadmill_run`, `indoor_walk` | `shoes`, `treadmill` |
| `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `ebike_ride`, `ebike_mountain_ride` | `bike` |
| `virtual_ride`, `indoor_ride` | `bike`, `bike_trainer` |
| `lap_swimming`, `open_water_swimming` | `wetsuit` |
| `tennis`, `table_tennis`, `badminton`, `squash`, `racquetball`, `pickleball`, `padel` | `racquet` |
| `alpine_ski`, `nordic_ski` | `ski` |
| `snowboard` | `snowboard` |
| `windsurf` | `windsurf` |
| `stand_up_paddling`, `surf`, `kitesurf` | `water_sports_board` |

A provider sync, an upload or an import keeps the gear its source recorded only where the activity type takes it, the first of each gear type, and leaves out gear it cannot match to one of the user's gear. A bike recorded on a run is dropped, not stored.


## Supported bike component gear types
The table below details the bike gear component types supported by Endurain:

| Value                       |
|-----------------------------|
| back_break                  |
| back_break_cable            |
| back_break_lever            |
| back_break_oil              |
| back_break_pads             |
| back_break_rotor            |
| back_tire                   |
| back_tube                   |
| back_tubeless_sealant       |
| back_tubeless_rim_tape      |
| back_wheel                  |
| back_wheel_valve            |
| bottom_bracket              |
| bottle_cage                 |
| cassette                    |
| chain                       |
| chainrings                  |
| computer_mount              |
| crank_left_power_meter      |
| crank_right_power_meter     |
| crankset                    |
| crankset_power_meter        |
| fork                        |
| frame                       |
| front_break                 |
| front_break_cable           |
| front_break_lever           |
| front_break_oil             |
| front_break_pads            |
| front_break_rotor           |
| front_derailleur            |
| front_shifter               |
| front_shifter_cable         |
| front_shock                 |
| front_tire                  |
| front_tube                  |
| front_tubeless_sealant      |
| front_tubeless_rim_tape     |
| front_wheel                 |
| front_wheel_valve           |
| grips                       |
| handlebar                   |
| handlebar_tape              |
| headset                     |
| pedals                      |
| pedals_left_power_meter     |
| pedals_power_meter          |
| pedals_right_power_meter    |
| rear_derailleur             |
| rear_shifter                |
| rear_shifter_cable          |
| rear_shock                  |
| saddle                      |
| seatpost                    |
| shift_levers                |
| stem                        |


## Supported shoes component gear types
The table below details the shoes component gear types supported by Endurain:

| Value                       |
|-----------------------------|
| cleats                      |
| insoles                     |
| laces                       |


## Supported racquet component gear types
The table below details the racquet component gear types supported by Endurain:

| Value                       |
|-----------------------------|
| basegrip                    |
| bumpers                     |
| grommets                    |
| overgrip                    |
| strings                     |


## Supported windsurf component gear types
The table below details the windsurf component gear types supported by Endurain:

| Value                       |
|-----------------------------|
| sail                        |
| board                       |
| mast                        |
| boom                        |
| mast_extension              |
| mast_base                   |
| mast_universal_joint        |
| fin                         |
| footstraps                  |
| harness_lines               |
| rigging_lines               |
| footpad                     |
| impact_vest                 |
| lifeguard_vest              |
| helmet                      |
| wing                        |
| front_foil                  |
| stabilizer                  |
| fuselage                    |




## Record types
`record_type` in a record or a best effort, and the `record_type` filter of `GET /users/{user_id}/best-efforts`, is one of the values below. `sport` is the value `GET /users/{user_id}/records` takes. A record counts only the activity types listed; a multisport activity counts through its legs, and e-bike rides count for none.

| `record_type` | `sport` | What it ranks | Activity types that count |
| ------------- | ------- | ------------- | ------------------------- |
| `run_400m` | `run` | Fastest 400 m | `run`, `trail_run`, `track_run` |
| `run_1k` | `run` | Fastest 1 km | `run`, `trail_run`, `track_run` |
| `run_1mile` | `run` | Fastest mile | `run`, `trail_run`, `track_run` |
| `run_5k` | `run` | Fastest 5 km | `run`, `trail_run`, `track_run` |
| `run_10k` | `run` | Fastest 10 km | `run`, `trail_run`, `track_run` |
| `run_15k` | `run` | Fastest 15 km | `run`, `trail_run`, `track_run` |
| `run_10mile` | `run` | Fastest 10 miles | `run`, `trail_run`, `track_run` |
| `run_half_marathon` | `run` | Fastest half marathon | `run`, `trail_run`, `track_run` |
| `run_30k` | `run` | Fastest 30 km | `run`, `trail_run`, `track_run` |
| `run_marathon` | `run` | Fastest marathon | `run`, `trail_run`, `track_run` |
| `run_50k` | `run` | Fastest 50 km | `run`, `trail_run`, `track_run` |
| `run_longest` | `run` | Longest distance | `run`, `trail_run`, `track_run`, `treadmill_run`, `virtual_run` |
| `bike_10k` | `bike` | Fastest 10 km | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_20k` | `bike` | Fastest 20 km | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_40k` | `bike` | Fastest 40 km | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_100k` | `bike` | Fastest 100 km | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_longest` | `bike` | Longest distance | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_most_elevation` | `bike` | Most elevation gain | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride` |
| `bike_power_5s` | `bike` | Highest mean power over 5 s | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `virtual_ride`, `indoor_ride` |
| `bike_power_1min` | `bike` | Highest mean power over 1 min | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `virtual_ride`, `indoor_ride` |
| `bike_power_5min` | `bike` | Highest mean power over 5 min | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `virtual_ride`, `indoor_ride` |
| `bike_power_20min` | `bike` | Highest mean power over 20 min | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `virtual_ride`, `indoor_ride` |
| `bike_power_60min` | `bike` | Highest mean power over 60 min | `ride`, `gravel_ride`, `mtb_ride`, `commuting_ride`, `mixed_surface_ride`, `virtual_ride`, `indoor_ride` |
| `swim_pool_longest` | `swim` | Longest distance | `lap_swimming` |
| `swim_open_water_longest` | `swim` | Longest distance | `open_water_swimming` |

A time is the elapsed time over the distance, pauses included. A time is left out when its mean speed is above what is believed: 10.5 m/s over 400 m, 8.4 over 1 km, 8.0 over a mile, 7.3 over 5 km, 7.0 over 10 km to 10 miles, 6.8 over a half marathon and 30 km, 6.5 over a marathon and 50 km, and 25 m/s on a bike. A mean power above 2500 W is left out. An activity keeps one effort for each distance, so when its recorded distance jumps, a distance whose fastest time is not believed has no effort from that activity.

## Other enumerated values

Every enumerated value is a string. The API refuses the number the database stores.

| Field | Values |
| ----- | ------ |
| `visibility` of an activity, the `visibility` of the bulk edit and `default_activity_visibility` of the profile | `public`, `followers`, `private` |
| `media_type` of an activity photo | `photo` |
| `type` of a notification | `new_activity`, `new_follower_request`, `new_follower_request_accepted`, `garmin_token_expired`, `strava_token_expired`, `strava_data_deleted`, `idp_linked`, `account_security_changed`, `new_device_sign_in`, `activity_like`, `activity_comment`, `personal_record`, `admin_new_sign_up_approval_request`, `admin_user_promoted`, `provider_sync_finished`, `bulk_import_finished` |
| `bristol_type` of a bowel movement | `type_1` to `type_7` |
| `stage_type` of a sleep stage | `deep`, `light`, `rem`, `awake` |
| `period` of `GET /users/{user_id}/activities/stats` | `week`, `month` |
| `period` of `GET /activities/summaries` | `week`, `month`, `year`, `lifetime` |

`is_strava_linked` and `is_garminconnect_linked` of the signed-in user are booleans. `garminconnect_link_method` of the signed-in user is how Garmin Connect is linked: `null` while it is not, `password` or `personal_api_key`.

The summary's `type` filter takes an activity type key and its `year` runs from 1900 to the current year; an unknown value is `422`. The stats answer one entry per sport plus `other`, which adds up the activity types that belong to no sport (yoga, strength training, racquet sports and so on).
