# Gear and components

Gear is the equipment you use for activities: a bike, shoes, a wetsuit and so on. Endurain adds up how much each piece has been used, and lets you track the parts fitted to it (a chain, a tire, a string) so you know when to replace them.

Manage gear under **Settings → Gear**; each piece has a page of its own.

## Gear

| Type | Notes |
| ---- | ----- |
| Bike | Takes bike components |
| Shoes | Takes shoe components |
| Wetsuit | |
| Racquet | Has no distance, and takes racquet components |
| Skis | |
| Snowboard | |
| Windsurf | Takes windsurf components |
| Water sports board | For example a stand up paddle or surf board |
| Treadmill | Takes no components |
| Bike trainer | For example a smart trainer or rollers. Takes no components |

Each piece has a nickname (required, and unique among your gear), and optionally a brand, model, purchase value, acquisition date (the day you got it; today when left empty) and an initial distance. Switch **Active** off for gear you no longer use. The purchase value is shown in the currency set in your profile.

The detail page shows:

- **Distance:** the distance of every activity that used the gear, plus the initial distance you entered for kilometres done before you started tracking.
- **Time:** the time of those activities.
- **Components:** the purchase value of its components.

To use gear on an activity, pick it on the Gear card of the activity's page, or set a [default gear](#default-gear) for the activity type. An activity can use one piece of gear of each type its activity type takes: shoes and a treadmill for a treadmill run, a bike and a bike trainer for an indoor ride. The full list is in [supported types](../integrate/supported-types.md#gear-an-activity-type-takes). Each piece counts the whole distance and time of the activity. Changing an activity's type removes the gear the new type does not take. You cannot change a piece of gear to another type while an activity or default gear using it would not take that type, or already has gear of that type; remove the gear from them first. Deleting gear removes it from the activities that used it. The activities stay. A gear used by many activities is deleted in the background, so it can stay in the list for a moment, shown as being deleted, before it disappears.

## Components

A component is a part of one piece of gear. Its type must fit the gear: a chain belongs on a bike, strings on a racquet. The available types are listed in [supported types](../integrate/supported-types.md#supported-bike-component-gear-types). You cannot change a piece of gear to another type while it has components that do not fit the new type; remove them first.

| Field | Meaning |
| ----- | ------- |
| Type, brand, model | What the part is |
| Purchase date | When it was fitted. Usage counts from this date |
| Retired date | When it was removed. It must be after the purchase date. A retired component is always inactive |
| Expected distance | The distance you expect to get from it. For a racquet component it is an expected time |
| Purchase value | Its cost |

A component's **current distance and time** are the activities that used the gear between its purchase date and its retired date. A component with no purchase date shows no usage. Replace a worn part by retiring the old component and adding a new one with a new purchase date, so each part keeps its own history.

```mermaid
flowchart LR
    A[Activities that used the bike] --> W{Between purchase and retired date?}
    W -- yes --> C[Counted for the component]
    W -- no --> X[Not counted]
    A --> G[Always counted for the bike]
```

## Default gear

Under **Settings → Profile → Default gear** you can choose gear for every activity type that takes gear, one piece of each gear type it takes, such as shoes and a treadmill for a treadmill run. A new activity of that type gets the gear automatically, whether you upload it or it comes from a sync. Gear that Strava, Garmin Connect or a Strava export recorded for the activity is used instead of the default gear of the same type, and the default fills in the other types: a treadmill run synced with shoes gets those shoes and your default treadmill. Recorded gear the activity type does not take, such as a bike on a run, is left out.

## Gear from Strava and Garmin Connect

Use **Retrieve gear** in the integration's menu on **Settings → Integrations** to import your provider's gear in the background. Garmin Connect gear needs an account linked with a username and password: an account linked with a [personal API key](integrations.md#linking-with-a-personal-api-key) cannot retrieve gear, because Garmin's Personal API has none. Activities synced from the provider are then linked to that gear. Gear imported from Strava is removed again when you unlink Strava. See [Integrations](integrations.md).
