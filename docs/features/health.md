# Health tracking

The Health area keeps daily records next to your activities: weight, steps, sleep, resting heart rate, heart rate variability (HRV), water, bowel movements and fasting. Each metric has its own page, a history you can filter, and an optional target. The Health dashboard shows today at a glance.

Health records belong to your account. Unlike activities, they have no visibility setting or public link.

## Your day is your timezone

"Today" means your calendar day, in the timezone set in your profile. A record added without a date is stored on your today. If your timezone is wrong, a late-evening record can land on the wrong day, so set it first under **Settings → My profile**.

## The metrics

| Metric | What a record holds | Records per day |
| ------ | ------------------- | --------------- |
| Weight | Weight in kilograms or pounds, and optionally body fat, body water, bone mass, muscle mass, visceral fat, physique rating and metabolic age | One per [source](#data-sources) |
| Steps | Step count | One per [source](#data-sources) |
| Sleep | Start and end, total, deep, light, REM and awake time, awakenings, stress, heart rate, SpO2, respiration, HRV status, average overnight HRV in milliseconds, skin temperature or its deviation, and the [sleep scores](sleep-scoring.md) | One per [source](#data-sources) |
| Water | A total, stored in millilitres; an account set to imperial units enters and sees it in fluid ounces | One per [source](#data-sources) |
| Bowel movements | Date and time, [Bristol stool type](#bowel-movements) 1–7, colour and notes | Any number |
| Fasting | Start, end, protocol, target duration, status and notes | One running fast at a time |

For weight, steps, sleep and water, adding a second record for a date you already entered one for is refused with a conflict. Edit the existing record instead.

Records come from you, from an app you signed in to, from an app that writes with an [API key](../integrate/api-keys.md) or, for weight, steps and sleep, from a [Garmin Connect sync](integrations.md#garmin-connect) or a [Garmin data export](importing.md#health-history). The record keeps its source.

## Data sources

Your weight, steps, sleep and water for a day can come from more than one place: you, Garmin Connect, each app you signed in to, and each app you gave an API key. What you type in Endurain's own apps counts as entered by you. Endurain keeps the record of every source, so one never overwrites another, and uses one of them for the day.

The page of each of these metrics lists one row per day with the record used. When another source than you supplied it, the row names it. A day with several sources has a button that shows the record of each. You can edit the records you entered in Endurain; a record from another source can only be deleted. To correct a day, log your own record for it.

**Health → Sources** lists your sources and decides which one is used:

- **Order.** Each metric has its own order. When a day has records from more than one source, the first source in the list that has one is used, on the dashboard, in the history and in the chart. The whole record is used: a night without a resting heart rate or an HRV shows none, even if another source has it. Move a source with the arrows and choose **Save**. The order applies to past days too. It starts with what you entered, then Garmin Connect, then your apps. The order for weight also decides the weight your calorie estimates use, and the order for sleep the resting heart rate your training load and thresholds use.
- **Rename** gives an app's source a name. Clear the name to show the app's own name again, or the name or the start of its API key.
- **Apps** that sign in and say who they are have a source of their own, on every phone you use them on. Endurain does not check what an app says about itself, so an app it does not know shows its id next to its name until you rename it. Every version of Gadgetbridge, nightly builds included, counts as the same app.
- **Data from another app.** When an app passes on data it read elsewhere, such as from a ring, that data has its own source, shown as the ring's app *via* the app that sent it. The ring's app shows its id next to its name too, unless Endurain knows it.
- **Change key** picks the API key that writes with a source that uses one. When you replace an app's key, choose the new one here before the app uses it, so its records stay together. Deleting a key keeps the source and its records.

If an app sent health records before v2027.1, with an API key or after you signed in to it, those records count as entered by you. They come before the app's new records on the same day, so move the app above **Entered in Endurain**, or delete the old records.

## The dashboard

The dashboard reads each metric for your today and shows only what exists. Its cards come in three groups:

| Group | Card | Shows |
| ----- | ---- | ----- |
| Recovery | Sleep | Total sleep |
| Recovery | Resting HR | Resting heart rate |
| Recovery | Overnight HRV | Average HRV of the night in milliseconds, with the HRV status |
| Recovery | Skin temp. dev. | Skin temperature deviation |
| Body | Weight | Your latest weight, not only today's, and how long ago it was measured |
| Body | BMI | The BMI of your latest weight, with its class |
| Daily habits | Steps | Today's steps |
| Daily habits | Water intake | Today's total |
| Daily habits | Fasting | The running fast, if any |
| Daily habits | Bowel movements | Today's count |

Some apps measure the HRV of a night as SDNN, which cannot be compared with the average shown here. Endurain shows it in the details of the night on the Sleep page, and not on the dashboard, the HRV page or its chart.

Each card's title opens the metric's own page; the skin temperature opens Sleep and the BMI opens Weight.

Cards with a target show it next to the value. Steps, water and fasting build up during the day, so a bar shows how much of the target you have reached; the other cards show an arrow for above or below it.

Sleep, resting heart rate, overnight HRV, weight, steps, water and bowel movements draw a line of their last 7 days under the value. A day without a record is a gap in the line.

Water, bowel movements and weight have a button on their card to log one without leaving the dashboard. A day holds one water and one weight record, so when today already has one the button edits it instead.

A card with no data reads **No data** rather than zero.

The dashboard response (`GET /api/v1/health/stats/daily`) also carries your targets, but only for a caller that holds the `health-targets:read` scope. Without it `targets` is `null`.

## Weight and BMI

Weight is shown in kilograms or pounds, chosen under **Settings → My profile → Edit profile → Weight units**. Left on **Follow units** it uses your account's units, so a metric account can weigh itself in pounds while distance, pace and elevation stay metric.

For a weight you add or edit yourself, BMI is always worked out from the weight and the height in your profile; a BMI sent along with it is ignored. A record from a provider or a profile archive keeps the BMI it carries, and gets one worked out only when it has none. When an import only fills in what a day lacks and the day keeps another weight, its BMI is worked out from the weight it keeps. Without a height there is no BMI. When you change your height, the BMI of the weight records you entered yourself, or an app sent, is recalculated; records from a provider keep the BMI the provider reported.

## Water

Water is one total per day from each [source](#data-sources). Logging water for a day you already have an entry for is refused: edit that entry to change the total. Totals of different sources are not added up: the day shows the total of the first source in your order. So what you log yourself on a day that Garmin Connect or an app also has replaces their total unless you move them above **Entered in Endurain**.

## Bowel movements

Each movement is its own record. The Bristol type runs from 1 (separate hard lumps) through 4 (smooth, soft sausage, the ideal) to 7 (liquid). The colour is one of brown, dark brown, light brown, yellow, green, black, red or white. Treat this as a personal log, not medical advice.

## Fasting

You can have one running fast. Starting another while one runs, or one whose times overlap another fast, is refused: finish or cancel the first.

Pick a protocol when you start: `16:8`, `18:6`, `20:4`, OMAD, `24h`, `36h`, `48h`, `72h` or custom. The web form sets the target duration from the protocol (OMAD is 23 hours); with `custom` you enter the hours. The target duration must be between 0 and 72 hours, whatever the protocol.

```mermaid
stateDiagram-v2
    [*] --> in_progress: Start a fast
    in_progress --> completed: End the fast (default)
    in_progress --> broken: End it as broken
    in_progress --> cancelled: Cancel it
    completed --> [*]
    broken --> [*]
    cancelled --> [*]
```

The fasting page also shows statistics over your history:

| Statistic | Meaning |
| --------- | ------- |
| Total fasts | Completed fasts |
| Current streak and longest streak | Consecutive days with a completed fast. The current streak counts only when the latest completed fast was today or yesterday |
| Average duration | Mean length of your completed fasts |
| Total fasting time | Time spent in completed fasts |
| Completion rate | Percentage of started fasts that were completed |

## Targets

Set a target for any metric under the metric's page: weight (kg or lb), daily steps, sleep duration, fasting duration, daily water (ml, or fl oz for an imperial account) and daily bowel movements. Targets appear as goal lines in the charts. They are stored together, and changing one keeps the others.

## History

Every metric page lists records newest first (weight, steps, sleep, resting heart rate, HRV and water, one row per day) and filters them to the last 7, 30 or 90 days, the last year or all time. The page size is the server's **Records per page** setting.

An administrator can [limit how far back](../getting-started/advanced-setup.md#account-limits) your health data is shown. The lists and the charts then start at that day, and a record you add with an earlier date is stored but not shown. Nothing is deleted, and the fasting statistics still count your whole history.

## Editing at the same time on two devices

Each record carries a version. If you save a record that you opened before it changed elsewhere (another device, or a Garmin sync that updated the day), the save is refused with a message that the record changed. Reload and try again. API clients see this as `412`; see [Errors, concurrency and rate limits](../integrate/errors-and-limits.md#concurrent-edits-with-etag-and-if-match).
