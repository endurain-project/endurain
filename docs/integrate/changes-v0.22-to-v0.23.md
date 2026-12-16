# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the people who run Endurain and for the clients that call its API. If you only use the Endurain web app on Docker, you need only the first section. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## Before you upgrade

Back up the database and the `data` folder first.

- **Upgrade from v0.22.x.** The upgrade creates the table of [training thresholds](training.md), moves each user's maximum heart rate into it, and drops the `max_heart_rate` column of the users table.
- **Each maximum heart rate becomes a value for all sports.** It starts on the day the account was created, so it applies to every activity, as the profile value did. Users with no maximum heart rate get no row.
- **Going back loses data.** Downgrading puts each user's latest maximum heart rate for all sports back in the profile and drops every threshold, so the other values (resting and threshold heart rate, FTP, pace and CSS) are lost. Restoring the backup is the safe way back.

## API changes

- **The tracks of your own activities.** `GET /activities/tracks` lists your activities' GPS routes, newest first, each simplified to within 10 metres as an encoded polyline, with its type, name, distance, moving time and the instants and local dates it started and ended, for drawing and listing them all on one map. It is a cursor list: follow `next_cursor` until it is `null`. A multisport activity is one item drawn by its legs. See [Activity tracks](health-and-streams.md#activity-tracks).
- **`max_heart_rate` is removed.** This is a breaking change, and it breaks the rule that [a response member keeps its name](compatibility.md#responses-gain-members) on purpose. The member is gone from the user and profile responses and requests: `GET /profile` and `PUT /profile`, the users administration routes (`/users`) and sign-up. A request that still sends it is `422`, because request bodies refuse a field they do not know. Clients read and write the value through [`/training/thresholds`](training.md) with `metric=max_hr`, and read the value in use from `GET /training/thresholds/effective`.
- **An identity provider's `user_mapping` entry for `max_heart_rate` is no longer used.** The value is not taken from the provider at sign-in. Remove the entry from the mapping.
- **New routes under `/training/thresholds`.** Create, list, read, change and delete dated values per sport, and `GET /training/thresholds/effective`, which returns the value in force for each metric and its `source`: `entered`, `measured` or `estimated`. See [Training thresholds](training.md).
- **New scopes `training:read` and `training:write`.** Every user holds them.
    - A new login, and every refresh of a session's tokens, issues an access token with the scopes of the user's role at that moment, so a signed-in session gets the new scopes at its next refresh. An access token issued before the upgrade does not have them until then, and answers `403` on these routes.
    - An existing API key keeps the scopes it was created with and does not have the new ones. Create a new key with them to use the routes.
- **Heart-rate zones use the maximum heart rate in force on the activity's day and sport.** Before, one profile value applied to every activity. Now each value starts on its date and can be for one sport. A value for one sport applies from its date only; before it, the value for all sports in force on the day applies. An activity on a day with no value in force uses the value with the earliest start date, so a single maximum entered for all sports still applies to every activity.
- **The estimate uses the age on the activity's day.** With no maximum heart rate entered, the 220 minus age estimate takes the athlete's age on the day of the activity, not today's. A two-year-old activity's estimated maximum is 2 bpm higher than in v0.22.
- **The profile export carries the thresholds.** An archive made in v0.22 brings its profile maximum heart rate in as a value for all sports. See [Exporting and importing your data](../features/export-import.md).
