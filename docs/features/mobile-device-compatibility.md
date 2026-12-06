# Mobile data sources and device compatibility

Endurain can receive activities and health data through several different paths. A watch or sensor being compatible with one path does not mean that every data type or synchronization feature is available through another path.

This page describes the supported connection methods. It is not a manufacturer-certified model matrix: Endurain does not currently verify every phone, watch, or sensor model.

## Connection paths

| Source | How data reaches Endurain | Third-party service or app |
| --- | --- | --- |
| Bluetooth Low Energy sensors | The Endurain mobile app can connect directly to heart-rate, power, and cadence sensors and record their readings with an activity | No manufacturer cloud is needed for the sensor connection; the sensor must support the Bluetooth profile used by the app |
| Apple HealthKit or Android Health Connect | The mobile app reads the workouts and health categories that you authorize and imports them according to its available synchronization options | Apple Health or Health Connect is required; a manufacturer companion app may still be needed to sync the watch with that platform |
| Garmin Connect | Endurain's server-side Garmin integration imports activities, gear, and health data | Garmin Connect and a linked Garmin account are required; see [Integrations](integrations.md#garmin-connect) |
| Strava | Endurain's server-side Strava integration imports activities and gear | Strava and a linked Strava account are required; see [Integrations](integrations.md#strava) |
| FIT, TCX, or GPX files | Export an activity from the device manufacturer's app or website, then upload or bulk-import the file | Depends on the manufacturer; no direct integration with that manufacturer's cloud is required |

See [Importing data](importing.md) for file-import behavior and duplicate detection.

## Choosing a device

For a Bluetooth sensor, check that it provides the heart-rate, power, or cadence Bluetooth service supported by the mobile app. Brand alone is not a compatibility guarantee.

For a watch that records activities independently, check whether it can write workouts to Apple Health or Android Health Connect, export FIT/TCX/GPX files, or synchronize through one of the supported cloud integrations. Those routes can differ in the activity details and health data they preserve.

When reporting a model as verified or unsupported, include:

- phone model and operating-system version;
- Endurain mobile-app and server versions;
- watch or sensor model;
- connection path from the table above;
- data types tested and any missing fields.

The mobile app's use of health and Bluetooth data is also described in its [privacy policy](../privacy/mobile-app-privacy-policy.md).
