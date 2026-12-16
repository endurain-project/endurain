# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the clients that call the Endurain API. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## API changes

- **The tracks of your own activities.** `GET /activities/tracks` lists your activities' GPS routes, newest first, each simplified to within 10 metres as an encoded polyline, with its type, name, distance, moving time and the instants and local dates it started and ended, for drawing and listing them all on one map. It is a cursor list: follow `next_cursor` until it is `null`. A multisport activity is one item drawn by its legs. See [Activity tracks](health-and-streams.md#activity-tracks).
