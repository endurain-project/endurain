# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the clients that call the Endurain API. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## Before you upgrade

Back up the database and the `data` folder first.

- **Stop every Endurain process** (web and worker containers) before the upgrade. The upgrade moves the Strava and Garmin Connect tokens out of `users_integrations` into tables of their own, then drops that table. A process of the older release still running meanwhile can renew a token with Strava or Garmin Connect and then fail to store it, and once the provider has replaced the old token, that account has to be linked again.

## API changes

- **The tracks of your own activities.** `GET /activities/tracks` lists your activities' GPS routes, newest first, each simplified to within 10 metres as an encoded polyline, with its type, name, distance, moving time and the instants and local dates it started and ended, for drawing and listing them all on one map. It is a cursor list: follow `next_cursor` until it is `null`. A multisport activity is one item drawn by its legs. See [Activity tracks](health-and-streams.md#activity-tracks).

- **`integrations_version` is now `strava_client_version`.** `GET /profile` carries `strava_client_version` in place of `integrations_version`, and `PUT /strava/client` requires it in `If-Match`. A client that read `integrations_version` must read `strava_client_version`. The version now moves only when the Strava client credentials are written: by every successful `PUT /strava/client`, even one that sends the credentials already stored, and by unlinking Strava, which removes them. A Strava or Garmin Connect token refresh, linking an account and a gear sync setting no longer move it, so a `PUT /strava/client` sent with the version read before one of them is not refused with `412`. See [Concurrent edits](errors-and-limits.md#concurrent-edits-with-etag-and-if-match).

## Profile archive

- **Each provider writes its own entry.** A profile export writes `data/strava_integration.json` and `data/garmin_integration.json`, each `[{"sync_gear": true}]`, `[{"sync_gear": false}]` or `[]`, counted in `counts.json` as `strava_integration` and `garmin_integration`, instead of `data/user_integrations.json`. An import reads only `sync_gear` from them, never a token or credential, and stores it only for a provider the importing account is linked to; an unlinked provider's entry counts `0`. An archive from v0.21 or v0.22 still imports: when a provider's entry is missing, its gear sync setting is read from `data/user_integrations.json`.
