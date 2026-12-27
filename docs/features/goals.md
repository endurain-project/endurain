# Goals

A goal is a target for a period, such as "run 40 km every week" or "ride 4 times a month". Endurain measures it against your activities and shows how far along you are. Manage goals under **Settings → My goals**; progress also appears on your profile page.

## What a goal is made of

| Part | Choices |
| ---- | ------- |
| Interval | Daily, weekly, monthly or yearly |
| Activity group | Run, bike, swim, walk, strength or cardio |
| Metric | Calories, number of activities, distance, elevation gain or duration |
| Target | A number for the chosen metric |

You can have several goals, for example a weekly distance goal and a monthly activities goal for the same group.

## Which activities count

Each group counts a set of [activity types](../integrate/supported-types.md):

| Group | Counts |
| ----- | ------ |
| Run | Run, trail run, virtual run, track run, treadmill run |
| Bike | Road, gravel, MTB, virtual, commuting, mixed surface, indoor, e-bike and e-mountain bike rides |
| Swim | Indoor and open water swimming |
| Walk | Walk, indoor walk, hike, mountaineering and snow shoeing |
| Strength | General workout and strength training |
| Cardio | Crossfit, cardio training, HIIT and jump rope |

An activity you [hid from everyone](activities.md#visibility-and-hiding-details) does not count.

## How progress is measured

Progress is the total of the metric over the current period divided by the target, rounded down and capped at 100 %, so 100 % always means you reached the target.

- **Calories, distance, elevation gain:** the sum over the period.
- **Number of activities:** the count.
- **Duration:** the sum of the activities' elapsed time, which includes pauses.

The period follows your calendar:

```mermaid
flowchart LR
    T[Your today, in your timezone] --> I{Interval}
    I -- daily --> D[Today]
    I -- weekly --> W[From your first day of the week]
    I -- monthly --> M[Calendar month]
    I -- yearly --> Y[Calendar year]
```

Both the day and the start of the week come from your profile: the **timezone** and the **first day of the week**. Weekly goals reset on that day, and daily goals roll over at your midnight, not the server's.

Distance and elevation targets are entered in your units (km or miles, metres or feet) and stored in whole metres. Swim distances are entered in metres or yards instead of km or miles.

## When an activity completes a goal

The activity that brings the period's total to the target says so in a banner on its card in the feed and at the top of its page. A period has one such activity per goal, counted in the order the activities started. An activity that completes several goals names the one with the longest period and how many more there are, and a multisport activity shows the goals its legs completed.

The banner is worked out from your activities and goals each time it is shown, so it follows every change:

- Delete, hide or edit an activity, or change its type, and the banner moves to the activity that now reaches the target, or goes away when none does.
- Import an older activity and the target can be reached earlier.
- Change a goal's target and past periods are measured against the new one. Delete the goal and its banners go too.

Periods that ended before you created the goal show no banner.

Only you see these banners, unless you [share them](sharing-and-privacy.md#completed-goals).
