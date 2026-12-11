# Changes from v0.22 to v0.23

What changed between v0.22 and v0.23 for the people who run Endurain and for the clients that call its API. For the rules that hold from now on, see [Compatibility between releases](compatibility.md).

## Before you upgrade

- **The activity heatmap fills in after the first start.** v0.23 stores, with each activity's route, what the activity adds to its owner's [heatmap](../features/activities.md#finding-activities). After the first start it builds this in the background for every activity stored before v0.23, a few at a time; the API stays open meanwhile, and until an activity is reached it adds nothing to the heatmap. A restart resumes the work where it stopped. A new install, or one without GPS activities, has nothing to build.

## API changes

- **New: `GET /activities/heatmap`.** Your own activity routes as a density grid for one map view, with the cells of the view, the extent of every matching route and filters by type and date. See [Activity heatmap](health-and-streams.md#activity-heatmap). No existing route or response changes.
