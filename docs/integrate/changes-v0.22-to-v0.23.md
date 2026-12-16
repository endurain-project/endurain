# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the clients that call the Endurain API. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## Before you upgrade

Back up the database and the `data` folder first.

- **Stop every Endurain process** (web and worker containers) before the upgrade. The upgrade moves the Strava and Garmin Connect tokens out of `users_integrations` into tables of their own, then drops that table. A process of the older release still running meanwhile can renew a token with Strava or Garmin Connect and then fail to store it, and once the provider has replaced the old token, that account has to be linked again.

## API changes

- **The tracks of your own activities.** `GET /activities/tracks` lists your activities' GPS routes, newest first, each simplified to within 10 metres as an encoded polyline, with its type, name, distance, moving time and the instants and local dates it started and ended, for drawing and listing them all on one map. It is a cursor list: follow `next_cursor` until it is `null`. A multisport activity is one item drawn by its legs. See [Activity tracks](health-and-streams.md#activity-tracks).

- **The Strava application travels with the sign-in, and `PUT /strava/client` is removed.** `POST /strava/state` takes the Strava application's `client_id` and `client_secret` with a `step_up` object, the body `PUT /strava/client` took, and answers `201` with the state as before; it needs a signed-in session, so an API key is refused with `403`. The application is held with the state and stored only when `POST /strava/link` completes, together with the tokens issued through it, so a sign-in the user abandons, or one Strava refuses, leaves the account's link and application as they were, and a retry sends the credentials again. A client that set the application with `PUT /strava/client` before starting the sign-in sends it in `POST /strava/state` instead, with no `If-Match`. `GET /profile` no longer carries `integrations_version`.

## Profile archive

- **Each provider writes its own entry.** A profile export writes `data/strava_integration.json` and `data/garmin_integration.json`, each `[{"sync_gear": true}]`, `[{"sync_gear": false}]` or `[]`, counted in `counts.json` as `strava_integration` and `garmin_integration`, instead of `data/user_integrations.json`. An import reads only `sync_gear` from them, never a token or credential, and stores it only for a provider the importing account is linked to; an unlinked provider's entry counts `0`. An archive from v0.21 or v0.22 still imports: when a provider's entry is missing, its gear sync setting is read from `data/user_integrations.json`.
