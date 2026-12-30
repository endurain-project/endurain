# Activities

An activity is one recorded workout. This page covers what Endurain shows for one, how you find activities, and what you can change. For getting activities in, see [Importing data](importing.md) and [Integrations](integrations.md). For who can see them, see [Sharing, privacy and followers](sharing-and-privacy.md).

## Where activities come from

```mermaid
flowchart LR
    U[Upload a .fit, .gpx, .tcx or .gz file] --> P
    B[Bulk import ZIP or folder] --> P
    G[Garmin Connect sync] --> P
    S[Strava sync] --> P
    A[API key upload] --> P
    M[Manual entry] --> N
    P[Same pipeline: validate, parse, deduplicate, store] --> N[Activity]
    N --> D[Thumbnail, location and notifications follow in the background]
```

Whatever the source, an activity goes through the same steps, so duplicates are caught the same way: the same effort recorded twice becomes one activity, with each recording kept as a source (see [Duplicate detection](importing.md#duplicate-detection)). The thumbnail, the reverse-geocoded location and notifications arrive a little later, because they are produced in the background (see [Background work and failure handling](../getting-started/background-work-by-module.md)). The thumbnail draws the route in the colour of its sport, and a multisport activity's one line per leg in the colour of the leg's sport; changing an activity's type draws it again.

## Adding an activity by hand

For a workout with no recording, such as a swim you did not time with a device, open **Add activity** on the home page (the **+** button in the bottom bar on a small screen) and choose **Manual entry**. Fill in:

| Field | Notes |
| ----- | ----- |
| Name, sport | The sport cannot be multisport, which is made of its legs |
| Date and start time, duration | Endurain works out the end time |
| Distance | Leave it empty or zero for an activity with none; the average speed and pace follow from it |
| Elevation, calories | Calories you leave empty are estimated from the sport, your weight and the duration; calories you enter are kept as entered |
| Effort (RPE), feeling, description, private notes | As on any activity |
| Visibility, gear | Your defaults when you leave them as they are: the privacy defaults of your [privacy settings](sharing-and-privacy.md) and the default gear of the sport |

An entry that overlaps an activity you already have in a compatible sport, by the rule of [Duplicate detection](importing.md#duplicate-detection), is refused, and the message links to the existing activity. It is not merged into it.

While an activity is only a manual entry you can also change its distance, start time, duration, elevation and calories when you edit it. If you later import a recording of the same effort, the recording replaces those numbers and your name and description stay. A Strava sync of it does not: it is only attached and your numbers stay. Once a recording has measured the activity, those fields can no longer be edited.

## The activity page

| Section | What it shows |
| ------- | ------------- |
| Header | Name, type, start time, location, owner and, for you, the actions menu and the app you uploaded the activity with |
| Map | The route, drawn in the colour of its sport as on the global map, when the activity has GPS and its map is not hidden |
| Metrics | Distance, time, pace or speed, elevation gain and loss, calories, heart rate, power and cadence when recorded, and the average SWOLF of a pool swim with the length of its pool |
| Charts | One chart per recorded stream: heart rate, power, cadence, elevation, speed, pace and temperature, against distance or time. One switch changes every chart, is remembered on the device and shows when the activity has both; an activity whose distance along the way is not known is charted against time |
| Zones | Time spent in each heart-rate, power and pace zone |
| Efficiency | Under the power chart, the [variability index and the efficiency factor](#aerobic-decoupling-and-efficiency); under the heart-rate chart of a long, steady effort, its [aerobic decoupling](#aerobic-decoupling-and-efficiency) |
| Lengths | The lengths of a pool swim, when its .fit file records them: a bar for each, its seconds and strokes stacked so that its height is its SWOLF, then the number of lengths, the strokes, the strokes per length and the stroke |
| Laps | A table of laps. A pool swim also shows the SWOLF and the stroke of each lap |
| Climbs | The climbs of a climbing activity, when its .fit file records them: how many, how many you completed and the hardest completed grade of each scale, then a table with the grade, result, duration and falls of each climb |
| Workout sets and steps | Sets, and the steps of a structured workout |
| Gear | The gear used, linking to its page |
| Photos | The activity's gallery, and a pin on the map for each photo whose place is known, unless its owner hides the photos. See [Photos on the map](#photos-on-the-map) |

### Photos on the map

A photo is pinned on the route map where it was taken. Click a pin to open the photo. When pins would cover each other, zoom in to see them all.

Endurain reads the place and the time from the photo when you add it, then stores the photo without them in the file:

- A photo that holds its GPS position is pinned there.
- A photo that holds only the time it was taken is pinned where the activity was at that moment. If the photo does not name its time zone, Endurain takes the activity's.
- A photo that holds neither, or that has no position and was taken before the start or after the end, stays in the gallery only.

Photos added before v2027.1 have no place yet. Add the same original file to the activity again: Endurain fills in the place of the photo you already have instead of adding it twice. Apps that send or export photos often remove their place and time, so use the file from your camera or phone.

### Date and time format

Dates and times follow your language until you choose a format under **Settings → Profile → Edit profile**. **Date format** writes dates in numbers, the same in every language: `28/12/2026`, `12/28/2026` or `2026-12-28`. **Time format** sets a 12-hour or 24-hour clock. The two are independent, and **Follow language** goes back to the language's own way. An administrator can set both for another user in the user's edit form.

Month names, such as "December 2026", always follow the language. A visitor who is not signed in sees every date the way the language writes it. The time axis of the sleep stages stays on a 24-hour clock until you choose a time format. Date and time fields in forms follow your browser.

### How the numbers are computed

What the device recorded wins: distance, timer time, ascent and descent, average and maximum speed, heart rate, power, cadence and laps come from the file when it holds them. Endurain computes a value only when the file lacks it, with the same rules for .fit, .gpx and .tcx files. Strava sync keeps Strava's own totals and computes what Strava does not send (the elevation chart and loss, normalized power, average cadence and lap power) with the same rules.

- **Cleaning.** Before anything is computed from a file, a position at 0,0 is dropped, and so is a position or speed faster than the sport allows: 12 m/s on foot, 35 m/s on a bike, 6 m/s swimming, 10 m/s rowing, kayaking or paddleboarding and 50 m/s otherwise, sailing and surfing included. A position is judged with the stretch of consecutive fixes it belongs to: a jump is dropped when the track comes back from it or when it lasts fewer than three fixes, and a longer stretch the track carries on from, such as after a transfer during a pause, is kept. A heart rate of 0 is a dropout and counts as missing. A value no device can record, such as negative calories or a lap of a billion kilometres, is ignored and the rest of the file kept, and a file holding a recording longer than 24 days is refused.
- **Distance in .tcx files** is the sum of the lap totals. Without them it is what the trackpoint distance counter advanced, even when the counter starts above zero or restarts. In a multisport .fit file each leg counts only the distance covered in it.
- **Averages** of heart rate, power, cadence and speed weigh each sample by the time until the next one, so a watch that records more often while you move does not skew them. A cadence of 0 is left out of the average, together with the time it lasted; a power of 0 counts.
- **Pauses.** A gap between samples longer than both 15 seconds and three times the usual gap of the recording is a pause: it adds no moving time, and in an average or a heart-rate zone it counts as no more than that threshold.
- **Moving time and distance.** You are moving while your speed is at least 0.5 m/s (0.3 m/s on water). For a GPS track, the straight-line distance covered over 10 seconds must also give that speed, so GPS jitter while you stand still counts neither as moving time nor as distance.
- **Maximum speed** is the fastest 5 seconds, not the fastest single sample.
- **Normalized power** is the standard 30-second rolling average of power; an activity or lap with less than 30 seconds of power has none.
- **Elevation.** The elevation chart shows the recorded elevation smoothed over 10 seconds (at least ten samples on a sparse recording), and Endurain's gain and loss count only climbs and descents of at least 3 m on that series, so a flat route gains nothing from barometer or GPS noise. A device's own totals are kept and can differ from the chart.
- **Calories.** The calories the device or Strava recorded are kept. When there are none, Endurain estimates them from the active time, by the first of these the activity has what it needs for: average power, for a ride (the work done at a cyclist's 24% efficiency); average heart rate, with your weight, age and sex (the Keytel equations, which need male or female); or the activity type's metabolic equivalent and your weight. Your weight is the latest you logged on or before the activity's day, else the earliest after it, and your birthdate and sex come from your profile. An activity without enough for any of them has no calories. An estimate is marked **≈** and names its method under the value. Changing your birthdate or sex, or adding, editing or deleting a weight, estimates the affected activities again, and so does editing the start, the duration or the sport of a manual entry whose calories you did not enter; recorded calories never change. A multisport activity's calories are the sum of its legs.
- **Laps.** The device's laps when it recorded any; otherwise one lap per kilometre (per mile when you use imperial units) of moving distance, over the whole activity, so the laps add up to the activity.

Activities that recorded no calories get their estimate in the background after startup and are checked again once a day. An activity whose original file was removed by the [retention setting](server-settings.md#data-retention) keeps its values and is not recomputed by later versions.

### Aerobic decoupling and efficiency

Three values compare how hard you worked with how hard your heart worked:

- **Variability index** is the normalized power over the average power. The closer to 1, the steadier the effort.
- **Efficiency factor** is the normalized power over the average heart rate. Compare it between similar efforts: a value that rises over the weeks means more power for the same heart rate.
- **Aerobic decoupling** is the share of your output per heartbeat that you lost from the first half of an effort to the second. Your heart rate rises over a long effort at the same power or pace, and rises less the better your endurance. Below 5 % is usually good, which is a coaching rule of thumb and not a limit. A negative value means the second half gave more per heartbeat. Heat, dehydration and a lack of food raise it too, so compare efforts in similar conditions.

The output is the normalized power when the activity has power. For a run without power it is the speed, adjusted for the slope and normalized in the same way as for the [training load](training.md#training-load). Other activities without power have no decoupling: the speed of a ride, for example, depends on the wind as well.

Decoupling says something only about a long, steady effort, so Endurain shows it only when:

- at least 60 minutes with both a heart rate and an output remain after the first 10 minutes, which are left out as a warm-up. Pauses do not count, and neither does standing still on a run without power;
- the effort is steady: over that time, the normalized output is at most 1.10 times the average;
- the heart rate is usable, by the same rules as for the training load.

There is no standard for these limits, and other apps use their own or none, so their values can differ from Endurain's.

When you hide the heart rate from others, they see neither the efficiency factor nor the decoupling. Hiding the power hides all three, and the decoupling of a run without power is also hidden with the speed, the pace or the elevation.

### Workout step and set names

A workout step shows the name you gave it on your device when its file carries one; otherwise Endurain shows the exercise name from the FIT exercise profile, and the exercise category when only that is known. A set shows the name of the step with the same exercise, or the profile name when there is none. A custom step name is part of the activity: it follows the activity's visibility and the Hide workout sets, steps & climbs setting, and it is included in your own profile export only.

### Zones

An activity shows the time spent in each heart-rate, power and pace zone, for each of these it recorded. Zones are computed when you open the activity, not stored, so recording a threshold with an earlier start date, or changing your zones, updates old activities too. A zone holds the time spent in it, not a count of samples, and the zones count every sample, however the charts are reduced.

The edges come from your [zones](training.md#zones): the set you saved for the activity's sport, else, for heart rate and power, the set you saved for all sports, else the default for the sport (cycling and running have default power zones and running has default pace zones, other sports have heart-rate zones only; pace zones never use a set for all sports), applied to the thresholds in force on the activity's day. By default the heart-rate zones are 60, 70, 80 and 90 % of your maximum heart rate, which without a recorded one is 220 minus your age on that day. A kind with no zones for the activity, because a threshold it needs is unknown, shows none, and so does a kind the activity has no recording for.

- **Heart rate.** A heart rate of 0 is a dropout: it adds no time to any zone.
- **Power.** A power of 0 counts, as coasting is real zero power, and lands in zone 1.
- **Pace.** The zones bin the recorded speed, and a speed of 0 adds no time, as the pace chart has no value there. A run recorded with GPS jitter while standing still can put small speeds in zone 1.
- **Pauses.** Each sample counts the time until the next one, at most the pause threshold of its recording, so a pause does not inflate a zone.
- **Hidden details.** The zones follow the hide settings of the data they are made from. When you hide the heart rate from others, they see no heart-rate zones; the same for power. Hiding the speed or the pace hides the pace zones, since each gives the other away. You always see your own.
- **Bounds stay private.** Other people, including anyone with a public link, see the time in each zone but not where the zone starts and ends, as the bounds would reveal your thresholds (maximum heart rate, FTP, threshold pace). You always see the bounds of your own activities.

## Records and best efforts

Endurain keeps your three best for each record, over all time:

- **Running:** your fastest time over 400 m, 1 km, 1 mile, 5 km, 10 km, 15 km, 10 miles, half marathon, 30 km, marathon and 50 km, and your longest run.
- **Cycling:** your fastest time over 10, 20, 40 and 100 km, your highest average power over 5 seconds and 1, 5, 20 and 60 minutes, your longest ride and your most elevation gain.
- **Swimming:** your longest pool swim and your longest open water swim.

A best effort is the fastest stretch, or the strongest window, inside an activity. Pauses inside it count in its time. For each activity you see its best efforts and, where one was in your top three when you did it, the place it took.

An activity that took a place in your top three says so on its card in the feed and at the top of its page, and a multisport activity does for its legs. A trophy or medal marks it in activity lists too. The **Best efforts** card on an activity's page lists them all. The **Records** tab on a profile shows the records of each sport, and **History** under a record lists the efforts for it over time, with a chart.

The trophy or medal also marks where the effort ended on the map: on the card in the feed for the place its banner names, and on the activity's page for each place in your top three. Point at a mark, or at a row of the **Best efforts** card, to highlight that part of the route and shade it on the charts. Select the mark or the section in the row to keep it highlighted, and select it again to stop. The longest distance and the most elevation are of the whole activity, so they have no mark.

When a new activity beats one of your records, you get a [notification](notifications.md#what-you-are-notified-about).

- Running times come from runs, trail runs and track runs. Treadmill and virtual runs count only for the longest run.
- Cycling times, distance and elevation come from outdoor rides. Virtual and indoor rides count for power only. E-bike rides do not count.
- Each leg of a multisport activity counts in its own sport.
- An activity you added by hand counts for the longest distance and the most elevation.
- An effort that cannot be real for the sport, such as a drive saved as a run, is left out.
- An activity you hid from everyone does not count.

Who else sees them is described in [Records and best efforts](sharing-and-privacy.md#records-and-best-efforts).

An activity that completes one of your goals says so in the same places, below the record: see [When an activity completes a goal](goals.md#when-an-activity-completes-a-goal).

## Multisport activities

A multisport .fit file (a Garmin triathlon, duathlon or brick workout, recorded as the FIT activity type `auto_multi_sport`) becomes one **multisport** activity made of its **legs**, one per sport. The transitions between sports are legs too.

- **The parent page** shows the totals of the whole effort, one map that draws each leg in the colour of its sport, a table of the legs and a switcher to open each leg. A leg's page has the usual sections for its own sport and links back to the parent; its map shows the whole race with that leg highlighted and the other legs faded.
- **Privacy is set on the parent** and applies to every leg. A leg's visibility and hide switches cannot be edited on their own.
- **Deleting.** A leg cannot be deleted on its own; deleting the parent deletes all of its legs.
- **Lists and feeds** show the multisport activity once, not its legs.
- **Totals.** The [summary](#finding-activities) and your [goals](goals.md) add up each leg under its own sport, so the swim counts as swimming and the ride as cycling; the multisport activity itself adds nothing on top. The number of activities counts a triathlon once overall, and each leg once under its own sport.

## Finding activities

- **Home:** your week and month totals and goal progress, and a feed with two tabs: **My activities** and **Following** (what the people you follow share with you), newest first.
- **Search:** find activities by name, and filter by activity category.
- **Lists:** a user's page, and a gear's page, list their activities. Lists can be sorted by start time, name, type, location, distance, duration, pace, elevation, calories or average heart rate.
- **Calendar:** a month of your own activities, day by day, with up to four metrics in each day and the totals of each week. You choose the metrics (training load, form, fitness, fatigue, sleep, resting heart rate, overnight HRV, steps, weight and water intake), and the choice stays on the device. Fasting and bowel movements can be chosen too; they are off until you do. Select a day to see everything in it. On a phone each day shows one metric. An activity is on the day it started in the timezone it was recorded in. The week totals leave out the activities you hid from everyone.
- **Summary:** totals for a week, month, year or your whole history, optionally for one activity type. Weeks start on your first day of the week. Neither these totals nor the ones on Home count the activities you hid from everyone.
- **Heatmap:** a map of the places activities pass through: the more activities pass a place, the brighter it is. **My activities** counts your own routes, and only you can see it. **Everyone I can see** adds the routes other people let you see: public ones, and the ones shared with followers by the people you follow. It never shows whose routes they are; see [The heatmap](sharing-and-privacy.md#the-heatmap) for what others see of yours. Filter it by activity type and dates; a multisport activity's legs count under their own sport and under the multisport type. Hidden and virtual activities (Zwift and the like) are left out.

## Changing an activity

Open the actions menu on your own activity.

| Field | Notes |
| ----- | ----- |
| Name | |
| Description | Visible to whoever can see the activity |
| Private notes | Visible only to you |
| Perceived exertion (RPE) and feeling | Your own rating of the session, visible only to you; clear one to remove it. They are not measurements, so you can set them on any activity, whatever its source. A reprocess of the activity's recording never changes them, so a rating you cleared stays cleared. A better recording of the activity, such as one that replaces the numbers of an activity you entered by hand, fills a rating that is empty and keeps one you set |
| Type | Changing it changes how the activity counts in [goals](goals.md) and summaries |
| Gear | The [gear](gear.md) used |
| Visibility | Public, followers or private |
| Hide this activity from everyone | Hides it from other people. It stays in your own lists and feed, but no longer counts in your [goals](goals.md), week and month totals, summary, [records](#records-and-best-efforts), [training load](training.md#training-load), [detected thresholds](training.md#detected-from-your-activities) or [heatmap](sharing-and-privacy.md#the-heatmap). Your gear totals still count it |
| Hide from others | Hides individual details: start time, location, map, heart rate, power, cadence, elevation, speed, pace, laps, workout sets, steps and climbs, gear, calories |

You can also **add a photo** (images only; an administrator can [limit how much storage your photos take](../getting-started/advanced-setup.md#account-limits)) and **delete** the activity. Deleting removes its laps, streams, photos, thumbnail, stored source file, likes and comments as well. Who can like and comment is described in [Likes and comments](sharing-and-privacy.md#likes-and-comments).

### Visibility and hiding details

New activities take your defaults from **Settings → Profile → Privacy**. To change every activity you already have at once, use **Existing activities visibility** there. The defaults and the per-activity switches are described in [Sharing, privacy and followers](sharing-and-privacy.md).

### Saving over someone else's edit

Each activity carries a version. If you save an activity that changed since you opened it (for example you edited it on two devices), the save is refused instead of overwriting the other change. Reload and apply your change again. API clients see `412`; see [Errors, concurrency and rate limits](../integrate/errors-and-limits.md#concurrent-edits-with-etag-and-if-match).
